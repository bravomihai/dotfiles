import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "installer"))
import adopt
from catalog import catalog


class AdoptTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / "home"
        self.root = Path(tmp.name) / "repo"
        (self.root / "modules").mkdir(parents=True)
        shutil.copy(ROOT / "ignore.toml", self.root)
        shutil.copytree(ROOT / "modules/git", self.root / "modules/git")
        shutil.copytree(ROOT / "modules/bash", self.root / "modules/bash")
        (self.home / ".config").mkdir(parents=True)

    def write(self, rel, text):
        path = self.home / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def test_unmanaged_skips_known_ignored_and_linked(self):
        self.write(".config/foot/foot.ini", "font=mono\n")
        self.write(".config/git/config", "x")          # owned by the git module
        self.write(".cache/junk", "x")                 # ignored
        self.write(".tmux.conf", "set -g mouse on\n")
        (self.home / ".config/linked").symlink_to(self.root / "modules")
        self.assertEqual(adopt.unmanaged(self.home, catalog(self.root), self.root), [".config/foot", ".tmux.conf"])

    def test_module_names(self):
        self.assertEqual(adopt.module_name(".tmux.conf"), "tmux")
        self.assertEqual(adopt.module_name(".config/foot"), "foot")
        self.assertEqual(adopt.module_name(".config/pavucontrol.ini"), "pavucontrol")

    def test_adopt_copies_and_writes_manifest(self):
        self.write(".config/foot/foot.ini", "font=mono\n")
        name = adopt.adopt(self.home, Path(".config/foot"), self.root)
        self.assertEqual(name, "foot")
        self.assertEqual((self.root / "modules/foot/home/.config/foot/foot.ini").read_text(), "font=mono\n")
        self.assertIn("foot", catalog(self.root))
        with self.assertRaisesRegex(ValueError, "already exists"):
            adopt.adopt(self.home, Path(".config/foot"), self.root)

    def test_hard_refusals(self):
        cases = {
            ".config/app/token.json": "{}",
            ".config/app/config": "-----BEGIN OPENSSH PRIVATE KEY-----\nabc\n",
            ".config/app/env": "API_KEY=abcdefghijklmnop\n",
            ".config/app/gh": "ghp_" + "a" * 36,
        }
        for rel, text in cases.items():
            with self.subTest(rel):
                shutil.rmtree(self.home / ".config/app", ignore_errors=True)
                self.write(rel, text)
                with self.assertRaisesRegex(ValueError, "Refusing"):
                    adopt.adopt(self.home, Path(".config/app"), self.root)
                self.assertFalse((self.root / "modules/app").exists())

    def test_refuses_ignored_local_and_symlinked(self):
        self.write(".ssh/config", "Host x\n")
        self.assertIn(".ssh is in ignore.toml", adopt.refusals(self.home, Path(".ssh"), catalog(self.root), self.root))
        self.write(".config/bash/local.sh", "export X=1\n")
        self.assertTrue(any("local-only" in r for r in
                            adopt.refusals(self.home, Path(".config/bash/local.sh"), catalog(self.root), self.root)))
        self.write(".config/linky/real", "x")
        (self.home / ".config/linky/link").symlink_to(self.home / ".config/linky/real")
        self.assertTrue(any("symlink" in r for r in
                            adopt.refusals(self.home, Path(".config/linky"), catalog(self.root), self.root)))

    def test_cli_preview_never_writes(self):
        self.write(".config/foot/foot.ini", "x\n")
        env = dict(os.environ, HOME=str(self.home), XDG_STATE_HOME=str(self.home / ".local/state"))
        proc = subprocess.run([ROOT / "install.sh", "--adopt", ".config/foot", "--dry-run"], env=env,
                              capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("modules/foot", proc.stdout)
        self.assertFalse((ROOT / "modules/foot").exists())


if __name__ == "__main__":
    unittest.main()
