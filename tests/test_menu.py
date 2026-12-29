"""Exercise selection logic and the real CLI with a pseudo-terminal."""
import curses
import os
from pathlib import Path
import pty
import select
import subprocess
import sys
import tempfile
import termios
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "installer"))
from menu import Selection, _row
from catalog import catalog, resolve
from module_tree import ModuleTree
import progress


def chained():
    """The real catalog with Hyprland's bar pulling the whole Waybar module, as it did before the
    Appearance split: the deepest shared-dependency chain (bar → network.menu → dmenu → rofi)."""
    items = catalog()
    items["hyprland"]["options"]["bar"] = {"name": "Waybar", "modules": ["waybar"]}
    return items
# Assertions use the Unicode set whatever terminal runs the tests.
progress.GLYPHS = progress.glyphs("xterm-256color")


class SelectionTests(unittest.TestCase):
    def test_toggle_keeps_cursor_and_manifest_order(self):
        state = Selection(["a", "b", "c"], {"c"})
        state.handle(curses.KEY_DOWN, 2)
        state.handle(32, 2)
        self.assertEqual(state.cursor, 1)
        self.assertEqual(state.handle(13, 2), ["b", "c"])
        state.handle(ord("n"), 2)
        self.assertEqual(state.handle(13, 2), [])
        state.handle(ord("a"), 2)
        self.assertEqual(state.handle(13, 2), state.keys)

    def test_scroll_and_resize(self):
        state = Selection(list("abcdef"), set())
        state.handle(curses.KEY_END, 2)
        self.assertEqual(list(state.viewport(2)), [4, 5])
        self.assertEqual(list(state.viewport(4)), [2, 3, 4, 5])
        state.handle(curses.KEY_DOWN, 2)
        self.assertEqual(list(state.viewport(2)), [0, 1])

    def test_single_choice(self):
        state = Selection(["desktop", "laptop"], set(), single=True)
        self.assertIsNone(state.handle(10, 5))
        state.handle(curses.KEY_UP, 5)
        self.assertEqual(state.handle(10, 5), ["laptop"])


