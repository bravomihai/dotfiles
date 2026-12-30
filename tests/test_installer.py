import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "installer"))
from catalog import catalog, resolve
from apply import deploy_home


class InstallerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.env = dict(os.environ, GSETTINGS_BACKEND="keyfile", HOME=tmp.name, XDG_CONFIG_HOME=tmp.name + "/.config",
                        XDG_STATE_HOME=tmp.name + "/.local/state")

    def cli(self, *args, answers="", status=0):
        proc = subprocess.run([ROOT/"install.sh", *args], env=self.env, cwd=self.home,
                              input=answers, capture_output=True, text=True, timeout=20)
        self.assertEqual(proc.returncode, status, proc.stdout + proc.stderr)
        return proc.stdout + proc.stderr

    def test_isolated_module(self):
        self.cli("--variant", "generic", "kitty", "--configs-only")
        self.assertTrue((self.home/".config/kitty/kitty.conf").is_symlink())
        self.assertFalse((self.home/".config/hypr").exists())
        self.assertIn("Already up to date", self.cli("--diff", "--dry-run", "--configs-only"))

    def test_duplicate_dependency(self):
        plan = resolve(catalog(), ["waybar", "rofi", "hyprland"], "desktop")
        self.assertIn("rofi", plan.packages)
        self.assertIn("kitty", plan.modules)
        self.assertEqual(list(plan.modules).count("rofi"), 1)

    def test_restore_hidden_menu_on_parent_reactivation(self):
        self.cli("--variant", "generic", "waybar", "-i", "--configs-only", answers="6\n\ny\n")
        output = self.cli("waybar", "-i", "--configs-only", "--dry-run", answers="6\n\n")
        self.assertIn("[+] networkmanager-dmenu", output)

    def test_sync_scope_and_full_restore(self):
        self.cli("--profile", "silentmary", "--configs-only", answers="\n\n\n\ny\n")
        state = self.home/".local/state/dotfiles/selection.json"
        saved = state.read_bytes()
        layout = self.home/".config/waybar/layout.jsonc"
        content = layout.read_bytes()
        kitty = self.home/".config/kitty/kitty.conf"
        bash = self.home/".bashrc"
        for path in (layout, kitty, bash):
            path.unlink()
        preview = self.cli("--sync", "waybar", "--dry-run")
        self.assertIn("layout.jsonc", preview)
        self.assertNotIn("kitty.conf", preview)
        self.assertFalse(layout.exists())
        self.cli("--sync", "waybar")
        self.assertEqual(layout.read_bytes(), content)
        self.assertFalse(kitty.exists() or bash.exists())
        self.cli("--sync", "kitty", "waybar")
        self.assertTrue(kitty.is_symlink())
        self.assertFalse(bash.exists())
        self.cli("--sync")
        self.assertTrue(bash.is_symlink())
        self.assertEqual(state.read_bytes(), saved)
        self.assertIn("Already up to date", self.cli("--sync"))

    def test_sync_rejects_unsaved_and_conflicting_args(self):
        self.assertIn("No saved selection", self.cli("--sync", status=2))
        self.cli("--variant", "generic", "kitty", "--configs-only")
        self.assertIn("Not in saved selection", self.cli("--sync", "nvim", status=2))
        for args in [("-i",), ("--profile", "blackpearl"), ("--variant", "desktop"), ("--diff",)]:
            self.cli("--sync", *args, status=2)

    def test_background_sync_refreshes_only_unedited_generated_files(self):
        self.cli("--variant", "generic", "nvim", "--configs-only")
        self.env["DOTFILES_AUTO_SYNC"] = "1"
        state = self.home / ".local/state/dotfiles/selection.json"
        saved = json.loads(state.read_text())
        saved["options"]["nvim"].remove("python")
        state.write_text(json.dumps(saved))
        path = self.home / ".config/nvim/dotfiles_options.lua"
        old = path.read_bytes()
        self.cli("--sync")
        self.assertNotEqual(path.read_bytes(), old)
        path.write_text("custom")
        self.assertIn("Local changes", self.cli("--sync", status=1))
        self.assertEqual(path.read_text(), "custom")

    def test_sync_protects_manual_edits(self):
        self.cli("--variant", "generic", "nvim", "--configs-only")
        path = self.home/".config/nvim/dotfiles_options.lua"
        old = path.read_bytes()
        path.write_text("custom")
        self.cli("--sync", "nvim", answers="n\n", status=1)
        self.assertEqual(path.read_text(), "custom")
        self.cli("--sync", "nvim", answers="y\n")
        self.assertEqual(path.read_bytes(), old)
        self.assertEqual(next(self.home.glob(".local/state/dotfiles/backups/*/files/.config/nvim/dotfiles_options.lua")).read_text(), "custom")

    def test_legacy_profile_keeps_saved_customizations(self):
        state = self.home / ".local/state/dotfiles/selection.json"
        state.parent.mkdir(parents=True)
        old = {"version": 4, "profile": "desktop", "variant": "desktop", "roots": ["git"],
               "options": {"git": []}, "others": {"laptop": {"profile": "laptop", "variant": "laptop",
                                                            "roots": ["git"], "options": {"git": []}}}}
        state.write_text(json.dumps(old))
        for name in ("blackpearl", "silentmary"):
            out = self.cli("--profile", name, "-i", "--dry-run", "--configs-only", answers="\n")
            self.assertIn("[x] git", out)
            self.assertNotIn("[x] hyprland", out)
        self.assertEqual(json.loads(state.read_text()), old)

    def test_restore_profiles_and_module_edit(self):
        self.cli("--profile", "silentmary", "--configs-only", answers="\n\n\n\ny\n")
        self.cli("waybar", "-i", "--configs-only", answers="n\n6\n\ny\n")
        state = self.home/".local/state/dotfiles/selection.json"
        data = json.loads(state.read_text())
        self.assertEqual(data["options"]["waybar"], ["network"])
        self.assertIn("hyprland", data["roots"])
        # Waybar's look is its own Appearance pick in the profile, not part of Hyprland.
        self.assertIn("waybar", data["roots"])
        self.assertIn("nvim", data["roots"])
        self.assertNotIn("networkmanager-dmenu", data["options"])
        self.cli("--profile", "blackpearl", "--configs-only", answers="\n\n\n\ny\n")
        prior = state.read_bytes()
        output = self.cli("--profile", "silentmary", "-i", "--dry-run", "--configs-only", answers="\n\n\n\n")
        self.assertIn("[x] waybar network", output)
        self.assertNotIn("[+] networkmanager-dmenu", output)
        self.assertEqual(state.read_bytes(), prior)

    def test_restore_profile_roots_even_without_file_changes(self):
        self.cli("--profile", "silentmary", "--configs-only", answers="\n\n\n\ny\n")
        self.cli("--profile", "silentmary", "--configs-only", answers="2\n\n\n\n\ny\n")
        state = self.home/".local/state/dotfiles/selection.json"
        data = json.loads(state.read_text())
        self.assertNotIn("bash", data["roots"])
        output = self.cli("--dry-run", "--configs-only", answers="\n\n\n\n\n")
        self.assertNotIn("[x] bash\n", output)
        self.assertIn("Variant: laptop", output)

    def test_cycle(self):
        specs = {"one": {"dependencies": ["two"]}, "two": {"dependencies": ["one"]}}
        with self.assertRaisesRegex(ValueError, "one -> two -> one"):
            resolve(specs, ["one"], "generic")

    def test_sync_gtk_user_preferences_are_scoped(self):
        self.cli("--variant", "generic", "gtk", "kitty", "--configs-only")
        def setting(*args):
            return subprocess.check_output(["gsettings", args[0], "org.gnome.desktop.interface", *args[1:]],
                                           env=self.env, text=True).strip()
        self.assertEqual(setting("get", "color-scheme"), "'prefer-dark'")
        self.assertEqual(setting("get", "gtk-theme"), "'Adwaita-dark'")
        setting("set", "color-scheme", "default")
        self.cli("--sync", "kitty")
        self.assertIn("prefer-dark", self.cli("--sync", "gtk", "--dry-run"))
        self.cli("--diff", "--dry-run", "--configs-only", status=1)
        self.assertEqual(setting("get", "color-scheme"), "'default'")
        self.cli("--sync", "gtk")
        self.assertEqual(setting("get", "color-scheme"), "'prefer-dark'")
        self.assertIn("Already up to date", self.cli("--sync", "gtk"))

    def test_dry_run_does_not_write(self):
        # The keyfile backend creates its directory even for a read.
        self.env["GSETTINGS_BACKEND"] = "memory"
        self.cli("--profile", "silentmary", "--configs-only", "--dry-run")
        self.assertEqual(list(self.home.iterdir()), [])

    def test_cancel(self):
        self.cli("--variant", "generic", "nvim", "-i", "--configs-only", answers="\nn\n", status=1)
        self.assertEqual(list(self.home.iterdir()), [])

    def test_single_feature(self):
        self.cli("--variant", "generic", "nvim", "-i", "--configs-only", answers="n\n1\n\ny\n")
        settings = (self.home/".config/nvim/dotfiles_options.lua").read_text()
        self.assertIn('["python"] = true', settings)
        self.assertIn('["cpp"] = false', settings)
        self.assertFalse((self.home/".clang-format").exists())
        self.cli("--diff", "--dry-run", "--configs-only")

    def test_backup_reapply_and_detach(self):
        rc = self.home/".bashrc"
        rc.write_text("custom")
        self.cli("--variant", "generic", "bash", "--configs-only", answers="y\n")
        self.assertTrue(rc.is_symlink())
        self.cli("bash", "--configs-only")
        self.assertEqual([x.read_text() for x in self.home.glob(".local/state/dotfiles/backups/*/files/.bashrc")], ["custom"])
        rc.unlink()
        rc.write_text("new settings")
        self.cli("--remove", "bash", answers="y\n")
        self.assertEqual(rc.read_text(), "new settings")
        self.assertFalse((self.home/".bash_profile").is_symlink())

    def test_stow_failure_restores_previous_files(self):
        old = self.home/".bashrc"
        old.write_text("preserve")
        with patch("apply.run", side_effect=OSError("test failure")):
            with self.assertRaises(OSError):
                deploy_home(resolve(catalog(), ["bash"], "generic"), self.home)
        self.assertEqual(old.read_text(), "preserve")

    def test_no_indirect_writes(self):
        (self.home/".config").symlink_to(self.home)
        self.assertIn("indirect", self.cli("--variant", "generic", "kitty", "--configs-only", status=1))

    def test_desktop_only(self):
        self.assertIn("unavailable", self.cli("openrgb", "--variant", "laptop", "--dry-run", status=1))

    def test_system_manifest(self):
        plan = resolve(catalog(), ["paccache"], "generic")
        self.assertEqual(plan.services, {"paccache.timer"})
        self.assertIn("pacman-contrib", plan.packages)
        policy = next(iter(plan.system.values())).read_text()
        self.assertIn("-rk1 cuda\n", policy)
        self.assertIn("-rk2 -i cuda\n", policy)

    def verify_hypr(self):
        if shutil.which("Hyprland"):
            config = self.home/".config/hypr/hyprland.lua"
            p = subprocess.run(["Hyprland", "--verify-config", "-c", config], cwd=self.home,
                               env=dict(self.env, XDG_RUNTIME_DIR=str(self.home)),
                               text=True, capture_output=True, timeout=15)
            self.assertIn("config ok", p.stdout + p.stderr)

    def test_profiles(self):
        for profile, variant in [("silentmary", "laptop"), ("blackpearl", "desktop")]:
            with self.subTest(profile=profile):
                self.cli("--profile", profile, "--configs-only", answers="\n\n\n\ny\n")
                self.cli("--diff", "--dry-run", "--configs-only")
                self.verify_hypr()
                bar = json.loads((self.home/".config/waybar/layout.jsonc").read_text())
                self.assertEqual("battery" in bar["modules-right"], variant == "laptop")
                self.assertEqual("custom/gpu" in bar["modules-right"], variant == "desktop")
                self.assertFalse(any(f.is_symlink() and not f.exists() for f in self.home.rglob("*")))

    def test_no_arguments(self):
        self.cli(answers="q\n", status=1)
        self.assertEqual(list(self.home.iterdir()), [])

    def test_minimal(self):
        self.cli("--variant", "generic", "hyprland", "-i", "--configs-only", answers="n\n\ny\n")
        self.assertFalse((self.home/".config/waybar").exists())
        self.verify_hypr()

    def test_waybar_indicator_only_and_replay(self):
        self.cli("--variant", "generic", "waybar", "-i", "--configs-only", answers="n\n6\n\ny\n")
        bar = json.loads((self.home/".config/waybar/layout.jsonc").read_text())
        self.assertEqual(bar["modules-right"], ["network"])
        self.assertNotIn("on-click", bar["network"])
        self.assertNotIn("pulseaudio", bar)
        self.assertFalse((self.home/".config/rofi").exists())
        self.assertIn("Already up to date", self.cli("--diff", "--dry-run", "--configs-only"))

    def test_waybar_no_actions(self):
        plan = resolve(catalog(), ["waybar"], "laptop", lambda *_: ["network", "audio"])
        self.assertEqual(set(plan.modules), {"waybar"})
        self.assertFalse(plan.packages & {"pavucontrol", "wireplumber", "procps-ng",
                                         "brightnessctl", "networkmanager-dmenu", "kitty", "rofi"})
        bar = json.loads(plan.generated[Path(".config/waybar/layout.jsonc")])
        self.assertNotIn("on-click", bar["network"])
        self.assertNotIn("on-click", bar["pulseaudio"])
        self.assertNotIn("on-click-right", bar["pulseaudio"])
        self.assertEqual(bar["pulseaudio"]["on-scroll-up"], "true")
        self.assertEqual(bar["pulseaudio"]["on-scroll-down"], "true")

    def test_waybar_parent_filters_children(self):
        plan = resolve(catalog(), ["waybar"], "desktop",
                       lambda _, specs, defaults: set(defaults) - {"network", "audio"})
        self.assertEqual(set(plan.modules), {"waybar"})
        self.assertFalse(any("." in key for key in plan.modules["waybar"]))
        bar = json.loads(plan.generated[Path(".config/waybar/layout.jsonc")])
        self.assertEqual(bar["modules-right"], ["cpu", "memory", "custom/gpu", "tray"])

    def test_legacy_waybar_selection(self):
        self.cli("--variant", "generic", "waybar", "--configs-only")
        state = self.home/".local/state/dotfiles/selection.json"
        old = json.loads(state.read_text())
        old.pop("version")
        old["options"]["waybar"] = []
        state.write_text(json.dumps(old))
        self.assertIn("Already up to date", self.cli("--diff", "--dry-run", "--configs-only"))
        self.assertIn("Still required", self.cli("--remove", "rofi", status=1))

    def test_dependency_removal_guard(self):
        self.cli("--variant", "generic", "waybar", "--configs-only")
        self.assertIn("Still required", self.cli("--remove", "rofi", status=1))
        self.assertTrue((self.home/".config/rofi/config.rasi").is_symlink())

    def test_old_stow_link(self):
        previous = self.home/"old-repo/bashrc"
        previous.parent.mkdir()
        previous.write_text("original")
        rc = self.home/".bashrc"
        rc.symlink_to("../" + self.home.name + "/old-repo/bashrc")
        self.cli("--variant", "generic", "bash", "--configs-only", answers="y\n")
        saved = next(self.home.glob(".local/state/dotfiles/backups/*/files/.bashrc"))
        self.assertTrue(saved.samefile(previous))
        self.assertEqual(previous.read_text(), "original")
        self.assertTrue(rc.samefile(ROOT/"modules/bash/home/.bashrc"))

    def test_single_module_does_not_install_registry(self):
        plan = resolve(catalog(), ["nvim"], "generic")
        self.assertIn("pyright", plan.packages)
        self.assertNotIn("waybar", plan.packages)
        self.assertFalse(plan.system or plan.services or plan.extra)

    def test_first_run_prompts_without_defaults(self):
        for args in [(), ("bash",)]:
            out = self.cli(*args, "--configs-only", answers="\nq\n", status=1)
            self.assertNotIn("[x]", out)
            self.assertNotIn("Suggested", out)
            self.assertEqual(out.count("generic · variant"), 2)
            self.assertEqual(out.count("blackpearl (desktop) · profile"), 0 if args else 2)
        self.assertEqual(list(self.home.iterdir()), [])

    def test_explicit_variant_and_saved_selection(self):
        self.cli("--profile", "dutchman", "--configs-only", answers="\ny\n")
        out = self.cli("--variant", "generic", "--configs-only", answers="1\n\ny\n")
        self.assertIn("Variant: generic", out)
        state = self.home / ".local/state/dotfiles/selection.json"
        saved = json.loads(state.read_text())
        self.assertIsNone(saved["profile"])
        self.assertEqual(saved["variant"], "generic")
        self.assertEqual(saved["roots"], ["autosync"])
        self.assertNotIn("profile", tomllib.loads((self.home / ".config/dotfiles/config.toml").read_text()))
        out = self.cli("--configs-only", "--dry-run", answers="\n")
        self.assertIn("Variant: generic", out)
        self.assertIn("[x] autosync", out)
        self.assertNotIn("Profile or variant", out)
        self.cli("--profile", "generic", "--dry-run", status=2)

    def test_retired_profile_keeps_variant_and_skips_retired_modules(self):
        self.cli("--variant", "generic", "bash", "--configs-only")
        state = self.home / ".local/state/dotfiles/selection.json"
        old = json.loads(state.read_text())
        old.update(profile="generic", roots=["bash", "retired"], preferences={"retired": ["old"]})
        old["options"]["retired"] = []
        state.write_text(json.dumps(old))
        config = self.home / ".config/dotfiles/config.toml"
        config.write_text('profile = "generic"\n' + config.read_text())
        self.assertNotIn("retired", self.cli("--sync"))
        self.assertNotIn("retired", json.loads(state.read_text())["roots"])
        self.assertTrue((self.home / ".bashrc").is_symlink())
        self.assertNotIn("profile", tomllib.loads(config.read_text()))
        self.cli("--configs-only", answers="\ny\n")
        saved = json.loads(state.read_text())
        self.assertEqual(saved["roots"], ["bash"])
        self.assertIsNone(saved["profile"])
        self.assertEqual(saved["variant"], "generic")
        self.assertNotIn("retired", saved["options"])
        self.assertNotIn("retired", saved["preferences"])

    @unittest.skipUnless(shutil.which("ssh-keygen"), "ssh-keygen needed")
    def test_autosync_trusts_only_keys_the_user_lists(self):
        signers = self.home / ".config/dotfiles/allowed_signers"
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", self.home / "key"], check=True)
        # A signing key in the Git config is never copied in: the list is the user's to fill.
        (self.home / ".gitconfig").write_text(f"[gpg]\n\tformat = ssh\n[user]\n\tsigningkey = {self.home}/key.pub\n")
        self.assertIn("Auto-sync needs a trusted key", self.cli("--variant", "generic", "autosync", "--configs-only", "--dry-run"))
        self.assertFalse(signers.exists())
        out = self.cli("--variant", "generic", "autosync", "--configs-only")
        self.assertIn(f"Create {signers}", out)
        self.assertIn("Auto-sync needs a trusted key", out)
        header = signers.read_text()
        self.assertTrue(header.startswith("# Trusted signers"))
        self.assertNotIn((self.home / "key.pub").read_text().split()[1], header)
        self.assertIn("Auto-sync needs a trusted key", self.cli("autosync", "--configs-only"))
        self.assertEqual(signers.read_text(), header)
        key = (self.home / "key.pub").read_text().split()
        signers.write_text(header + f'* namespaces="git" {key[0]} {key[1]}\n')
        (self.home / ".gitconfig").unlink()
        out = self.cli("autosync", "--configs-only")
        self.assertNotIn("Auto-sync needs a trusted key", out)
        self.assertEqual(signers.read_text(), header + f'* namespaces="git" {key[0]} {key[1]}\n')

    def test_machine_config_holds_the_profile(self):
        config = self.home / ".config/dotfiles/config.toml"
        self.cli("--profile", "blackpearl", "--configs-only", "--dry-run", answers="\n\n\n\n")
        self.assertFalse(config.exists())
        self.cli("--profile", "blackpearl", "--configs-only", answers="\n\n\n\ny\n")
        data = tomllib.loads(config.read_text())
        self.assertEqual(data["profile"], "blackpearl")
        self.assertEqual(set(data["autosync"]), {"enabled", "remote", "branch", "notify"})
        self.assertIn("Profile: blackpearl (from", self.cli("--configs-only", "--dry-run", answers="\n\n\n\n"))
        # The file is the machine's: a hand edit wins on the next run, and --profile rewrites it.
        config.write_text(config.read_text().replace('"blackpearl"', '"silentmary"'))
        self.assertIn("Profile: silentmary (from", self.cli("--configs-only", "--dry-run", answers="\n\n\n\n"))
        self.cli("--profile", "blackpearl", "--configs-only", answers="\n\n\n\ny\n")
        self.assertEqual(tomllib.loads(config.read_text())["profile"], "blackpearl")
        config.write_text(config.read_text().replace("enabled = true", "enabled = false"))
        self.assertIn("Auto-sync is off", self.cli("autosync", "--configs-only", "--dry-run"))
        config.write_text("profile = 3\n")
        self.assertIn("invalid profile", self.cli("--configs-only", "--dry-run", status=1))

    def test_saved_profile_keeps_its_values(self):
        options = self.home / ".config/hypr/dotfiles_options.lua"
        self.cli("--profile", "blackpearl", "--configs-only", answers="\n\n\n\ny\n")
        self.assertIn('"desc:AOC Q27G4 2S6RAHA036048"', options.read_text())
        options.unlink()
        self.cli("--sync")
        self.assertIn('"desc:AOC Q27G4 2S6RAHA036048"', options.read_text())
        # Editing one module outside the profile keeps the machine's values.
        self.assertIn("Already up to date", self.cli("hyprland", "--configs-only", "--diff", "--dry-run"))

    def test_merged_setting_is_a_generated_file(self):
        timer = self.home / ".config/systemd/user/dotfiles-sync.timer"
        service = self.home / ".config/systemd/user/dotfiles-sync.service"
        self.cli("autosync", "--configs-only", "--variant", "server")
        self.assertFalse(timer.is_symlink())
        self.assertIn("OnCalendar=daily", timer.read_text())
        self.assertTrue(service.is_symlink())
        timer.write_text(timer.read_text().replace("daily", "weekly"))
        self.assertIn("OnCalendar=weekly", self.cli("--diff", "--dry-run", "--configs-only", status=1))
        self.cli("--remove", "autosync", answers="y\n")
        self.assertFalse(service.exists())

