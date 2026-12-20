"""Backend selection and package translation. Nothing here runs a package manager."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "installer"))
import bootstrap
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
        plan = self.plan(set(), extra={("pacman", "aur"): {"brave-bin"}})
        request = bootstrap.packages(plan, set(), self.apt)
        self.assertEqual(request.aur, set())
        self.assertFalse(request.build_yay)
        self.assertEqual(request.skipped, {"brave-bin (pacman aur only)"})

    def test_apt_installed_keeps_only_ii(self):
        out = "ii  git\nrc  removed\nii  bash\n"
        with patch("bootstrap.subprocess.check_output", return_value=out):
            self.assertEqual(self.apt.installed(), {"git", "bash"})

    @patch("bootstrap.run")
    def test_install_uses_the_backend(self, run):
        dnf = bootstrap.detect({"ID": "fedora"})
        bootstrap.install(bootstrap.Packages({"git", "bash"}, set(), False, False), dnf)
        run.assert_called_once_with("sudo", "dnf", "install", "bash", "git")
        run.reset_mock()
        with patch.dict("os.environ", {"DOTFILES_ASSUME_YES": "1"}):
            bootstrap.detect({"ID": "arch"}).install({"git"})
        run.assert_called_once_with("sudo", "pacman", "-Syu", "--needed", "--noconfirm", "git")


class OrphanedServiceTests(unittest.TestCase):
    def test_units_of_unavailable_packages_are_dropped(self):
        import main
        items = catalog()
        plan = resolve(items, ["tailscale", "docker"], "server")
        apt = bootstrap.detect({"ID": "debian"})
        dropped = main.orphaned_services(items, plan, apt, {"tailscale (not in apt index)"})
        self.assertEqual(dropped, {"tailscale": {"tailscaled.service"}})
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

    def test_aur_moved_under_extra(self):
        plan = resolve(catalog(), ["brave"], "desktop")
        self.assertEqual(plan.extra, {("pacman", "aur"): {"brave-bin"}})
        self.assertNotIn("brave-bin", plan.packages)

    def test_core_never_names_a_distro(self):
        for name in ("catalog.py", "apply.py", "main.py", "menu.py", "module_tree.py", "preferences.py"):
            source = (ROOT / "installer" / name).read_text().lower()
            for word in ("pacman", "apt-get", "dnf", "debian", "fedora", "archlinux", "arch linux", "yay"):
                self.assertFalse(word in source, f"{name} names {word}")


if __name__ == "__main__":
    unittest.main()
