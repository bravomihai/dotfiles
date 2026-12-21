"""Exercise the real installer in line mode. Only answer recognized prompts."""
import json
import os
from pathlib import Path
import platform
import shlex
import subprocess
import sys
import tempfile

HOME = Path.home()
REPO = Path.cwd()
STATE = Path(".local/state/dotfiles/selection.json")
DISTRO = platform.freedesktop_os_release()["ID"]
# Set by the host: how much slower this guest runs (an emulated CPU). Timeouts stretch, checks don't change.
SLOWDOWN = int(os.environ.get("LAB_SLOWDOWN", "1"))
EMULATED = SLOWDOWN > 1


def note(text):
    print("LAB: " + text, flush=True)


def skip(reason):
    note(reason)
    sys.exit(77)


def cmd(*args, expected=(0,), env=None, data="", timeout=180, echo=True, cwd=None):
    print("+", shlex.join(map(str, args)), flush=True)
    p = subprocess.run(args, cwd=cwd, input=data, text=True, capture_output=True, timeout=timeout * SLOWDOWN,
                       env={**os.environ, **(env or {})})
    if echo or p.returncode not in expected:
        print(p.stdout[-3000:], p.stderr[-1500:], flush=True)
    if p.returncode not in expected:
        raise RuntimeError(f"{args[0]} returned {p.returncode}")
    return p.stdout.strip()


def isolated(home):
    return {"HOME": str(home), "XDG_STATE_HOME": str(home / ".local/state"),
            "XDG_CONFIG_HOME": str(home / ".config"), "GSETTINGS_BACKEND": "keyfile"}


def install(*args, env=None):
    """Match prompts, so adding a new optional feature cannot shift the final confirmation."""
    print("+ ./install.sh", *args, flush=True)
    with subprocess.Popen(["./install.sh", *args], env={**os.environ, **(env or {})},
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as p:
        output = bytearray()
        try:
            while chunk := p.stdout.read1(8192):
                output.extend(chunk)
                sys.stdout.buffer.write(chunk)
                sys.stdout.flush()
                if output.endswith(b"Enter = accept, q = cancel > "):
                    p.stdin.write(b"\n")
                elif output.endswith(b"Go ahead? [y/N] "):
                    p.stdin.write(b"y\n")
                elif output.endswith((b"[y/N] ", b"> ")):
                    raise RuntimeError("Unexpected installer question")
                p.stdin.flush()
        finally:
            if p.poll() is None and sys.exc_info()[0]:
                p.kill()
        if p.wait():
            raise RuntimeError("Installer failed")
    return output.decode(errors="replace")


def sync(*args, env=None):
    data = json.loads(cmd("./install.sh", "--sync", "--json", *args, env=env))
    assert data["schema_version"] == 1
    return data


def repair(home, env=None, *, clean=False):
    state = home / STATE
    saved = state.read_bytes()
    preview = sync("--dry-run", env=env)
    assert preview["status"] == "preview" and not preview["files"] and not preview["settings"], preview
    if clean:
        assert not preview["pending"], preview
    link = home / ".bashrc"
    assert link.is_symlink()
    link.unlink()
    assert sync("--dry-run", env=env)["files"] == [".bashrc"] and not link.exists()
    result = sync(env=env)
    assert result["files"] == [".bashrc"] and link.is_symlink() and link.is_file()
    again = sync(env=env)
    assert not again["files"] and not again["settings"] and result["pending"] == again["pending"]
    if clean:
        assert result["status"] == again["status"] == "ok"
    assert state.read_bytes() == saved


def profile_home(profile, action):
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp)
        env = isolated(home)
        install("--profile", profile, "--configs-only", env=env)
        assert json.loads((home / STATE).read_text())["profile"] == profile
        action(home, env)