class VariantAndArchTests(unittest.TestCase):
    def test_variants_live_in_one_place(self):
        import catalog as cat
        self.assertIn("server", cat.VARIANTS)
        source = (ROOT/"installer/main.py").read_text()
        self.assertNotIn('"laptop"', source)

    def test_server_has_no_gui(self):
        items = catalog()
        for gui in ("hyprland", "kitty", "waybar", "gtk", "rofi"):
            with self.assertRaisesRegex(ValueError, "unavailable for server"):
                resolve(items, [gui], "server")
        plan = resolve(items, ["nvim"], "server")
        self.assertNotIn("wl-clipboard", plan.packages)
        self.assertNotIn("clipboard", plan.modules["nvim"])

    def test_cpu_arch_gating(self):
        items = catalog()
        with self.assertRaisesRegex(ValueError, "unavailable here \\(CPU aarch64"):
            resolve(items, ["cuda"], "desktop", machine="aarch64")
        self.assertIn("cuda", resolve(items, ["cuda"], "desktop", machine="x86_64").modules)
        # Missing arch means any CPU.
        self.assertIn("bash", resolve(items, ["bash"], "server", machine="riscv64").modules)

    def test_arch_gates_options(self):
        items = {"m": {"name": "M", "options": {"a": {"arch": ["x86_64"], "packages": ["p"]}}}}
        self.assertEqual(resolve(items, ["m"], "generic", machine="aarch64").modules["m"], [])
        self.assertEqual(resolve(items, ["m"], "generic", machine="x86_64").modules["m"], ["a"])

    def test_unknown_variant_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            module = Path(tmp)/"modules/x"
            module.mkdir(parents=True)
            (module/"module.toml").write_text('name = "X"\nvariants = ["headless"]\n')
            with self.assertRaisesRegex(ValueError, "unknown variants"):
                catalog(Path(tmp))