class TerminalTests(unittest.TestCase):
    def launch(self, *args, preview=True):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.master, self.slave = pty.openpty()
        self.addCleanup(os.close, self.master)
        self.addCleanup(os.close, self.slave)
        termios.tcsetwinsize(self.slave, (12, 88))
        self.before = termios.tcgetattr(self.slave)
        env = dict(os.environ, GSETTINGS_BACKEND="keyfile", HOME=tmp.name, XDG_CONFIG_HOME=tmp.name + "/.config", TERM=os.getenv("TEST_TERM", "xterm-256color"))
        self.proc = subprocess.Popen([ROOT/"install.sh", *(["--dry-run"] if preview else []), "--configs-only", *args],
                                     stdin=self.slave, stdout=self.slave, stderr=self.slave,
                                     env=env, cwd=tmp.name)
        self.addCleanup(self.proc.wait)
        self.addCleanup(self.proc.kill)
        self.stream = b""

    def until(self, text):
        end = time.monotonic() + 4
        while text not in self.stream:
            if not select.select([self.master], [], [], max(0, end-time.monotonic()))[0]:
                self.fail(f"Missing {text!r} in {self.stream[-600:]!r}")
            self.stream += os.read(self.master, 65536)
        before, self.stream = self.stream.split(text, 1)
        return before

    def test_profile_space_and_cancel(self):
        self.launch()
        self.until(b"Profile or variant")
        initial = self.until(b"q quit")
        self.assertNotIn(b"(*)", initial)
        self.assertIn(b"Move to a choice", initial)
        os.write(self.master, b"\r")
        time.sleep(0.1)
        self.assertEqual(select.select([self.master], [], [], 0.1)[0], [])
        profiles = sorted(p.stem for p in (ROOT / "profiles").glob("*.toml"))
        os.write(self.master, b"\x1bOH" + b"j" * profiles.index("silentmary") + b"\r")
        self.until(b"Modules")
        self.until(b"Space toggle")
        os.write(self.master, b" ")
        delta = self.until(b"x")
        self.assertNotIn(b"Modules", delta)
        os.write(self.master, b"\x1b")
        self.until(b"Profile")
        self.until(b"(*) silentmary")
        os.write(self.master, b"\r")
        self.until(b"Modules")
        self.until(b"] System  ")
        os.write(self.master, b"q")
        self.until(b"Cancelled.")
        self.assertEqual(self.proc.wait(3), 1)
        self.assertEqual(self.before, termios.tcgetattr(self.slave))

    def test_feature_choice_reaches_dry_run(self):
        self.launch("--variant", "generic", "nvim", "-i")
        self.until(b"Space toggle")
        os.write(self.master, b"ljn\x1b[B \r")
        output = self.until(b"[x] nvim typescript")
        self.assertNotIn(b"Enter finish", output)
        self.assertEqual(self.proc.wait(3), 0)
        self.assertEqual(self.before, termios.tcgetattr(self.slave))

    def test_feature_back_and_review(self):
        self.launch("--variant", "generic", "hyprland", "nvim", "-i", preview=False)
        self.until(b"[x] Hyprland")
        # Clear Hyprland features, collapse, edit Neovim on this same screen.
        os.write(self.master, b"ljn hhjljnj")
        self.until(b"TypeScript")
        os.write(self.master, b" \r")
        self.until(b"Go ahead?")
        os.write(self.master, b"\x1b")
        self.until(b"[x] Hyprland")
        self.until(b"TypeScript")
        os.write(self.master, b"q")
        self.assertEqual(self.proc.wait(3), 1)
        self.assertEqual(self.before, termios.tcgetattr(self.slave))

    def test_escape_at_first_step_stays(self):
        self.launch()
        self.until(b"Profile")
        os.write(self.master, b"\x1b")
        time.sleep(0.15)
        self.assertIsNone(self.proc.poll())
        os.write(self.master, b"q")
        self.assertEqual(self.proc.wait(3), 1)

    def test_feature_tree_live(self):
        self.launch("--variant", "generic", "hyprland", "-i")
        self.until(b"Space toggle")
        os.write(self.master, b"ljnjj ")
        self.until(b"[ ] Rofi launcher")
        self.until(b"[x] Start Waybar")
        os.write(self.master, b"k ")
        self.until(b"[x] Rofi launcher")
        os.write(self.master, b"\r")
        output = self.until(b"User files: ")
        self.assertIn(b"[x] hyprland launcher, bar", output)
        self.assertIn(b"[+] rofi", output)
        self.assertNotIn(b"[+] kitty", output)
        # Starting Waybar no longer drags in its look: that's Appearance → Bar (Waybar).
        self.assertNotIn(b"[+] waybar", output)
        self.assertEqual(self.proc.wait(3), 0)

    def test_quiet_plan_and_progress(self):
        self.launch("--variant", "generic", "bash", preview=False)
        output = self.until(b"Done (")
        self.assertRegex(output, rb"Full log: \S+\r?\n$")
        self.assertRegex(self.until(b")"), rb"^\d+s$")
        self.assertNotRegex(output, rb"User files +\S+ +\d+s")
        self.assertIn(b"User files: ", output)
        self.assertNotIn(b"  create ", output)
        self.assertIn("✓ User files".encode(), output)
        self.assertEqual(self.proc.wait(3), 0)
        self.assertEqual(self.before, termios.tcgetattr(self.slave))


