"""Pull-based auto-sync. Every machine pulls; nothing ever pushes into one.

fetch → if behind, clean, not diverged and the new tip is signed by a key in
the checkout's own .allowed_signers → fast-forward → install.sh --sync.
Never runs sudo: anything that needs it is reported as pending instead.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request

from catalog import ROOT

SIGNERS = ".allowed_signers"
REPO = ROOT


def git(*args, check=True):
    proc = subprocess.run(["git", "-C", str(REPO), *args], capture_output=True, text=True)
    if check and proc.returncode:
        raise RuntimeError(f"git {' '.join(args)}: {proc.stderr.strip()}")
    return proc


def ntfy_url(env=None):
    """The topic URL is a secret, so it lives in a local file, never in the repo."""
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
    upstream = "@{upstream}"
    counts = git("rev-list", "--left-right", "--count", f"HEAD...{upstream}").stdout.split()
    ahead, behind = int(counts[0]), int(counts[1])
    dirty = bool(git("status", "--porcelain", "--untracked-files=no").stdout.strip())
    action, reason = decide(behind, ahead, dirty, behind and not dirty and not ahead and verify(upstream))
    if action == "idle":
        print(reason)
        return 0
    if action == "skip":
        notify("dotfiles sync skipped", reason)
        return 1
    git("merge", "--ff-only", "--quiet", upstream)
    install = [str(REPO / "install.sh")]
    applied = subprocess.run(install + ["--sync"], input="", capture_output=True, text=True)
    if applied.returncode:
        notify("dotfiles sync failed", (applied.stdout + applied.stderr).strip()[-500:])
        return 1
    check = subprocess.run(install + ["--check"], input="", capture_output=True, text=True)
    pending = [line.strip() for line in check.stdout.splitlines()
               if line.startswith(("Missing packages", "System files:", "Enable/start:", "Join groups"))
               and line.split(":", 1)[1].strip()]
    body = reason + ("; needs a manual run for: " + " | ".join(pending) if check.returncode and pending else "")
    notify("dotfiles synced", body)
    return 0


def listen():
    """Pi: wait for an ntfy poke from the push workflow, then sync. A poke carries no data."""
    url = ntfy_url()
    if not url:
        raise SystemExit("No ntfy topic in ~/.config/dotfiles/ntfy")
    while True:
        try:
            with urllib.request.urlopen(url.rstrip("/") + "/json", timeout=600) as stream:
                for line in stream:
                    if json.loads(line).get("event") == "message":
                        subprocess.run(["systemctl", "--user", "start", "dotfiles-sync.service"], check=False)
        except (OSError, ValueError) as error:
            print(f"ntfy stream: {error}", file=sys.stderr)
            # Reconnect after a short pause; systemd restarts us if we die.
            time.sleep(30)


if __name__ == "__main__":
    try:
        sys.exit(listen() if sys.argv[1:] == ["--listen"] else sync())
    except RuntimeError as error:
        notify("dotfiles sync failed", str(error))
        sys.exit(1)