class RestoreTests(unittest.TestCase):
    setUp = InstallerTests.setUp
    cli = InstallerTests.cli

    def backups(self):
        return sorted((self.home/".local/state/dotfiles/backups").glob("install-*"))

    def test_restore_undoes_latest_run(self):
        rc = self.home/".bashrc"
        rc.write_text("mine")
        self.cli("--variant", "generic", "bash", "--configs-only", answers="y\n")
        self.assertTrue(rc.is_symlink())
        self.assertIn("1 replaced", self.cli("--restore", "--list"))
        preview = self.cli("--restore", "--dry-run")
        self.assertIn("put back .bashrc", preview)
        self.assertTrue(rc.is_symlink())
        self.cli("--restore", answers="y\n")
        self.assertEqual(rc.read_text(), "mine")
        self.assertFalse((self.home/".bash_profile").exists())
        self.assertIn("restored", self.cli("--restore", "--list"))
        self.assertIn("Nothing to restore", self.cli("--restore"))

    def test_restore_keeps_later_edits(self):
        self.cli("--variant", "generic", "kitty", "--configs-only")
        conf = self.home/".config/kitty/kitty.conf"
        conf.unlink()
        conf.write_text("edited by hand")
        out = self.cli("--restore", answers="y\n", status=1)
        self.assertIn("changed after that run", out)
        self.assertEqual(conf.read_text(), "edited by hand")

    def test_pick_by_timestamp_and_names_sort_by_time(self):
        self.cli("--variant", "generic", "bash", "--configs-only")
        self.cli("kitty", "--configs-only")
        first, second = self.backups()
        stamp = first.name.split("-")[1]
        self.assertRegex(stamp, r"^\d{8}T\d{12}$")
        self.assertIn("kitty", json.loads((second/"manifest.json").read_text())["created"].__str__())
        self.cli("--restore", first.name, "--dry-run")
        self.assertIn("No run named", self.cli("--restore", "nope", status=1))

    def test_xdg_state_home(self):
        self.env["XDG_STATE_HOME"] = str(self.home/"state")
        self.cli("--variant", "generic", "bash", "--configs-only")
        self.assertTrue((self.home/"state/dotfiles/selection.json").is_file())
        self.assertTrue(list((self.home/"state/dotfiles/backups").glob("install-*/manifest.json")))
        self.assertFalse((self.home/".local/state").exists())

    def test_restore_rejects_module_args(self):
        self.cli("--restore", "--profile", "blackpearl", status=2)


