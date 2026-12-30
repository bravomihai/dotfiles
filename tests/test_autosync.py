"""Auto-sync decisions and signature checks, against throwaway git repos and keys."""
import base64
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
from git_fixture import isolated_git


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
        self.enterContext(isolated_git(self.tmp))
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
        return subprocess.run(["git", *map(str, args)],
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
                              capture_output=True, text=True)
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

    def test_retry_checks_the_signature_again(self):
        """Pulled while its key was trusted, failed to apply, and then the key was removed."""
        script = (self.author / "install.sh").read_text()
        (self.author / "install.sh").write_text(script.replace("#!/bin/sh\n", "#!/bin/sh\n[ -e \"$HOME/fail\" ] && exit 1\n"))
        (self.tmp / "fail").touch()
        self.commit("good", "retry")
        self.assertEqual(self.run_sync()[0], 1)
        marker = self.machine / ".git/dotfiles-sync-pending"
        self.assertTrue(marker.is_file())
        (self.tmp / "fail").unlink()
        trusted = self.signers.read_text()
        other = " ".join((self.tmp / "evil.pub").read_text().split()[:2])
        self.signers.write_text(signers.HEADER + signers.line(other))
        status, note = self.run_sync()
        self.assertEqual(status, 1)
        self.assertIn("not signed", note[1])
        self.assertFalse((self.machine / ".runs").exists())
        # With the key back, the same retry goes through.
        self.signers.write_text(trusted)
        self.assertEqual(self.run_sync()[0], 0)
        self.assertEqual((self.machine / ".runs").read_text().split(), ["--sync", "--json"])
        self.assertFalse(marker.exists())

    def test_retry_ignores_a_marker_for_an_unsigned_commit(self):
        self.git("commit", "-q", "--allow-empty", "-m", "unsigned", cwd=self.machine)
        self.git("push", "-q", "origin", "HEAD:main", cwd=self.machine)
        head = self.git("rev-parse", "HEAD", cwd=self.machine).stdout
        (self.machine / ".git/dotfiles-sync-pending").write_text(head)
        self.assertEqual(self.run_sync()[0], 1)
        self.assertFalse((self.machine / ".runs").exists())

    def keyring(self, *tools):
        """A GnuPG home of its own that can never open a dialog on the desktop."""
        if missing := [tool for tool in ("gpgconf", *tools) if not shutil.which(tool)]:
            self.skipTest(f"{', '.join(missing)} needed")
        folder = tempfile.TemporaryDirectory(prefix="gpg-")
        self.addCleanup(folder.cleanup)
        env = {k: v for k, v in os.environ.items() if k not in ("DISPLAY", "WAYLAND_DISPLAY", "DBUS_SESSION_BUS_ADDRESS")}
        self.enterContext(patch.dict(os.environ, {**env, "GNUPGHOME": folder.name}, clear=True))
        self.addCleanup(subprocess.run, ["gpgconf", "--homedir", folder.name, "--kill", "all"])
        (Path(folder.name) / "gpg-agent.conf").write_text("pinentry-program /bin/false\nno-allow-mark-trusted\n")
        return Path(folder.name)

    def refused(self):
        # Plain Git accepts the commit, so only our own check can turn it down.
        self.git("verify-commit", "HEAD")
        self.git("push", "-q", "origin", "HEAD:main")
        status, note = self.run_sync()
        self.assertEqual(status, 1)
        self.assertIn("not signed", note[1])
        self.assertEqual((self.machine / "file").read_text(), "init")
        self.assertFalse((self.machine / ".runs").exists())

    def test_a_gpg_key_in_the_keyring_is_not_a_trusted_signer(self):
        self.keyring("gpg")
        subprocess.run(["gpg", "--batch", "--pinentry-mode", "loopback", "--passphrase", "", "--quick-gen-key",
                        "lab@example.invalid", "ed25519", "sign", "never"], check=True, capture_output=True)
        (self.author / "file").write_text("gpg")
        self.git("-c", "user.signingkey=lab@example.invalid", "commit", "-qa", "-S", "-m", "gpg")
        self.refused()

    def test_a_trusted_certificate_is_not_a_trusted_signer(self):
        keyring = self.keyring("gpgsm", "openssl")
        cert, key = self.tmp / "cert.pem", self.tmp / "cert.key"
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", key, "-out", cert, "-days", "2",
                        "-subj", "/CN=Lab"], check=True, capture_output=True)
        fingerprint = subprocess.run(["openssl", "x509", "-in", cert, "-noout", "-fingerprint", "-sha1"], check=True,
                                capture_output=True, text=True).stdout
        # What answering yes to the trust dialog would have written.
        (keyring / "trustlist.txt").write_text(fingerprint.strip().split("=")[1].replace(":", "") + " S relax\n")
        (self.author / "file").write_text("x509")
        self.git("commit", "-qam", "x509")
        commit = subprocess.run(["git", "cat-file", "commit", "HEAD"], cwd=self.author, check=True, capture_output=True).stdout
        signature = subprocess.run(["openssl", "cms", "-sign", "-binary", "-md", "sha256", "-signer", cert, "-inkey", key,
                                    "-outform", "DER"], input=commit, check=True, capture_output=True).stdout
        body = base64.encodebytes(signature).decode().replace("\n", "\n ")
        head, message = commit.split(b"\n\n", 1)
        signed = head + f"\ngpgsig -----BEGIN SIGNED MESSAGE-----\n {body}-----END SIGNED MESSAGE-----\n\n".encode() + message
        rev = subprocess.run(["git", "hash-object", "-t", "commit", "-w", "--stdin"], input=signed, cwd=self.author,
                             check=True, capture_output=True).stdout.decode().strip()
        self.git("reset", "-q", "--soft", rev)
        self.refused()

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

    def test_a_tag_named_like_the_branch_hides_nothing(self):
        self.git("tag", "main")
        self.git("push", "-q", "origin", "refs/tags/main")
        self.commit_to("refs/heads/main", "second")
        status, note = self.run_sync()
        self.assertEqual(status, 0, note)
        self.assertEqual((self.machine / "file").read_text(), "second")
        self.assertEqual(self.git("tag", cwd=self.machine).stdout, "")

    def force_push(self, rev):
        self.git("push", "-qf", "origin", f"{rev}:refs/heads/main")

    def test_a_rewound_branch_is_reported_until_it_is_whole_again(self):
        self.commit("good", "second")
        self.assertEqual(self.run_sync()[0], 0)
        tip = self.git("rev-parse", "HEAD").stdout.strip()
        self.force_push("HEAD~1")
        for _ in range(2):
            status, note = self.run_sync()
            self.assertEqual(status, 1)
            self.assertIn("rewritten", note[1])
            self.assertIn(tip[:12], note[1])
        self.assertEqual((self.machine / "file").read_text(), "second")
        self.force_push(tip)
        self.assertEqual(self.run_sync(), (0, None))

    def test_the_first_run_already_notices_a_rewind(self):
        self.commit("good", "second")
        self.git("pull", "-q", cwd=self.machine)
        self.force_push("HEAD~1")
        self.assertIn("rewritten", self.run_sync()[1][1])

    def test_a_replaced_history_is_reported_until_accepted_by_hand(self):
        self.commit("good", "second")
        self.assertEqual(self.run_sync()[0], 0)
        self.git("reset", "-q", "--hard", "HEAD~1")
        self.commit_to("side", "other")
        self.force_push("HEAD")
        self.assertIn("rewritten", self.run_sync()[1][1])
        self.assertEqual((self.machine / "file").read_text(), "second")
        self.git("reset", "-q", "--hard", "origin/main", cwd=self.machine)
        self.git("commit", "-q", "--allow-empty", "-m", "own work on the new history", cwd=self.machine)
        self.assertEqual(self.run_sync(), (0, None))
        self.git("reset", "-q", "--hard", "HEAD~1", cwd=self.machine)
        self.commit("good", "third")
        self.assertEqual(self.run_sync()[0], 0)
        self.assertEqual((self.machine / "file").read_text(), "third")

    def test_taking_back_a_refused_update_is_no_rewrite(self):
        self.commit("evil", "sneaky")
        self.assertIn("not signed", self.run_sync()[1][1])
        self.git("reset", "-q", "--hard", "HEAD~1")
        self.commit_to("side", "real")
        self.force_push("HEAD")
        self.assertEqual(self.run_sync()[0], 0)
        self.assertEqual((self.machine / "file").read_text(), "real")

    def test_unpushed_work_is_not_a_rewrite(self):
        self.assertEqual(self.run_sync(), (0, None))
        self.git("commit", "-q", "--allow-empty", "-m", "local", cwd=self.machine)
        self.assertEqual(self.run_sync(), (0, None))
        self.commit("good", "second")
        self.assertIn("unpushed", self.run_sync()[1][1])

    def test_waits_while_another_run_changes_the_machine(self):
        self.commit("good", "update")
        head = self.git("rev-parse", "HEAD", cwd=self.machine).stdout
        with autosync.lock(self.tmp.resolve()):
            self.assertEqual(self.run_sync(), (0, None))
        self.assertEqual(self.git("rev-parse", "HEAD", cwd=self.machine).stdout, head)
        status, message = self.run_sync()
        self.assertEqual((status, message[0]), (0, "dotfiles synced"))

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

    @unittest.skipUnless(shutil.which("ssh-keygen"), "ssh-keygen needed")
    def test_openssh_validates_each_public_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "allowed_signers"
            valid = []
            for kind in ("ed25519", "rsa", "ecdsa"):
                path = Path(tmp) / kind
                subprocess.run(["ssh-keygen", "-q", "-t", kind, "-N", "", "-f", path], check=True)
                valid.append(" ".join(path.with_suffix(".pub").read_text().split()[:2]))
            malformed = ("# " + signers.line(valid[0]), valid[0], "* ssh-ed25519",
                         "* ssh-ed25519 !!!", "* ssh-ed25519 AAAA",
                         signers.line(valid[0].replace("ssh-ed25519", "ssh-rsa")))
            for entry in malformed:
                with self.subTest(entry=entry):
                    target.write_text(entry + "\n")
                    self.assertFalse(signers.trusted(target))
            target.write_text(signers.line(valid[0]) + "* ssh-ed25519 AAAA\n"
                              + f"server {valid[1]} comment\n" + signers.line(valid[2]))
            self.assertEqual(signers.keys(target), valid)
            with patch.dict(os.environ, {"PATH": ""}):
                self.assertFalse(signers.trusted(target))
                self.assertIn("ssh-keygen", signers.hint(target))


class BranchDefaultTests(unittest.TestCase):
    def test_follows_the_checkout_upstream_else_stable(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.enterContext(isolated_git(Path(tmp)))
            repo = Path(tmp) / "repo"
            run = lambda *a, cwd=repo: subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True)
            run("init", "-q", "-b", "main", str(repo), cwd=tmp)
            self.assertEqual(machine.checkout_defaults(repo), {"remote": "origin", "branch": "stable"})
            run("commit", "-q", "--allow-empty", "-m", "x")
            run("clone", "-q", str(repo), str(Path(tmp) / "clone"), cwd=tmp)
            self.assertEqual(machine.checkout_defaults(Path(tmp) / "clone"), {"remote": "origin", "branch": "main"})
