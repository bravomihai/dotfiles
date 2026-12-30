"""Backend selection and package translation. Nothing here runs a package manager."""
import json
from pathlib import Path
import sys
import subprocess
import curses
import tempfile
import tomllib
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "installer"))
import bootstrap
import progress
# Assertions use the Unicode set whatever terminal runs the tests.
progress.GLYPHS = progress.glyphs("xterm-256color")
import catalog as cat
from catalog import Plan, catalog, resolve


class DetectTests(unittest.TestCase):
    def test_id_then_id_like(self):
        cases = {
            ("arch", ""): "pacman",
            ("endeavouros", "arch"): "pacman",
            ("debian", ""): "apt",
            ("raspbian", "debian"): "apt",
            ("linuxmint", "ubuntu debian"): "apt",
            ("fedora", ""): "dnf",
            ("rocky", "rhel centos fedora"): "dnf",
        }
        for (id_, like), name in cases.items():
            with self.subTest(id_):
                self.assertEqual(bootstrap.detect({"ID": id_, "ID_LIKE": like}).name, name)

    def test_unknown_distro_is_configs_only(self):
        self.assertIsNone(bootstrap.detect({"ID": "gentoo"}))
        self.assertIsNone(bootstrap.detect({}))

    def test_lookup_order_is_id_then_like_then_backend(self):
        mint = bootstrap.detect({"ID": "linuxmint", "ID_LIKE": "ubuntu debian"})
        self.assertEqual(mint.keys, ("linuxmint", "ubuntu", "debian", "apt"))
        names = {"apt": {"fd": "fd-apt"}, "debian": {"fd": "fd-find"}, "ubuntu": {"bat": False}}
        self.assertEqual(mint.name_for("fd", names), "fd-find")
        self.assertIsNone(mint.name_for("bat", names))
        self.assertEqual(mint.name_for("git", names), "git")


class PackagesTests(unittest.TestCase):
    apt = bootstrap.detect({"ID": "debian"})

    def plan(self, packages, **kwargs):
        plan = Plan("server", packages=set(packages))
        for key, value in kwargs.items():
            setattr(plan, key, value)
        return plan

    def test_missing_from_index_is_skipped_not_fatal(self):
        request = bootstrap.packages(self.plan({"git", "unicorn"}), set(), self.apt, {"git"})
        self.assertEqual(request.official, {"git"})
        self.assertEqual(request.skipped, {"unicorn (not in apt index)"})

    def test_unreadable_index_skips_nothing(self):
        request = bootstrap.packages(self.plan({"unicorn"}), set(), self.apt, None)
        self.assertEqual(request.official, {"unicorn"})

    def test_mapping_and_false(self):
        plan = self.plan({"fd", "python", "mermaid-cli"},
                         package_names={"debian": {"fd": "fd-find", "mermaid-cli": False}})
        request = bootstrap.packages(plan, {"python"}, self.apt)
        self.assertEqual(request.official, {"fd-find"})
        self.assertEqual(request.skipped, {"mermaid-cli (none on debian)"})

    def test_other_backend_sources_are_reported(self):
        plan = self.plan(set(), extra={("pacman", "aur"): {"example-bin"}})
        request = bootstrap.packages(plan, set(), self.apt)
        self.assertEqual(request.aur, set())
        self.assertFalse(request.build_yay)
        self.assertEqual(request.skipped, {"example-bin (pacman aur only)"})

    def test_yay_bin_is_skipped_when_any_yay_exists(self):
        from unittest import mock
        pacman = bootstrap.detect({"ID": "arch"})
        plan = self.plan(set(), extra={("pacman", "aur"): {"yay-bin", "example-bin"}})
        with mock.patch.object(bootstrap.shutil, "which", return_value=None):
            request = bootstrap.packages(plan, set(), pacman)
            self.assertEqual((request.aur, request.build_yay), ({"yay-bin", "example-bin"}, True))
        with mock.patch.object(bootstrap.shutil, "which", return_value="/usr/bin/yay"):
            request = bootstrap.packages(plan, set(), pacman)
            self.assertEqual((request.aur, request.build_yay), ({"example-bin"}, False))

    def test_apt_installed_keeps_only_ii(self):
        out = "ii  git\nrc  removed\nii  bash\n"
        with patch("bootstrap.subprocess.check_output", return_value=out):
            self.assertEqual(self.apt.installed(), {"git", "bash"})

    @patch("bootstrap.run")
    def test_install_uses_the_backend(self, run):
        dnf = bootstrap.detect({"ID": "fedora"})
        bootstrap.install(bootstrap.Packages({"git", "bash"}, set(), False, False), dnf)
        self.assertEqual(run.call_args.args, ("sudo", "dnf", "install", "-y", "bash", "git"))
        run.reset_mock()
        bootstrap.detect({"ID": "arch"}).install({"git"})
        self.assertEqual(run.call_args.args, ("sudo", "pacman", "-Syu", "--needed", "--noconfirm", "git"))

    @patch("bootstrap.run")
    def test_answers_yes_and_streams_progress(self, run):
        import progress
        if True:
            bootstrap.detect({"ID": "debian"}).install({"git"})
            self.assertEqual(run.call_args.args, ("sudo", "apt-get", "install", "-y", "-o", "APT::Status-Fd=1", "git"))
            self.assertIs(run.call_args.kwargs["parse"], progress.parse_apt)
            bootstrap.install_aur({"example-bin"})
            self.assertIn("--noconfirm", run.call_args.args)
            self.assertIn("--answerdiff", run.call_args.args)


