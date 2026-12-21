"""Auto-sync decisions and signature checks, against throwaway git repos and keys."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "installer"))
import autosync


class DecideTests(unittest.TestCase):
    def test_table(self):
        self.assertEqual(autosync.decide(0, 0, False, False)[0], "idle")
        self.assertEqual(autosync.decide(2, 0, True, True), ("skip", "uncommitted changes in the checkout"))
        self.assertIn("unpushed", autosync.decide(2, 1, False, True)[1])
        self.assertIn("not signed", autosync.decide(2, 0, False, False)[1])
        self.assertEqual(autosync.decide(2, 0, False, True), ("pull", "2 new commit(s)"))

    def test_ntfy_url_is_local(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {"XDG_CONFIG_HOME": tmp}
            self.assertIsNone(autosync.ntfy_url(env))
            (Path(tmp) / "dotfiles").mkdir()
            (Path(tmp) / "dotfiles/ntfy").write_text("https://ntfy.example/topic\n")
            self.assertEqual(autosync.ntfy_url(env), "https://ntfy.example/topic")


@unittest.skipUnless(shutil.which("git") and shutil.which("ssh-keygen"), "git and ssh-keygen needed")
class SyncTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.env = {**os.environ, "HOME": str(self.tmp), "GIT_CONFIG_GLOBAL": str(self.tmp / "gitconfig"),
                    "GIT_CONFIG_NOSYSTEM": "1", "XDG_CONFIG_HOME": str(self.tmp / "cfg")}
        patcher = patch.dict(os.environ, self.env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        for name in ("good", "evil"):
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", self.tmp / name], check=True)
        self.git("init", "-q", "--bare", "-b", "main", self.tmp / "origin.git", cwd=self.tmp)
        self.author = self.tmp / "author"
        self.git("clone", "-q", self.tmp / "origin.git", self.author, cwd=self.tmp)
        pub = (self.tmp / "good.pub").read_text().split()
        (self.author / ".allowed_signers").write_text(f'* namespaces="git" {pub[0]} {pub[1]}\n')
        script = self.author / "install.sh"
        report = {"schema_version": 1, "status": "ok", "pending": {}}
        script.write_text('#!/bin/sh\necho "$@" >> "$(dirname "$0")/.runs"\n'
                          f"echo '{json.dumps(report)}'\n")
        script.chmod(0o755)
        (self.author / ".gitignore").write_text(".runs\n")
        self.commit("good", "init")
        self.machine = self.tmp / "machine"
        self.git("clone", "-q", self.tmp / "origin.git", self.machine, cwd=self.tmp)
        autosync_repo = patch.object(autosync, "REPO", self.machine)
        autosync_repo.start()
        self.addCleanup(autosync_repo.stop)

    def git(self, *args, cwd=None):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *map(str, args)],
                              cwd=cwd or self.author, check=True, capture_output=True, text=True)

    def commit(self, key, message):
        (self.author / "file").write_text(message)
        self.git("add", "-A")
        self.git("-c", "gpg.format=ssh", "-c", f"user.signingkey={self.tmp / key}", "commit", "-q", "-S", "-m", message)
        self.git("push", "-q", "origin", "main")

    def run_sync(self):
        with patch.object(autosync, "notify") as notify:
            status = autosync.sync()
        return status, notify.call_args.args if notify.called else None

    def test_service_entrypoint(self):
        # Exercise the isolated interpreter exactly as systemd does, without touching a real remote.
        shutil.copytree(ROOT / "installer", self.machine / "installer")
        proc = subprocess.run([sys.executable, "-IB", self.machine / "installer/autosync.py"],
                              capture_output=True, text=True, env=self.env)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("up to date", proc.stdout)

    def test_failed_apply_retries_without_another_push(self):
        self.commit("good", "retry")
        real = subprocess.run
        with patch.object(autosync, "notify"), patch("autosync.subprocess.run") as run:
            def fail_sync(cmd, **kwargs):
                if "--sync" in cmd:
                    return subprocess.CompletedProcess(cmd, 1, "", "conflict")
                return real(cmd, **kwargs)
            run.side_effect = fail_sync
            self.assertEqual(autosync.sync(), 1)
        (self.machine / "file").write_text("local edit")
        self.assertEqual(self.run_sync()[0], 1)
        (self.machine / "file").write_text("retry")
        self.assertEqual(self.run_sync()[0], 0)
        self.assertEqual((self.machine / ".runs").read_text().split(), ["--sync", "--json"])
        self.assertEqual(self.run_sync(), (0, None))

    def test_signed_update_is_pulled_and_synced(self):
        self.commit("good", "second")
        status, note = self.run_sync()
        self.assertEqual(status, 0, note)
        self.assertEqual((self.machine / "file").read_text(), "second")
        self.assertEqual((self.machine / ".runs").read_text().split(), ["--sync", "--json"])
        self.assertEqual(self.run_sync(), (0, None))

    def test_manual_actions_are_not_failed_syncs(self):
        report = {"schema_version": 1, "status": "pending", "pending": {"packages": ["tool"]}}
        (self.author / "install.sh").write_text(f"#!/bin/sh\necho '{json.dumps(report)}'\n")
        self.commit("good", "requires tool")
        status, note = self.run_sync()
        self.assertEqual(status, 0)
        self.assertIn("packages: tool", note[1])
        self.assertEqual(self.run_sync(), (0, None))

    def test_invalid_report_preserves_retry(self):
        (self.author / "install.sh").write_text("#!/bin/sh\necho unrelated text\n")
        self.commit("good", "bad report")
        for _ in range(2):
            self.assertEqual(self.run_sync()[0], 1)
            self.assertTrue((self.machine / ".git/dotfiles-sync-pending").is_file())

    def test_unsigned_or_wrong_key_is_skipped(self):
        self.commit("evil", "sneaky")
        status, note = self.run_sync()
        self.assertEqual(status, 1)
        self.assertIn("not signed", note[1])
        self.assertEqual((self.machine / "file").read_text(), "init")

    def test_attacker_cannot_add_own_key(self):
        pub = (self.tmp / "evil.pub").read_text().split()
        with (self.author / ".allowed_signers").open("a") as f:
            f.write(f'* namespaces="git" {pub[0]} {pub[1]}\n')
        self.commit("evil", "adds own key")
        self.assertEqual(self.run_sync()[0], 1)

    def test_dirty_tree_is_skipped(self):
        self.commit("good", "second")
        (self.machine / "file").write_text("local edit")
        status, note = self.run_sync()
        self.assertEqual(status, 1)
        self.assertIn("uncommitted", note[1])
        self.assertEqual((self.machine / "file").read_text(), "local edit")


if __name__ == "__main__":
    unittest.main()