class SectionTests(unittest.TestCase):
    def setUp(self):
        # The fixture offers every module, x86_64-only ones included, so view it as that CPU on any runner.
        machine = mock.patch("catalog.MACHINE", "x86_64")
        machine.start()
        self.addCleanup(machine.stop)
        self.items = catalog()
        self.tree = ModuleTree(self.items, "desktop", list(self.items), ["bash"], grouped=True)

    def test_starts_with_closed_sections_only(self):
        rows = [self.tree.describe(i)[0] for i in range(len(self.tree.rows))]
        self.assertTrue(all(r.section for r in self.tree.rows), rows)
        self.assertEqual([r.section for r in self.tree.rows][:5], ["Shell", "Desktop", "Appearance", "Development", "System"])
        shell = rows[0]
        self.assertRegex(shell, r"^▸ \[-\] Shell +1/\d+$")
        self.assertNotIn("Bash", "".join(rows))

    def test_open_section_lists_modules_by_name_without_category(self):
        tree = self.tree
        tree.cursor = 0
        tree.handle(curses.KEY_RIGHT, 40)
        names = [tree.describe(i)[0] for i, r in enumerate(tree.rows) if not r.section]
        self.assertTrue(names and all("Shell /" not in n for n in names), names)
        self.assertEqual(names, sorted(names, key=lambda n: n.split("] ", 1)[1].casefold()))
        # Modules stay closed: no packages or options until one is opened.
        self.assertFalse(any(r.package or r.option for r in tree.rows))
        tree.cursor = 1
        tree.handle(curses.KEY_LEFT, 40)
        self.assertEqual(tree.cursor, 0)

    def test_space_on_a_section_ticks_all_then_none(self):
        tree = self.tree
        shell = [k for k, v in self.items.items() if v.get("category") == "Shell" and k in tree.available
                 and k not in tree.plan.required_by]
        tree.cursor = 0
        tree.handle(32, 40)
        self.assertTrue(set(shell) <= set(tree.plan.modules))
        self.assertTrue(tree.describe(0)[0].startswith("▸ [x] Shell"))
        tree.handle(32, 40)
        self.assertFalse(set(shell) & tree.chosen)
        self.assertTrue(tree.describe(0)[0].startswith("▸ [ ] Shell "))

    def test_all_and_none_work_on_a_section_row(self):
        tree = self.tree
        tree.cursor = 0
        tree.handle(ord("a"), 40)
        tops = {k for keys in tree.sections().values() for k in keys}
        opt_in = {k for k in tops if tree.items[k].get("opt_in")}
        self.assertTrue(tops - opt_in <= set(tree.plan.modules))
        self.assertFalse(opt_in & tree.chosen)
        self.assertTrue(all(tree.describe(i)[0].startswith("▸ [x]") for i in range(len(tree.rows))))
        tree.handle(ord("n"), 40)
        self.assertFalse(tree.chosen)

    def test_console_arrows_are_ascii(self):
        self.addCleanup(setattr, progress, "GLYPHS", progress.GLYPHS)
        progress.GLYPHS = progress.glyphs("linux")
        self.assertTrue(self.tree.describe(0)[0].startswith("> "))


class DependencyTests(unittest.TestCase):
    def test_explicit_and_automatic_rofi(self):
        plan = resolve(chained(), ["waybar"], "desktop", graph_only=True)
        self.assertEqual(_row("rofi", "Rofi", set(), plan), "[+] Rofi  ← networkmanager-dmenu")
        self.assertEqual(_row("rofi", "Rofi", {"rofi"}, plan), "[x] Rofi  ← networkmanager-dmenu")
        self.assertFalse(plan.links)

    def test_all_requesters_and_preview_consistency(self):
        items = chained()
        for opts in (["bar", "launcher", "emoji"], ["bar"], ["clipboard"], []):
            def choose(key, specs, defaults):
                return opts if key == "hyprland" else defaults

            plan = resolve(items, ["hyprland"], "laptop", choose)
            graph = resolve(items, ["hyprland"], "laptop", choose, graph_only=True)
            self.assertEqual(plan.modules, graph.modules)
            self.assertEqual(plan.required_by, graph.required_by)
            callers = graph.required_by.get("rofi", {})
            self.assertEqual("networkmanager-dmenu" in callers, "bar" in opts)
            self.assertEqual(callers.get("hyprland", set()), set(opts) - {"bar", "clipboard"})
            self.assertEqual("cliphist" in graph.modules, "clipboard" in opts)
            self.assertEqual("rofi" in graph.modules, bool(callers))