class OrphanedServiceTests(unittest.TestCase):
    def test_units_of_unavailable_packages_are_dropped(self):
        import main
        items = catalog()
        plan = resolve(items, ["unattended-upgrades", "docker"], "server")
        apt = bootstrap.detect({"ID": "debian"})
        dropped = main.orphaned_services(items, plan, apt, {"unattended-upgrades (not in apt index)"})
        self.assertEqual(dropped, {"unattended-upgrades": {"apt-daily-upgrade.timer"}})
        self.assertEqual(plan.services, {"docker.service"})
        plan = resolve(items, ["docker"], "server")
        self.assertEqual(main.orphaned_services(items, plan, apt, {"docker.io (not in apt index)"}),
                         {"docker": {"docker.service"}})


class GatingTests(unittest.TestCase):
    def tearDown(self):
        cat.BACKEND = None

    def test_backend_only_modules(self):
        items = catalog()
        cat.BACKEND = "apt"
        with self.assertRaisesRegex(ValueError, "paccache unavailable"):
            resolve(items, ["paccache"], "generic")
        cat.BACKEND = "pacman"
        self.assertIn("paccache", resolve(items, ["paccache"], "generic").modules)

    def test_core_never_names_a_distro(self):
        for name in ("catalog.py", "apply.py", "main.py", "menu.py", "module_tree.py", "preferences.py"):
            source = (ROOT / "installer" / name).read_text().lower()
            for word in ("pacman", "apt-get", "dnf", "debian", "fedora", "archlinux", "arch linux", "yay"):
                self.assertFalse(word in source, f"{name} names {word}")


if __name__ == "__main__":
    unittest.main()