class DiffTests(unittest.TestCase):
    setUp = InstallerTests.setUp
    cli = InstallerTests.cli

    def plan(self, *modules):
        return resolve(catalog(), list(modules), "generic")

    def test_noninteractive_diff_prints_and_exits_1(self):
        self.cli("--variant", "generic", "kitty", "--configs-only")
        conf = self.home/".config/kitty/kitty.conf"
        conf.unlink()
        conf.write_text("font_size 99\n")
        out = self.cli("--diff", "--configs-only", status=1)
        self.assertIn(".config/kitty/kitty.conf (replaced)", out)
        self.assertIn("+font_size 99", out)
        self.assertEqual(conf.read_text(), "font_size 99\n")
        conf.unlink()
        self.cli("--sync", "kitty")
        self.assertIn("Already up to date", self.cli("--diff", "--configs-only"))

    def test_keep_repo_relinks_with_backup(self):
        import diff
        plan = self.plan("kitty")
        deploy_home(plan, self.home)
        conf = self.home/".config/kitty/kitty.conf"
        conf.unlink()
        conf.write_text("local\n")
        self.assertEqual(diff.run(plan, self.home, {}, ask=lambda *_: "r", out=lambda *_: None), 0)
        self.assertTrue(conf.is_symlink())
        self.assertEqual([p.read_text() for p in self.home.glob(".local/state/dotfiles/backups/*/files/.config/kitty/kitty.conf")],
                         ["local\n"])

    def test_keep_local_copies_into_module(self):
        import diff
        # Work on a copy of the module so the test never edits the checkout.
        repo = self.home/"repo"
        shutil.copytree(ROOT/"modules/kitty", repo/"modules/kitty")
        plan = resolve(catalog(), ["kitty"], "generic", root=repo)
        deploy_home(plan, self.home)
        conf = self.home/".config/kitty/kitty.conf"
        source = repo/"modules/kitty/home/.config/kitty/kitty.conf"
        conf.unlink()
        conf.write_text("local wins\n")
        diff.run(plan, self.home, {}, ask=lambda *_: "l", out=lambda *_: None)
        self.assertEqual(source.read_text(), "local wins\n")
        self.assertTrue(conf.is_symlink())

    def test_system_diff_batches_only_selected_files_and_rebuilds_once(self):
        import diff
        import initramfs
        from catalog import Plan
        a, b, c = [self.home / name for name in ("unit", "hook", "skipped")]
        a.write_text("local")
        src = self.home / "source"
        src.write_text("repo")
        files = dict.fromkeys((a, b, c), src)
        image = initramfs.TOOLS[0]
        with patch("diff.deploy_system") as deploy, patch("diff.command") as command, \
                patch("diff.reload_running") as reload:
            result = diff.run(Plan("desktop"), self.home, files,
                              ask=lambda item, _: "s" if item.rel == c else "r", out=lambda *_: None,
                              image_tool=image, feeds_image={a.relative_to("/"), b.relative_to("/")},
                              reloads={a: ["chosen"], c: ["skipped"]})
            self.assertEqual(result, 1)
            deploy.assert_called_once_with({a: src, b: src})
            reload.assert_called_once_with({"chosen"})
            command.assert_called_once_with(*image.rebuild)
            diff.run(Plan("desktop"), self.home, files, ask=lambda *_: "s", out=lambda *_: None,
                     image_tool=image, feeds_image={a.relative_to("/")})
            self.assertEqual(deploy.call_count, 1)
            self.assertEqual(command.call_count, 1)

    def test_generated_cannot_keep_local_and_skip_counts(self):
        import diff
        plan = self.plan("nvim")
        deploy_home(plan, self.home)
        options = self.home/".config/nvim/dotfiles_options.lua"
        options.write_text("custom")
        items = diff.collect(plan, self.home, {})
        self.assertEqual([(i.kind, i.choices) for i in items], [("generated", "rs")])
        self.assertEqual(diff.run(plan, self.home, {}, ask=lambda *_: "l", out=lambda *_: None), 1)
        self.assertEqual(options.read_text(), "custom")


