"""Pull-based auto-sync. Every machine pulls; nothing ever pushes into one.

Settings come from ~/.config/dotfiles/config.toml ([autosync] enabled, remote, branch, notify).
fetch → if behind, clean, not diverged and the new tip is signed by a key in
this machine's ~/.config/dotfiles/allowed_signers (never the repository's) →
fast-forward → install.sh --sync.
Never runs sudo: anything that needs it is reported as pending instead.
"""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import urllib.request

sys.path.insert(0, str(Path(__file__).resolve().parent))
from catalog import ROOT
import machine
from apply import lock
import signers
import sync_report

REPO = ROOT
# Git picks the verifier from the signature, not from gpg.format. Without this, any key in the user's GnuPG
# keyring could sign an update, and a stranger's certificate could ask to be trusted on the desktop.
SSH_ONLY = ("-c", "gpg.format=ssh", "-c", "gpg.program=false", "-c", "gpg.openpgp.program=false",
            "-c", "gpg.x509.program=false")


def git(*args, check=True):
    proc = subprocess.run(["git", "-C", str(REPO), *args], capture_output=True, text=True)
    if check and proc.returncode:
        raise RuntimeError(f"git {' '.join(args)}: {proc.stderr.strip()}")
    return proc


def settings():
    return machine.load(repo=REPO)["autosync"]


def notify(title, body):
    print(f"{title}: {body}")
    if shutil.which("notify-send") and (os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY")):
        subprocess.run(["notify-send", "--app-name=dotfiles", title, body], check=False)
    try:
        url = settings()["notify"]
    except (OSError, ValueError):
        url = ""
    if url:
        request = urllib.request.Request(url, data=body.encode(), headers={"Title": title})
        try:
            urllib.request.urlopen(request, timeout=10).close()
        except OSError as error:
            print(f"ntfy failed: {error}", file=sys.stderr)


def decide(behind, ahead, dirty, signed):
    """Return (action, reason). action is "pull", "skip" or "idle"."""
    if not behind:
        return "idle", "up to date"
    if dirty:
        return "skip", "uncommitted changes in the checkout"
    if ahead:
        return "skip", f"local branch has {ahead} unpushed commit(s); fast-forward impossible"
    if not signed:
        return "skip", "new tip is not signed by an allowed key"
    return "pull", f"{behind} new commit(s)"


def verify(rev):
    # Only this machine's own list: nothing fetched can add a signer.
    trusted = signers.path()
    if not signers.trusted(trusted):
        return False
    proc = git(*SSH_ONLY, "-c", f"gpg.ssh.allowedSignersFile={trusted}",
               "verify-commit", rev, check=False)
    return proc.returncode == 0


def seen(config):
    """Where this machine remembers the newest remote commit it had, for rewritten()."""
    return f"refs/dotfiles-sync/{config['remote']}/{config['branch']}"


def contains(rev, older):
    return git("merge-base", "--is-ancestor", older, rev, check=False).returncode == 0


def rewritten(config, upstream):
    """The commit this machine got from the remote branch that is no longer part of it, or None.

    A branch only ever grows. When it lost a commit, someone rewrote it, and "not behind" doesn't mean up to
    date. Once this checkout has been moved off the lost commit by hand, there is nothing left to report."""
    last = git("rev-parse", "--verify", "--quiet", seen(config) + "^{commit}", check=False).stdout.strip()
    if not last or contains(upstream, last) or not contains("HEAD", last):
        return None
    return last


def remember(config, rev):
    git("update-ref", seen(config), rev)


def sync():
    config = settings()
    if not config["enabled"]:
        print(f"auto-sync is off in {machine.path()}")
        return 0
    if not signers.trusted():
        notify("dotfiles sync skipped", f"{signers.problem()}. Run ./install.sh --health autosync for details.")
        return 1
    branch = git("branch", "--show-current").stdout.strip()
    if branch != config["branch"]:
        notify("dotfiles sync skipped", f"checkout is on {branch or 'a detached HEAD'}, auto-sync follows {config['branch']}")
        return 1
    # First run with this check: start from what the last fetch saw, if this machine has it.
    if git("rev-parse", "--verify", "--quiet", seen(config), check=False).returncode:
        tracking = f"refs/remotes/{config['remote']}/{config['branch']}"
        if git("rev-parse", "--verify", "--quiet", tracking, check=False).returncode == 0 and contains("HEAD", tracking):
            remember(config, tracking)
    # The full name: a plain "main" would also match a tag called main, and Git prefers the tag.
    git("fetch", "--quiet", "--no-tags", config["remote"], f"refs/heads/{config['branch']}")
    upstream = git("rev-parse", "FETCH_HEAD").stdout.strip()
    if lost := rewritten(config, upstream):
        notify("dotfiles sync stopped", f"{config['remote']}/{config['branch']} was rewritten: it no longer contains "
               f"{lost[:12]}, which this machine got from it. Nothing was changed. If that wasn't you, someone else can "
               f"push to it. If it was, check the new history, then move this checkout to it by hand.")
        return 1
    marker = REPO / git("rev-parse", "--git-path", "dotfiles-sync-pending").stdout.strip()
    counts = git("rev-list", "--left-right", "--count", f"HEAD...{upstream}").stdout.split()
    ahead, behind = map(int, counts)
    if not behind:
        remember(config, upstream)
    dirty = bool(git("status", "--porcelain").stdout.strip())
    retry = marker.is_file() and marker.read_text().strip() == git("rev-parse", "HEAD").stdout.strip()
    if retry and not behind:
        if dirty or ahead:
            notify("dotfiles sync skipped", "pending retry requires a clean checkout at the upstream tip")
            return 1
        # The marker only says where the last run stopped. The key may have been removed since.
        if not verify("HEAD"):
            notify("dotfiles sync skipped", "the update to retry is not signed by an allowed key")
            return 1
        reason = "retry after interrupted sync"
    else:
        action, reason = decide(behind, ahead, dirty, behind and not dirty and not ahead and verify(upstream))
        if action == "idle":
            print(reason)
            return 0
        if action == "skip":
            notify("dotfiles sync skipped", reason)
            return 1
        try:
            held = lock(Path.home().resolve())
        except ValueError as error:
            print(error)
            return 0  # Someone is at the machine. The next run picks the update up.
        with held:
            # Record the verified commit before moving HEAD. Only retry that exact revision.
            marker.write_text(upstream + "\n")
            git("merge", "--ff-only", "--quiet", upstream)
            remember(config, upstream)
    applied = subprocess.run([str(REPO / "install.sh"), "--sync", "--json"], input="",
                             capture_output=True, text=True, env={**os.environ, "DOTFILES_AUTO_SYNC": "1"})
    if applied.returncode:
        notify("dotfiles sync failed", applied.stderr.strip()[-500:] or "Installer failed")
        return 1
    try:
        pending = sync_report.read_pending(applied.stdout)
    except ValueError:
        notify("dotfiles sync failed", "Invalid or incomplete sync report. Will retry.")
        return 1
    marker.unlink()
    body = reason
    if pending:
        body += ". Manual installation needed for " + " | ".join(sync_report.describe(pending))
    notify("dotfiles synced", body)
    return 0



if __name__ == "__main__":
    try:
        sys.exit(sync())
    except (RuntimeError, OSError) as error:
        notify("dotfiles sync failed", str(error))
        sys.exit(1)