class AptBackportsTests(unittest.TestCase):
    def test_backports_only_names_dropped_from_index(self):
        apt = next(b for b in bootstrap.BACKENDS if b.name == "apt")

        def fake(cmd, **kw):
            out = {"apt-cache": "hyprland\nlibxkbcommon0\nkitty\n",
                   "apt-get": "trixie\t/lists/main\ntrixie-backports\t/lists/bpo\n"}.get(cmd[0])
            if out is None:
                out = {"/lists/main": "Package: kitty\nPackage: libxkbcommon0\n",
                       "/lists/bpo": "Package: hyprland\nPackage: libxkbcommon0\n"}[cmd[-1]]
            return subprocess.CompletedProcess(cmd, 0, out, "")

        with patch("bootstrap.subprocess.run", side_effect=fake):
            self.assertEqual(apt.index(), {"kitty", "libxkbcommon0"})

    def test_unreadable_lists_skip_nothing(self):
        apt = next(b for b in bootstrap.BACKENDS if b.name == "apt")

        def fake(cmd, **kw):
            if cmd[0] == "apt-cache":
                return subprocess.CompletedProcess(cmd, 0, "hyprland\n", "")
            raise OSError
        with patch("bootstrap.subprocess.run", side_effect=fake):
            self.assertEqual(apt.index(), {"hyprland"})