class AppRemovalTests(unittest.TestCase):
    setUp = InstallerTests.setUp
    cli = InstallerTests.cli

    def test_saved_selection_forgets_deleted_modules(self):
        self.cli("--variant", "generic", "bash", "--configs-only")
        state = self.home/".local/state/dotfiles/selection.json"
        data = json.loads(state.read_text())
        data["roots"].append("retired-module")
        data["options"]["retired-module"] = []
        state.write_text(json.dumps(data))
        out = self.cli("--diff", "--dry-run", "--configs-only")
        self.assertNotIn("retired-module", out)
        # A dry run leaves the file alone.
        self.assertIn("retired-module", state.read_text())

    def test_deleted_modules_drop_out_silently_without_teardown(self):
        self.cli("--variant", "server", "bash", "--configs-only")
        state = self.home/".local/state/dotfiles/selection.json"
        data = json.loads(state.read_text())
        data.update(roots=data["roots"] + ["old-one", "old-two"], profile="dutchman")
        data["options"].update({"old-one": [], "old-two": ["x"]})
        state.write_text(json.dumps(data))
        out = self.cli("--sync")
        self.assertNotIn("old-", out)
        self.assertNotRegex(out, r"(?i)disable|uninstall|remov")
        self.assertTrue((self.home / ".bashrc").is_symlink())
        # --sync saved the selection without them.
        self.assertEqual(json.loads(state.read_text())["roots"], ["bash"])
        self.assertNotIn("old-", self.cli("--sync"))