class InlineTreeTests(unittest.TestCase):
    def setUp(self):
        # The fixture offers every module, x86_64-only ones included, so view it as that CPU on any runner.
        machine = mock.patch("catalog.MACHINE", "x86_64")
        machine.start()
        self.addCleanup(machine.stop)
        items = chained()
        self.model = ModuleTree(items, "desktop", items, ["hyprland", "nvim"])

    def focus(self, *path):
        tree = self.model
        for depth in range(1, len(path) + 1):
            tree.cursor = next(i for i, row in enumerate(tree.rows) if row.path == path[:depth])
            if depth < len(path) and path[:depth] not in tree.open:
                tree.handle(curses.KEY_RIGHT, 10)

    def test_collapsed_roots_exclude_only_automatic(self):
        tree = self.model
        self.assertFalse(tree.open)
        self.assertEqual([r.path for r in tree.rows], [
            (key,) for key in tree.available if key in tree.chosen or key not in tree.plan.modules])
        for key in ("hyprland", "nvim"):
            self.focus(key)
            self.assertIn("▸", tree.describe(tree.cursor)[0])

    def test_each_requester_shows_its_own_dependency(self):
        tree = self.model
        for option, module in (("launcher", "rofi"), ("clipboard", "cliphist"), ("emoji", "rofi")):
            self.focus("hyprland", "." + option)
            self.assertIn(module, tree.hint())
            self.assertFalse(tree.rows[tree.cursor].children)
        self.focus("hyprland", ".bar", ".network", ".network.menu", "rofi")
        self.assertEqual(sum(r.module == "rofi" for r in tree.rows), 1)
        self.assertNotIn(("rofi",), [r.path for r in tree.rows])

    def test_restore_unchecked_in_original_order_without_moving_focus(self):
        tree = self.model
        self.focus("nvim", ".cpp")
        tree.handle(32, 10)
        self.assertEqual(tree.rows[tree.cursor].path, ("nvim", ".cpp"))
        roots = [r.module for r in tree.rows if len(r.path) == 1]
        self.assertEqual(roots, [k for k in tree.available if k in roots])
        self.focus("clang")
        self.assertIn("[ ]", tree.describe(tree.cursor)[0])

    def test_shared_dependency_stays_automatic(self):
        tree = self.model
        for opt in ("launcher", "clipboard", "emoji"):
            self.focus("hyprland", "." + opt)
            tree.handle(32, 10)
        self.assertEqual(list(tree.plan.required_by["rofi"]), ["networkmanager-dmenu"])
        self.assertNotIn(("rofi",), [r.path for r in tree.rows])
        self.focus("hyprland", ".bar", ".network", ".network.menu", "rofi")
        tree.handle(32, 10)
        self.focus("hyprland", ".bar")
        tree.handle(32, 10)
        self.assertNotIn("waybar", tree.plan.modules)
        self.assertNotIn("rofi", tree.roots)
        self.assertNotIn("rofi", tree.plan.modules)
        self.focus("rofi")
        tree.handle(32, 10)
        self.assertIn("rofi", tree.roots)

    def test_nested_and_bulk_actions_do_not_promote_automatic(self):
        tree = self.model
        self.focus("hyprland", ".bar")
        tree.handle(curses.KEY_RIGHT, 10)
        self.focus("hyprland", ".bar", ".network", ".network.menu")
        tree.handle(32, 10)
        self.assertNotIn("networkmanager-dmenu", tree.roots)
        self.focus("hyprland")
        automatic = set(tree.plan.modules) - set(tree.roots)
        tree.handle(ord("a"), 10)
        self.assertFalse(automatic.intersection(tree.roots))
        opt_in = {k for k in tree.available if tree.items[k].get("opt_in")}
        self.assertEqual(set(tree.plan.modules), set(tree.available) - opt_in)

    def test_explicit_to_automatic_is_one_way_while_required(self):
        tree = self.model
        tree.chosen.add("rofi")
        tree.refresh()
        self.assertNotIn(("rofi",), [r.path for r in tree.rows])
        self.focus("hyprland", ".bar", ".network", ".network.menu", "rofi")
        tree.handle(32, 10)
        self.assertTrue(tree.automatic(tree.rows[tree.cursor]))
        self.assertNotIn("rofi", tree.roots)

    def test_menu_toggle_preserves_independent_shortcuts(self):
        tree = self.model
        self.focus("hyprland", ".bar", ".network", ".network.menu")
        tree.handle(32, 10)
        self.assertNotIn("networkmanager-dmenu", tree.plan.modules)
        self.assertEqual(set(tree.plan.required_by["rofi"]), {"hyprland"})
        # The nmtui fallback still opens in Kitty.
        self.assertEqual(set(tree.plan.required_by["kitty"]), {"hyprland", "waybar"})
        self.focus("hyprland", ".bar", ".network")
        tree.handle(32, 10)
        self.assertFalse(tree.rows[tree.cursor].children)
        tree.handle(32, 10)
        self.focus("hyprland", ".bar", ".network", ".network.menu")
        self.assertIn("[ ]", tree.describe(tree.cursor)[0])
        tree.handle(32, 10)
        self.assertIn("networkmanager-dmenu", tree.plan.modules)

    def test_saved_options_on_first_render(self):
        items = chained()
        tree = ModuleTree(items, "laptop", items, ["hyprland"],
                          {"hyprland": ["bar"], "waybar": ["network", "obsolete"]})
        self.assertEqual(tree.plan.modules, {"waybar": ["network"], "hyprland": ["bar"]})
        self.assertFalse(tree.open)
        self.assertNotIn("networkmanager-dmenu", tree.plan.modules)

    def test_nested_options_from_manifest(self):
        items = {"outer": {"name": "Outer", "dependencies": ["inner"]},
                 "inner": {"name": "Inner", "options": {"feature": {"packages": ["tool"]}}}}
        tree = ModuleTree(items, "generic", items, ["outer"])
        for _ in range(4):
            tree.handle(curses.KEY_RIGHT, 5)
        self.assertEqual(tree.rows[tree.cursor].path, ("outer", "inner", ".feature"))
        tree.handle(32, 5)
        tree.handle(curses.KEY_LEFT, 5)
        tree.handle(curses.KEY_LEFT, 5)
        self.assertNotIn("tool", tree.plan.packages)
        self.assertEqual(tree.options("inner", items["inner"]["options"], []), [])
        self.assertEqual(tree.rows[tree.cursor].path, ("outer", "inner"))

    def test_feature_choice_survives_collapse_and_reselection(self):
        tree = self.model
        self.focus("nvim", ".cpp")
        for key in [32, curses.KEY_LEFT, curses.KEY_LEFT, 32, 32, curses.KEY_RIGHT]:
            tree.handle(key, 5)
        self.assertNotIn("clang", tree.plan.modules)
        self.focus("nvim", ".cpp")
        self.assertIn("[ ]", tree.describe(tree.cursor)[0])
        self.assertIn("clang", tree.plan.packages)  # Arduino still uses clangd

    def test_single_target_inlines_its_own_settings_and_requirements(self):
        items = {
            "app": {"name": "App", "options": {"panel": {"modules": ["panel"]}}},
            "panel": {"name": "Panel", "dependencies": ["icons"],
                      "options": {"clock": {"modules": ["time"]}}},
            "icons": {"name": "Icons"},
            "time": {"name": "Time"},
        }
        self.model = model = ModuleTree(items, "generic", items, ["app"])
        self.focus("app", ".panel", ".clock")
        self.assertEqual(model.rows[model.cursor].module, "panel")
        self.assertFalse(any(row.module == "panel" and not row.option for row in model.rows))
        model.handle(32, 5)
        self.assertNotIn("time", model.plan.modules)
        self.focus("app", ".panel", "icons")
        self.assertTrue(model.automatic(model.rows[model.cursor]))
        self.focus("app", ".panel")
        model.handle(32, 5)
        self.assertNotIn("panel", model.plan.modules)
        self.focus("panel")
        self.assertIn("[ ]", model.describe(model.cursor)[0])

    def test_multiple_targets_remain_distinct(self):
        items = {"app": {"name": "App", "options": {"both": {"modules": ["one", "two"]}}},
                 "one": {"name": "One"}, "two": {"name": "Two"}}
        self.model = ModuleTree(items, "generic", items, ["app"])
        for target in ("one", "two"):
            self.focus("app", ".both", target)
            self.assertTrue(self.model.automatic(self.model.rows[self.model.cursor]))

    def test_standalone_waybar_then_hyprland(self):
        items = chained()
        self.model = model = ModuleTree(items, "desktop", items, ["waybar"])
        self.focus("hyprland")
        model.handle(32, 10)
        self.assertEqual(model.roots, ["hyprland"])
        self.assertNotIn(("waybar",), [row.path for row in model.rows])
        self.focus("hyprland", ".bar")
        model.handle(32, 10)
        self.assertNotIn("waybar", model.plan.modules)
        self.focus("waybar")
        self.assertIn("[ ]", model.describe(model.cursor)[0])
        model.handle(32, 10)
        self.focus("hyprland", ".bar")
        self.assertNotIn("still included", model.describe(model.cursor)[0])
        self.assertIn("standalone", model.hint())
        model.handle(32, 10)
        self.assertNotIn("waybar", model.roots)
        self.assertNotIn(("waybar",), [row.path for row in model.rows])

    def test_select_all_discards_transitive_roots(self):
        items = {"child": {"name": "Child"},
                 "middle": {"name": "Middle", "dependencies": ["child"]},
                 "parent": {"name": "Parent", "dependencies": ["middle"]}}
        tree = ModuleTree(items, "generic", items, [])
        tree.handle(ord("a"), 10)
        self.assertEqual(tree.roots, ["parent"])
        self.assertEqual([row.module for row in tree.rows], ["parent"])
        tree.handle(32, 10)
        self.assertFalse(tree.plan.modules)
        self.assertEqual([row.module for row in tree.rows], list(items))

    def test_combined_cli_uses_same_roots_in_any_order(self):
        for requested in (["hyprland", "waybar"], ["waybar", "hyprland"]):
            plan = resolve(chained(), requested, "desktop")
            self.assertEqual(plan.independent(requested), ["hyprland"])
            self.assertIn("waybar", plan.modules)


