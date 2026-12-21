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
import machine
import signers


class DecideTests(unittest.TestCase):
    def test_table(self):
        self.assertEqual(autosync.decide(0, 0, False, False)[0], "idle")
        self.assertEqual(autosync.decide(2, 0, True, True), ("skip", "uncommitted changes in the checkout"))
        self.assertIn("unpushed", autosync.decide(2, 1, False, True)[1])
        self.assertIn("not signed", autosync.decide(2, 0, False, False)[1])
        self.assertEqual(autosync.decide(2, 0, False, True), ("pull", "2 new commit(s)"))

    def test_notify_url_comes_from_config(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"XDG_CONFIG_HOME": tmp}), \
                patch.object(autosync, "REPO", Path(tmp)), patch("urllib.request.urlopen") as urlopen, \
                patch.object(autosync.shutil, "which", return_value=None):
            autosync.notify("t", "b")
            urlopen.assert_not_called()
            (Path(tmp) / "dotfiles").mkdir()
            (Path(tmp) / "dotfiles/config.toml").write_text('[autosync]\nnotify = "https://ntfy.example/topic"\n')
            autosync.notify("t", "b")
            self.assertEqual(urlopen.call_args.args[0].full_url, "https://ntfy.example/topic")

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
        # The machine trusts the key its user wrote into its own allowed_signers; it has no signing key itself.
        self.signers = signers.path()
        signers.create(self.signers)
        with self.signers.open("a") as stream:
            stream.write(signers.line(" ".join((self.tmp / "good.pub").read_text().split()[:2])))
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
        self.commit_to("main", message, key)

    def commit_to(self, branch, message, key="good"):
        (self.author / "file").write_text(message)
        self.git("add", "-A")
        self.git("-c", "gpg.format=ssh", "-c", f"user.signingkey={self.tmp / key}", "commit", "-q", "-S", "-m", message)
        self.git("push", "-q", "origin", f"HEAD:{branch}")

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

    def test_a_committed_signer_list_is_ignored(self):
        pub = (self.tmp / "evil.pub").read_text().split()
        for name in (".allowed_signers", "allowed_signers"):
            (self.author / name).write_text(signers.line(f"{pub[0]} {pub[1]}"))
        self.commit("evil", "adds own key")
        self.assertEqual(self.run_sync()[0], 1)
        self.assertEqual((self.machine / "file").read_text(), "init")

    def test_no_local_signer_list_means_no_sync(self):
        self.commit("good", "second")
        self.signers.unlink()
        status, note = self.run_sync()
        self.assertEqual(status, 1)
        self.assertIn("allowed_signers", note[1])
        self.assertEqual((self.machine / "file").read_text(), "init")

    def test_a_list_without_a_valid_key_means_no_sync(self):
        self.commit("good", "second")
        self.signers.write_text(signers.HEADER)
        status, note = self.run_sync()
        self.assertEqual(status, 1)
        self.assertIn("has no valid key", note[1])
        self.assertEqual((self.machine / "file").read_text(), "init")

    def test_disabled_in_config_does_nothing(self):
        self.commit("good", "second")
        self.signers.unlink()  # A paused timer invocation should not report missing keys.
        machine.save({"profile": None, "autosync": {**machine.AUTOSYNC, "enabled": False}})
        self.assertEqual(self.run_sync(), (0, None))
        self.assertEqual((self.machine / "file").read_text(), "init")

    def test_follows_the_configured_remote_and_branch(self):
        self.git("push", "-q", "origin", "main:other")
        self.git("-C", self.author, "checkout", "-q", "-b", "other")
        self.commit_to("other", "on other")
        machine.save({"profile": None, "autosync": {**machine.AUTOSYNC, "branch": "other"}})
        status, note = self.run_sync()
        self.assertEqual(status, 1)
        self.assertIn("auto-sync follows other", note[1])
        self.git("fetch", "-q", "origin", cwd=self.machine)
        self.git("checkout", "-q", "-b", "other", "origin/main", cwd=self.machine)
        self.assertEqual(self.run_sync()[0], 0)
        self.assertEqual((self.machine / "file").read_text(), "on other")

    def test_dirty_tree_is_skipped(self):
        self.commit("good", "second")
        (self.machine / "file").write_text("local edit")
        status, note = self.run_sync()
        self.assertEqual(status, 1)
        self.assertIn("uncommitted", note[1])
        self.assertEqual((self.machine / "file").read_text(), "local edit")


class SignerListTests(unittest.TestCase):
    def test_created_once_with_only_comments(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "dotfiles/allowed_signers"
            self.assertTrue(signers.create(target))
            self.assertEqual(target.read_text(), signers.HEADER)
            self.assertTrue(all(not l.strip() or l.startswith("#") for l in target.read_text().splitlines()))
            self.assertEqual(signers.keys(target), [])
            self.assertIn("has no valid key", signers.hint(target))
            target.write_text("mine\n")
            self.assertFalse(signers.create(target))
            self.assertEqual(target.read_text(), "mine\n")
            self.assertIn("doesn't exist", signers.hint(Path(tmp) / "missing"))

    def test_only_well_formed_key_lines_count(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "allowed_signers"
            target.write_text(
                "# * namespaces=\"git\" ssh-ed25519 AAAAC3NzaC1lZDI1NTE5\n"
                "\n"
                "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5\n"                       # no principal
                "* namespaces=\"git\" ssh-ed25519 AAAA…\n"                 # placeholder, not base64
                "* namespaces=\"git\" ssh-ed25519\n"                       # no key
                "* namespaces=\"git\" ssh-ed25519 AAAAC3NzaC1lZDI1NTE5 me@laptop\n"
                "me@pi ecdsa-sha2-nistp256 AAAAE2VjZHNh\n")
            self.assertEqual(signers.keys(target), ["ssh-ed25519 AAAAC3NzaC1lZDI1NTE5", "ecdsa-sha2-nistp256 AAAAE2VjZHNh"])
            self.assertFalse(signers.trusted(Path(tmp) / "missing"))


class BranchDefaultTests(unittest.TestCase):
    def test_follows_the_checkout_upstream_else_stable(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            run = lambda *a, cwd=repo: subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True)
            run("init", "-q", "-b", "main", str(repo), cwd=tmp)
            self.assertEqual(machine.checkout_defaults(repo), {"remote": "origin", "branch": "stable"})
            run("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "x")
            run("clone", "-q", str(repo), str(Path(tmp) / "clone"), cwd=tmp)
            self.assertEqual(machine.checkout_defaults(Path(tmp) / "clone"), {"remote": "origin", "branch": "main"})