class GitModuleTests(unittest.TestCase):
    def test_shared_defaults_only(self):
        plan = resolve(catalog(), ["git"], "generic")
        self.assertEqual(set(plan.links), {Path(".config/git/config")})
        text = (ROOT / "modules/git/home/.config/git/config").read_text()
        self.assertNotIn("[include", text)
        self.assertNotIn("[user]", text)
        self.assertNotIn("signingkey", text.lower())
        if shutil.which("git"):
            subprocess.run(["git", "config", "--file", ROOT / "modules/git/home/.config/git/config", "--list"],
                           check=True, capture_output=True)

class RetiredDesignTests(unittest.TestCase):
    """Guards against bringing back what the design dropped: personal app modules and package lists, .local overrides."""

    def test_no_app_modules_or_personal_packages(self):
        items = catalog()
        # Every module belongs to a menu section about the system; personal apps are the user's own job.
        self.assertNotIn("Apps", {v.get("category") for v in items.values()})
        self.assertFalse(hasattr(__import__("main"), "extra_packages"))
        for path in (ROOT / "profiles").glob("*.toml"):
            self.assertNotIn("packages", tomllib.loads(path.read_text()), path)

    def test_no_module_sources_a_local_override(self):
        for path in (ROOT / "modules").rglob("*"):
            if path.is_file() and path.suffix not in (".svg", ".png"):
                text = path.read_text(errors="replace")
                with self.subTest(path=path.relative_to(ROOT)):
                    self.assertNotRegex(text, r"local\.(sh|lua|conf|toml)|\.gitconfig\.local|local_files")

    def test_nothing_picks_a_profile_or_variant_for_the_user(self):
        # Profiles are chosen, never mapped from a hostname or guessed from the hardware.
        self.assertFalse((ROOT / "hosts").exists())
        self.assertFalse((ROOT / "installer/hosts.py").exists())
        self.assertFalse((ROOT / "profiles/generic.toml").exists())
        for path in (ROOT / "installer").glob("*.py"):
            text = path.read_text()
            with self.subTest(path=path.name):
                self.assertNotRegex(text, r"platform\.node|gethostname|chassis|power_supply|DOTFILES_HOST|[Ss]uggest")

    def test_nothing_tears_down_what_a_module_installed(self):
        # Leaving a module never uninstalls packages, stops or disables services, or deletes /etc files.
        for path in (ROOT / "installer").glob("*.py"):
            text = path.read_text()
            with self.subTest(path=path.name):
                self.assertNotRegex(text, r'"(disable|stop|mask)"|pacman", "-R|"(remove|purge|autoremove)"|rpm", "-e')


