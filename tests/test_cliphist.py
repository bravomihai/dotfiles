"""The clipboard picker, with stand-ins for its list, cliphist and both compositors."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "modules/cliphist/home/.local/bin/cliphist-pick"


class PickTests(unittest.TestCase):
    def pick(self, app, sway=False, cancel=False, after=None, first="2\\tnew", row=0):
        """Run the picker with app focused; return the commands it ran, one per line."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            tree = {"nodes": [{"id": 1, "nodes": [], "floating_nodes": [
                {"id": 7, "pid": 42, "focused": True, "app_id": app}]}]}
            (tmp / "tree").write_text(json.dumps(tree))
            for name, body in {
                "pkill": "exit 1",
                "cliphist": 'if [ "$1" = list ]; then printf "$FIRST\\n1\\told\\n"; else [ "$2" ] || cat; fi',
                "wl-copy": 'echo wl-copy "$@" $(cat) >>$LOG',
                "wtype": 'echo wtype "$@" >>$LOG',
                "sleep": "",
                "swaymsg": 'if [ "$1" = -t ]; then cat $DIR/tree; else echo swaymsg "$@" >>$LOG; fi',
                "hyprctl": 'if [ "$1" = dispatch ]; then echo "$2" >>$LOG; exit; fi\n'
                           'id=abc; [ -e $DIR/seen ] && id=$AFTER; : >$DIR/seen\n'
                           '[ "$APP" ] && printf "Window %s -> title:\\n\\tclass: %s\\n" $id "$APP" || echo Invalid',
            }.items():
                (tmp / name).write_text(f"#!/bin/sh\n{body}\n")
                (tmp / name).chmod(0o755)
            # The picker runs the list that sits next to it. This one picks the given row and notes the pictures.
            script = shutil.copy(SCRIPT, tmp)
            (tmp / "cliphist-menu").write_text(
                "import pathlib, sys\nfolder = pathlib.Path(sys.argv[1])\n"
                f"pathlib.Path({str(tmp / 'pictures')!r}).write_text(' '.join(p.name for p in folder.glob('image-*')))\n"
                + ("" if cancel else f"print((folder / 'list').read_text().splitlines()[{row}])\n"))
            env = {k: v for k, v in os.environ.items() if k != "SWAYSOCK"}
            env |= {"PATH": f"{tmp}:{env['PATH']}", "LOG": str(tmp / "log"), "DIR": str(tmp), "APP": app,
                    "AFTER": after or "abc", "FIRST": first, "XDG_RUNTIME_DIR": str(tmp)} | ({"SWAYSOCK": "x"} if sway else {})
            subprocess.run([script], env=env, check=True, timeout=10)
            self.pictures = (tmp / "pictures").read_text()
            self.assertEqual(list(tmp.glob("cliphist-pick.*")), [], "the pictures were left behind")
            log = tmp / "log"
            return log.read_text().splitlines() if log.exists() else []

    def test_hyprland_pastes_with_the_right_keys(self):
        for app, mods in (("brave-browser", "CTRL"), ("kitty", "CTRL SHIFT")):
            self.assertEqual(self.pick(app), [
                "wl-copy 2 new",
                f'hl.dsp.send_shortcut({{ mods = "{mods}", key = "V", window = "address:0xabc" }})'])

    def test_hyprland_returns_to_the_first_window(self):
        self.assertIn('hl.dsp.focus({ window = "address:0xabc" })', self.pick("kitty", after="def"))

    def test_sway_pastes_with_the_right_keys(self):
        for app, keys in (("brave-browser", "-M ctrl v"), ("kitty", "-M ctrl -M shift v")):
            self.assertEqual(self.pick(app, sway=True),
                             ["wl-copy 2 new", "swaymsg [con_id=7] focus", f"wtype -s 50 {keys}"])

    def test_pictures_are_miniatures_and_keep_their_type(self):
        log = self.pick("brave-browser", first="5\\t[[ binary data 13 KiB png 1600x900 ]]")
        self.assertEqual(self.pictures, "image-5")
        self.assertEqual(log[0], "wl-copy --type image/png 5 [[ binary data 13 KiB png 1600x900 ]]")

    def test_second_entry(self):
        self.assertEqual(self.pick("", row=1), ["wl-copy 1 old"])

    def test_cancel_changes_nothing(self):
        self.assertEqual(self.pick("kitty", cancel=True), [])

    def test_no_window_only_copies(self):
        self.assertEqual(self.pick(""), ["wl-copy 2 new"])


if __name__ == "__main__":
    unittest.main()