class ConsoleRepaintTests(unittest.TestCase):
    def test_menu_repaints_on_a_text_console(self):
        import menu
        from unittest import mock
        screen = mock.MagicMock()
        screen.getmaxyx.return_value = (24, 80)
        keys = iter([-1, ord("q")])
        screen.getch.side_effect = lambda: next(keys)
        writes = []
        state = mock.MagicMock(spec=["cursor", "keys", "viewport", "handle"])
        state.cursor, state.keys = 0, [0]
        state.viewport.return_value = range(1)
        out = mock.MagicMock()
        out.write.side_effect = writes.append
        with mock.patch.object(menu.progress, "on_text_console", return_value=True), \
             mock.patch.object(menu.sys, "stdout", out), mock.patch.object(menu.theme, "styles",
                                                                          return_value=__import__("collections").defaultdict(str)), \
             mock.patch.object(menu.curses, "set_escdelay"), mock.patch.object(menu.curses, "curs_set"):
            with self.assertRaises(SystemExit):
                menu._screen(screen, "Title", {0: "Only"}, state, False)
        screen.timeout.assert_called_with(1000)
        # Both frames paint every line, though nothing changed in between.
        self.assertEqual(sum("Only" in w for w in writes), 2)


    def test_console_is_wiped_after_the_menu(self):
        import menu
        from unittest import mock
        out = mock.MagicMock()
        with mock.patch.object(menu.progress, "on_text_console", return_value=True), \
             mock.patch.object(menu.curses, "wrapper", return_value=["bash"]), mock.patch.object(menu.sys, "stdout", out):
            self.assertEqual(menu._display("t", {}, None, False), ["bash"])
        out.write.assert_called_with("\x1b[H\x1b[2J")
        out.reset_mock()
        with mock.patch.object(menu.progress, "on_text_console", return_value=False), \
             mock.patch.object(menu.curses, "wrapper", return_value=["bash"]), mock.patch.object(menu.sys, "stdout", out):
            menu._display("t", {}, None, False)
        out.write.assert_not_called()