class CoreAndViewTests(unittest.TestCase):
    def setUp(self):
        import catalog as catalog_module
        self.catalog_module = catalog_module
        self.addCleanup(setattr, catalog_module, "INSTALLABLE", None)
        self.apt = bootstrap.detect({"ID": "debian"})
        self.index = {"neovim", "ripgrep", "git", "nodejs", "npm", "network-manager", "kitty", "clang", "stow"}

    def use(self, index, installed=frozenset()):
        self.catalog_module.INSTALLABLE = lambda p, names: bootstrap.installable(self.apt, p, names, installed, index)

    def test_module_without_its_core_package_is_hidden(self):
        from catalog import available
        items = catalog()
        self.use(self.index)
        self.assertFalse(available(items["hyprland"], "desktop"))
        self.assertTrue(available(items["kitty"], "desktop"))
        self.use(self.index, installed={"hyprland"})
        self.assertTrue(available(items["hyprland"], "desktop"))

    def test_debian_profile_gets_sway_instead_of_hyprland(self):
        import main
        from catalog import substitute
        items = catalog()
        self.use(self.index | {"sway", "waybar", "qt6ct", "mako-notifier", "rofi"})
        wanted = tomllib.loads((ROOT / "profiles/silentmary.toml").read_text())["modules"]
        roots = substitute(wanted, lambda key: main.usable(items, key, "laptop"), items)
        roots = [r for r in roots if main.usable(items, r, "laptop")]
        self.assertIn("sway", roots)
        self.assertNotIn("hyprland", roots)
        self.assertNotIn("hypr-look", roots)
        self.use(self.index | {"sway", "hyprland"})
        self.assertNotIn("sway", substitute(wanted, lambda key: main.usable(items, key, "laptop"), items))

    def test_waybar_keeps_a_network_click_where_the_rofi_menu_is_missing(self):
        import main
        items = catalog()
        self.use(self.index | {"waybar", "network-manager", "kitty", "rofi", "fonts-font-awesome", "fonts-dejavu"})
        self.assertTrue(main.usable(items, "waybar", "laptop"))
        plan = resolve(items, ["waybar"], "laptop")
        self.assertIn("network.settings", plan.modules["waybar"])
        self.assertNotIn("network.menu", plan.modules["waybar"])
        self.assertNotIn("networkmanager-dmenu", plan.modules)
        bar = json.loads(plan.generated[Path(".config/waybar/layout.jsonc")])
        self.assertEqual(bar["network"]["on-click"], "kitty --class nmtui -e nmtui")
        self.use(self.index | {"waybar", "network-manager", "kitty", "rofi", "networkmanager-dmenu", "nm-connection-editor"})
        bar = json.loads(resolve(items, ["waybar"], "laptop").generated[Path(".config/waybar/layout.jsonc")])
        self.assertIn("toggle-network-menu.sh", bar["network"]["on-click"])

    def test_device_gated_module_hides_without_the_device(self):
        from catalog import available
        spec = {"devices": ["/dev/kvm"]}
        with patch("catalog.Path.exists", return_value=False):
            self.assertFalse(available(spec, "desktop", "x86_64"))
        with patch("catalog.Path.exists", return_value=True):
            self.assertTrue(available(spec, "desktop", "x86_64"))
            self.assertFalse(available(catalog()["testing"], "desktop", "aarch64"))

    def test_option_needs_all_its_packages(self):
        from catalog import options_for
        self.use(self.index)
        options = options_for(catalog()["nvim"], "desktop")
        self.assertNotIn("nvim.typescript", options)
        self.assertNotIn("nvim.arduino", options)

    def test_core_must_be_a_listed_package(self):
        with tempfile.TemporaryDirectory() as tmp:
            module = Path(tmp) / "modules/x"
            module.mkdir(parents=True)
            (module / "module.toml").write_text('name = "X"\npackages = ["a"]\ncore = ["b"]\n')
            with self.assertRaisesRegex(ValueError, "core packages"):
                catalog(Path(tmp))

    def test_plan_counts_packages(self):
        import main
        self.use(self.index)
        plan = resolve(catalog(), ["nvim", "node", "bash"], "desktop", graph_only=True)
        request = bootstrap.packages(plan, {"bash"}, self.apt, self.index)
        [line] = main.package_count(plan, request, self.apt, {"bash"}, self.index)
        self.assertRegex(line, r"^Packages \(apt\): \d+ new, \d+ not packaged here$")
        request.official.clear()
        self.assertIn("nothing new", main.package_count(plan, request, self.apt, set(), self.index)[0])

    def test_package_status_uses_the_distro_name(self):
        import main
        status = lambda p, names, source=None: main.package_status(self.apt, p, names, source, {"git"}, self.index)
        self.assertEqual(status("git", {}), ("git", "installed"))
        self.assertEqual(status("networkmanager", {"debian": {"networkmanager": "network-manager"}}),
                         ("network-manager", "new"))
        self.assertEqual(status("mermaid-cli", {}), ("mermaid-cli", "not packaged here"))
        self.assertEqual(status("cuda", {"debian": {"cuda": False}}), ("cuda", "not packaged here"))
        self.assertEqual(status("yay-bin", {}, "aur"), ("yay-bin", "new (aur)"))

    def test_packages_that_are_one_here_take_one_line(self):
        item = {"packages": ["clang", "clangd"], "package_names": {"arch": {"clangd": "clang"}}}
        with patch.object(cat, "PACKAGE_STATUS", lambda p, names: (names["arch"].get(p, p), "new")):
            self.assertEqual(cat.module_packages(item), [("clang", "clang", "new")])

    def test_menu_lists_packages_under_modules_and_counts_shared_ones(self):
        import main
        from module_tree import ModuleTree
        self.catalog_module.PACKAGE_STATUS = lambda p, names, source=None: main.package_status(
            self.apt, p, names, source, {"git"}, self.index)
        self.addCleanup(setattr, self.catalog_module, "PACKAGE_STATUS", None)
        tree = ModuleTree(catalog(), "desktop", ["nvim", "git", "bash"], [])
        tree.cursor = next(i for i, r in enumerate(tree.rows) if r.module == "nvim")
        tree.handle(curses.KEY_RIGHT, 40)
        lines = [tree.describe(i)[0] for i, r in enumerate(tree.rows) if r.package]
        # git is in both nvim and git; ripgrep only in nvim.
        self.assertTrue(any(l.endswith(" git (2)  · installed") for l in lines), lines)
        self.assertTrue(any(l.endswith(" ripgrep  · new") for l in lines), lines)
        self.assertTrue(any(l.endswith(" mermaid-cli  · not packaged here") for l in lines), lines)
        tree.cursor = next(i for i, r in enumerate(tree.rows) if r.package and r.package[0] == "git")
        self.assertEqual(tree.hint(), "git: installed · needed by git, nvim")
        before = set(tree.chosen)
        tree.handle(32, 40)
        self.assertEqual(tree.chosen, before)