class AppearanceSplitTests(unittest.TestCase):
    def test_hyprland_starts_waybar_without_its_look(self):
        plan = resolve(catalog(), ["hyprland"], "desktop")
        self.assertIn("waybar", plan.packages)
        self.assertFalse({"waybar", "mako", "qt", "hypr-look", "hypr-animations"} & set(plan.modules))
        targets = {str(rel) for rel in plan.links}
        self.assertIn(".config/hypr/general.lua", targets)
        self.assertFalse({".config/hypr/appearance.lua", ".config/hypr/animations.lua"} & targets)

    def test_look_modules_supply_the_optional_files(self):
        plan = resolve(catalog(), ["hyprland", "hypr-look", "hypr-animations", "qt"], "desktop")
        targets = {str(rel) for rel in plan.links}
        for name in ("appearance", "animations", "qt"):
            self.assertIn(f".config/hypr/{name}.lua", targets)
            self.assertIn(f'"{name}"', (ROOT / "modules/hyprland/home/.config/hypr/hyprland.lua").read_text())

    def test_older_selection_keeps_what_it_installed(self):
        from main import upgrade_selection
        old = {"version": 3, "variant": "desktop", "roots": ["hyprland", "gtk"],
               "options": {"hyprland": ["bar", "qt"], "waybar": ["clock"], "mako": [], "qt": [], "gtk": []},
               "others": {"laptop": {"roots": ["bash"], "options": {"bash": []}}}}
        upgrade_selection(old)
        self.assertEqual(old["roots"], ["hyprland", "gtk", "waybar", "mako", "qt", "hypr-look", "hypr-animations"])
        self.assertEqual(old["options"]["hyprland"], ["bar"])
        self.assertEqual(old["others"]["laptop"]["roots"], ["bash"])
        before = json.dumps(old)
        upgrade_selection(old)
        self.assertEqual(json.dumps(old), before)

    def test_pnpm_option_and_yay_module(self):
        items = catalog()
        self.assertFalse(items["node"]["options"]["pnpm"].get("default", True))
        self.assertEqual(items["yay"]["backends"], ["pacman"])
        plan = resolve(items, ["yay"], "desktop")
        self.assertEqual(plan.extra, {("pacman", "aur"): {"yay-bin"}})



class SettingTests(unittest.TestCase):
    def values(self, *args, **kwargs):
        return resolve(catalog(), *args, **kwargs).values

    def test_variants_carry_no_files(self):
        self.assertEqual(sorted(map(str, (ROOT / "modules").glob("*/variants/*/*"))),
                         sorted(map(str, [*(ROOT / "modules").glob("*/variants/*/variant.toml"),
                                          # Settings can't write to /etc: the lid and sleep rules are for laptops only.
                                          ROOT / "modules/hibernate/variants/laptop/system"])))

    def test_stack_module_variant_profile(self):
        generic = {"output": "", "mode": "preferred", "position": "auto", "scale": 1}
        self.assertEqual(self.values(["hyprland"], "desktop")["hyprland"],
                         {"monitors": [generic], "brightness_keys": False})
        self.assertTrue(self.values(["hyprland"], "laptop")["hyprland"]["brightness_keys"])
        mine = self.values(["hyprland"], "desktop", profile="blackpearl")["hyprland"]["monitors"]
        self.assertEqual([m["output"] for m in mine], ["desc:AOC Q27G4 2S6RAHA036048", "desc:AOC 27G42E 2O5RAHA001971"])
        self.assertEqual(self.values(["hyprland"], "laptop", profile="silentmary")["hyprland"]["monitors"], [generic])
        self.assertEqual(self.values(["autosync"], "server")["autosync"], {"schedule": "daily"})

    def test_include_values_reach_the_lua_table(self):
        plan = resolve(catalog(), ["hyprland"], "desktop", profile="blackpearl")
        text = plan.generated[Path(".config/hypr/dotfiles_options.lua")]
        self.assertIn('["monitors"] = { { ["output"] = "desc:AOC Q27G4 2S6RAHA036048", ["mode"] = "2560x1440@180"', text)
        self.assertIn('["brightness_keys"] = false,', text)
        for exe in ("luac", "luac5.4", "luajit"):
            if shutil.which(exe):
                with tempfile.NamedTemporaryFile("w", suffix=".lua") as f:
                    f.write(text)
                    f.flush()
                    subprocess.run([exe, "-p" if exe.startswith("luac") else "-bl", f.name], check=True,
                                   capture_output=True)
                break

    def test_merge_replaces_one_key(self):
        from catalog import merge
        base = "[Unit]\nA=1\n\n[Timer]\nOnBootSec=2min\nOnCalendar=hourly\n\n[Install]\nWantedBy=t\n"
        self.assertEqual(merge(base, "Timer.OnCalendar", "daily"), base.replace("hourly", "daily"))
        self.assertEqual(merge("[S]\nkey = old\n", "S.key", True), "[S]\nkey = true\n")
        self.assertEqual(merge("[S]\na=1\n\n[T]\n", "S.b", 2), "[S]\na=1\nb=2\n\n[T]\n")
        self.assertEqual(merge("[S]\na=1\n", "T.b", "x"), "[S]\na=1\n\n[T]\nb=x\n")

    def test_values_are_checked(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "modules/m/home/.config/m").mkdir(parents=True)
            (root / "modules/m/home/.config/m/app.ini").write_text("[Main]\ncolor=red\n")
            (root / "profiles").mkdir()
            (root / "modules/m/module.toml").write_text(
                'name = "M"\nvalues = ".config/m/values.lua"\n'
                '[settings.size]\ndefault = 1\ndelivery = "include"\n'
                '[settings.color]\ndefault = "red"\ndelivery = "merge"\nfile = ".config/m/app.ini"\nkey = "Main.color"\n')
            for body, error in (('[settings.m]\nsize = "big"\n', "invalid m setting size"),
                                ('[settings.m]\nshape = 1\n', "invalid m setting shape"),
                                ('[settings.other]\nsize = 1\n', "unknown module other")):
                (root / "profiles/p.toml").write_text('variant = "generic"\nmodules = ["m"]\n' + body)
                with self.subTest(body=body), self.assertRaisesRegex(ValueError, error):
                    resolve(catalog(root), ["m"], "generic", root=root, profile="p")
            (root / "profiles/p.toml").write_text('variant = "generic"\nmodules = ["m"]\n[settings.m]\nsize = 2.5\ncolor = "blue"\n')
            plan = resolve(catalog(root), ["m"], "generic", root=root, profile="p")
            self.assertEqual(plan.generated[Path(".config/m/app.ini")], "[Main]\ncolor=blue\n")
            self.assertNotIn(Path(".config/m/app.ini"), plan.links)
            self.assertIn('["size"] = 2.5,', plan.generated[Path(".config/m/values.lua")])
            # A name that isn't a profile never reaches the filesystem.
            self.assertEqual(resolve(catalog(root), ["m"], "generic", root=root, profile="../p").values["m"]["size"], 1)
            (root / "modules/m/module.toml").write_text('name = "M"\n[settings.size]\ndefault = 1\ndelivery = "include"\n')
            with self.assertRaisesRegex(ValueError, "needs a values file"):
                catalog(root)

    def test_every_profile_resolves(self):
        for path in (ROOT / "profiles").glob("*.toml"):
            data = tomllib.loads(path.read_text())
            with self.subTest(profile=path.stem):
                resolve(catalog(), [m for m in data["modules"] if m not in ("unattended-upgrades", "dnf-automatic")],
                        data["variant"], profile=path.stem, graph_only=True, machine="x86_64")