class EarlySudoTests(unittest.TestCase):
    def run_installer(self, *args):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        bin_dir = Path(tmp.name) / "bin"
        bin_dir.mkdir()
        log = Path(tmp.name) / "sudo.log"
        (bin_dir / "sudo").write_text(f'#!/bin/sh\necho "$*" >> {log}\n')
        (bin_dir / "sudo").chmod(0o755)
        master, slave = pty.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)
        termios.tcsetwinsize(slave, (12, 88))
        env = dict(os.environ, HOME=tmp.name, XDG_CONFIG_HOME=tmp.name + "/.config", TERM="xterm-256color",
                   PATH=f"{bin_dir}:{os.environ['PATH']}")
        proc = subprocess.Popen([ROOT/"install.sh", *args], stdin=slave, stdout=slave, stderr=slave,
                                env=env, cwd=tmp.name)
        self.addCleanup(proc.kill)
        output = b""
        end = time.monotonic() + 8
        while b"Profile" not in output and b"Modules" not in output and time.monotonic() < end:
            if select.select([master], [], [], 0.5)[0]:
                output += os.read(master, 65536)
        os.write(master, b"q")
        proc.wait(5)
        return log.read_text() if log.exists() else ""

    def test_sudo_is_asked_before_the_menu(self):
        self.assertIn("-v", self.run_installer().splitlines()[:1])

    def test_previews_never_ask(self):
        self.assertEqual(self.run_installer("--dry-run"), "")


class OptInTests(unittest.TestCase):
    def test_select_all_leaves_opt_in_modules_alone(self):
        from menu import Selection
        state = Selection(["bash", "testing", "git"], set(), manual={"testing"})
        state.handle(ord("a"), 10)
        self.assertEqual(state.chosen, {"bash", "git"})
        state.cursor = 1
        state.handle(ord(" "), 10)
        state.handle(ord("a"), 10)
        self.assertEqual(state.chosen, {"bash", "git", "testing"})
