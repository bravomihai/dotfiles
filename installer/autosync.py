"""Pull-based auto-sync. Every machine pulls; nothing ever pushes into one.

fetch → if behind, clean, not diverged and the new tip is signed by a key in
the checkout's own .allowed_signers → fast-forward → install.sh --sync.
Never runs sudo: anything that needs it is reported as pending instead.
"""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import urllib.request

sys.path.insert(0, str(Path(__file__).resolve().parent))
from catalog import ROOT

SIGNERS = ".allowed_signers"
REPO = ROOT


def git(*args, check=True):
    proc = subprocess.run(["git", "-C", str(REPO), *args], capture_output=True, text=True)
    if check and proc.returncode:
        raise RuntimeError(f"git {' '.join(args)}: {proc.stderr.strip()}")
    return proc


def ntfy_url(env=None):
    """Optional phone notifications: an ntfy topic URL in a local file (a secret, never in the repo)."""
    env = os.environ if env is None else env
    config = Path(env.get("XDG_CONFIG_HOME") or Path(env.get("HOME", "~")).expanduser() / ".config")
    path = config / "dotfiles/ntfy"
    return path.read_text().strip() if path.is_file() else None


def notify(title, body):
    print(f"{title}: {body}")
    if shutil.which("notify-send") and (os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY")):
        subprocess.run(["notify-send", "--app-name=dotfiles", title, body], check=False)
    url = ntfy_url()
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
    # The signer list comes from the commit we already trust (HEAD), not from what we fetched.
    trusted = git("show", f"HEAD:{SIGNERS}", check=False)
    if trusted.returncode:
        return False
    with tempfile.NamedTemporaryFile("w", prefix="dotfiles-signers-") as f:
        f.write(trusted.stdout)
        f.flush()
        proc = git("-c", "gpg.format=ssh", "-c", f"gpg.ssh.allowedSignersFile={f.name}",
                   "verify-commit", rev, check=False)
    return proc.returncode == 0


def sync():
    git("fetch", "--quiet")
    upstream = git("rev-parse", "@{upstream}").stdout.strip()
    marker = REPO / git("rev-parse", "--git-path", "dotfiles-sync-pending").stdout.strip()
    counts = git("rev-list", "--left-right", "--count", f"HEAD...{upstream}").stdout.split()
    ahead, behind = map(int, counts)
    dirty = bool(git("status", "--porcelain").stdout.strip())
    retry = marker.is_file() and marker.read_text().strip() == git("rev-parse", "HEAD").stdout.strip()
    if retry and not behind:
        if dirty or ahead:
            notify("dotfiles sync skipped", "pending retry requires a clean checkout at the upstream tip")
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
        # Record the verified commit before moving HEAD. Only retry that exact revision.
        marker.write_text(upstream + "\n")
        git("merge", "--ff-only", "--quiet", upstream)
    install = [str(REPO / "install.sh")]
    applied = subprocess.run(install + ["--sync"], input="", capture_output=True, text=True,
                             env={**os.environ, "DOTFILES_AUTO_SYNC": "1"})
    if applied.returncode:
        notify("dotfiles sync failed", (applied.stdout + applied.stderr).strip()[-500:])
        return 1
    check = subprocess.run(install + ["--check"], input="", capture_output=True, text=True,
                           env={**os.environ, "DOTFILES_NO_SUDO": "1"})
    if check.returncode not in (0, 1) or (check.returncode and check.stderr.strip()):
        notify("dotfiles check failed", (check.stdout + check.stderr).strip()[-500:])
        return 1
    pending = [line.strip() for line in check.stdout.splitlines()
               if line.startswith(("Missing packages", "Missing AUR:", "System files:", "System services:",
                                   "User services:", "Groups:", "User setting:", "  create ", "  backup + replace "))
               and (":" not in line or line.split(":", 1)[1].strip())]
    if check.returncode and not pending:
        pending.append("run ./install.sh --check for details")
    marker.unlink()
    body = reason + ("; needs a manual run for: " + " | ".join(pending) if check.returncode and pending else "")
    notify("dotfiles synced", body)
    return 0



if __name__ == "__main__":
    try:
        sys.exit(sync())
    except (RuntimeError, OSError) as error:
        notify("dotfiles sync failed", str(error))
        sys.exit(1)