class SwayTests(unittest.TestCase):
    def setUp(self):
        self.items = catalog()

    def test_sway_stands_in_for_hyprland_only_where_hyprland_is_missing(self):
        from catalog import substitute
        everywhere = lambda key: True
        no_hyprland = lambda key: key != "hyprland"
        roots = ["bash", "hyprland", "waybar"]
        self.assertEqual(substitute(roots, everywhere, self.items), roots)
        self.assertEqual(substitute(roots, no_hyprland, self.items), ["bash", "sway", "waybar"])
        self.assertEqual(substitute(["sway", "hyprland"], no_hyprland, self.items), ["sway"])
        self.assertEqual(substitute(["hyprland"], lambda key: False, self.items), ["hyprland"])

    def test_values_reach_a_json_file_for_sway(self):
        plan = resolve(self.items, ["sway"], "laptop")
        values = json.loads(plan.generated[Path(".config/sway/dotfiles_options.json")])
        self.assertTrue(values["terminal"])
        self.assertTrue(values["brightness_keys"])
        self.assertEqual(values["monitors"], [{"output": "", "mode": "preferred", "position": "auto", "scale": 1}])

    def options(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("sway_options", ROOT / "modules/sway/home/.config/sway/options.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_monitors_become_sway_output_commands(self):
        options = self.options()
        self.assertEqual(list(options.outputs([{"output": "", "mode": "preferred", "position": "auto", "scale": 1}])),
                         ["output * scale 1"])
        self.assertEqual(list(options.outputs([{"output": "desc:AOC Q27G4 X", "mode": "2560x1440@180",
                                                "position": "-1920x180", "scale": 1.5}])),
                         ['output "AOC Q27G4 X" mode 2560x1440@180Hz position -1920 180 scale 1.5'])

    def test_bindings_follow_the_menu_options(self):
        options = self.options()
        self.assertEqual(list(options.bindings({})), [])
        bound = list(options.bindings({"terminal": True, "media": True, "brightness_keys": True}))
        self.assertIn("bindsym $mod+q exec kitty", bound)
        self.assertTrue(any("XF86MonBrightnessUp" in b for b in bound))
        self.assertEqual([p[0] for p in options.programs({"bar": True, "lock": True, "clipboard": True})],
                         ["waybar", "swayidle", "wl-paste"])

    def test_waybar_lists_both_compositors_widgets(self):
        plan = resolve(self.items, ["waybar"], "desktop")
        layout = json.loads(plan.generated[Path(".config/waybar/layout.jsonc")])
        self.assertEqual(layout["modules-left"][:4],
                         ["hyprland/workspaces", "sway/workspaces", "hyprland/window", "sway/window"])

    def test_unknown_stand_in_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "modules/a").mkdir(parents=True)
            (root / "modules/a/module.toml").write_text('name = "A"\ninstead_of = ["nope"]\n')
            with self.assertRaisesRegex(ValueError, "instead_of"):
                catalog(root)


class ModuleDocsTests(unittest.TestCase):
    def test_module_reference_matches_the_manifests(self):
        p = subprocess.run([sys.executable, "-IB", ROOT / "installer/module_docs.py", "--check"],
                           capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, "Run python3 -IB installer/module_docs.py\n" + p.stdout + p.stderr)
