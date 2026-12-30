"""Plan changes, back up individual files and apply Stow packages."""
import fcntl
import grp
import hashlib
import json
import os
import pwd
import re
import shutil
import subprocess
import tempfile
import time
from datetime import datetime
from pathlib import Path

import progress
import openrgb


def run(*args, parse=None, **kwargs):
    """Run a command; during an apply its output goes to the log and parse() feeds the progress line."""
    progress.current.run(args, parse, **kwargs)


def output(*args):
    return subprocess.check_output(args, text=True).splitlines()


def link_matches(dest, src):
    return dest.is_symlink() and (dest.parent / os.readlink(dest)).resolve() == src.resolve()


def guard_parents(home, rel):
    for parent in rel.parents:
        directory = home / parent
        if directory.is_symlink() or (directory.exists() and not directory.is_dir()):
            raise ValueError(f"Refusing indirect destination: {directory}")


def guard(home, rel):
    guard_parents(home, rel)
    target = home / rel
    if not target.is_symlink() and target.exists() and not target.is_file():
        raise ValueError(f"Not a regular file: {target}")
    return target


def changes(plan, home):
    todo = []
    for rel, (src, _) in plan.links.items():
        if not link_matches(guard(home, rel), src):
            todo.append(rel)
    for rel, value in plan.generated.items():
        dest = guard(home, rel)
        if dest.is_symlink() or not dest.exists() or dest.read_bytes() != value.encode():
            todo.append(rel)
    return todo


def present(path):
    return path.exists() or path.is_symlink()


def state_dir(home, env=None):
    """$XDG_STATE_HOME/dotfiles, default ~/.local/state/dotfiles. Never inside the repo."""
    env = os.environ if env is None else env
    xdg = env.get("XDG_STATE_HOME", "")
    base = (Path(xdg) if os.path.isabs(xdg) else home / ".local/state") / "dotfiles"
    if base.is_relative_to(home):
        guard(home, base.relative_to(home) / "placeholder")
    return base


def lock(home):
    """Only one run at a time may change things: a second one would work from an outdated plan.

    Held until the returned file is closed, at the latest when the process ends."""
    path = state_dir(home) / "lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    stream = path.open("a")
    try:
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        stream.close()
        raise ValueError("Another run is changing this machine. Try again when it is done.") from None
    return stream


def digest(data):
    return hashlib.sha256(data).hexdigest()


def backup_dir(home):
    """One directory per run, named so that sorting by name sorts by time."""
    base = state_dir(home) / "backups"
    base.mkdir(mode=0o700, parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%dT%H%M%S%f")
    path = Path(tempfile.mkdtemp(dir=base, prefix=f"install-{stamp}-"))
    progress.current.say(f"Backup: {path}")
    return path


def same(dest, copy):
    """Is the file at dest still what was copied for the backup?"""
    if dest.is_symlink() or copy.is_symlink():
        return dest.is_symlink() and copy.is_symlink() and os.path.abspath(dest.parent / os.readlink(dest)) == os.readlink(copy)
    return dest.is_file() and dest.read_bytes() == copy.read_bytes()


def write_manifest(backup, plan, todo, saved):
    """What a run created and what it replaced: everything --restore needs to undo it."""
    created = {}
    for rel in todo:
        if rel in plan.links:
            created[str(rel)] = {"link": str(plan.links[rel][0])}
        else:
            created[str(rel)] = {"sha256": digest(plan.generated[rel].encode())}
    data = {"version": 1, "time": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "created": created,
            "replaced": {str(rel): str(copy.relative_to(backup)) for rel, copy in saved.items()}}
    save_manifest(backup, data)


def save_manifest(backup, data):
    """Replace the manifest in one step, so an interruption never leaves half of one."""
    tmp = backup / "manifest.tmp"
    with tmp.open("w") as stream:
        json.dump(data, stream, indent=2)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(tmp, backup / "manifest.json")


def deploy_home(plan, home):
    todo = changes(plan, home)
    if not todo:
        return
    if plan.links and not shutil.which("stow"):
        raise ValueError("Install GNU Stow before using --configs-only")
    backup = backup_dir(home)
    saved = {}
    pending = []
    # Copies and manifest come first: from here on --restore can undo a run that dies halfway.
    try:
        for rel in todo:
            dest = guard(home, rel)
            if present(dest):
                copy = backup / "files" / rel
                copy.parent.mkdir(parents=True, exist_ok=True)
                if dest.is_symlink():
                    # Preserve the original target even when the link was relative.
                    copy.symlink_to(os.path.abspath(dest.parent / os.readlink(dest)))
                else:
                    shutil.copy2(dest, copy)
                saved[rel] = copy
        write_manifest(backup, plan, todo, saved)
    except BaseException:
        shutil.rmtree(backup)  # Only copies: nothing in home has changed yet.
        raise
    try:
        for rel in todo:
            pending.append(rel)
            if rel in saved:
                dest = guard(home, rel)
                if not same(dest, saved[rel]):
                    raise ValueError(f"{dest} changed while it was being replaced. Nothing was done, try again.")
                dest.unlink()
        for rel in todo:
            if rel in plan.generated:
                dest = guard(home, rel)
                dest.parent.mkdir(parents=True, exist_ok=True)
                with dest.open("x") as stream:
                    stream.write(plan.generated[rel])
        folders = sorted({plan.links[r][1] for r in todo if r in plan.links})
        for folder in folders:
            # A file a "merge" setting turned into a generated copy is written above, never linked.
            skip = [f"--ignore=^{re.escape(str(path.relative_to(folder / 'home')))}$"
                    for path in sorted((folder / "home").rglob("*"))
                    if path.is_file() and plan.links.get(path.relative_to(folder / "home"), (None,))[0] != path]
            run("stow", "--no-folding", "--dir", folder, "--target", home, *skip, "home", cwd=folder)
        if changes(plan, home):
            raise ValueError("Stow left unresolved targets")
    except BaseException:
        for rel in reversed(pending):
            dest = home / rel
            if rel in plan.links and link_matches(dest, plan.links[rel][0]):
                dest.unlink()
            if rel in plan.generated and dest.is_file() and not dest.is_symlink() and dest.read_bytes() == plan.generated[rel].encode():
                dest.unlink()
            if rel in saved and not present(dest):
                shutil.copy2(saved[rel], dest, follow_symlinks=False)
        save_manifest(backup, {**json.loads((backup / "manifest.json").read_text()), "restored": True})
        raise


def detach(plan, home):
    # Only remove exact links into this checkout, never regular files or packages.
    for rel, (src, _) in plan.links.items():
        dest = guard(home, rel)
        if link_matches(dest, src):
            dest.unlink()


def system_mode(src):
    """Executable in the repo (e.g. initramfs-tools hooks) stays executable in /etc."""
    return 0o755 if os.access(src, os.X_OK) else 0o644


def system_changes(plan):
    result = {}
    for rel, src in plan.system.items():
        dest = guard(Path("/"), rel)
        if dest.is_symlink():
            raise ValueError(f"Refusing system symlink: {dest}")
        if not dest.exists() or dest.read_bytes() != src.read_bytes() or dest.stat().st_mode & 0o777 != system_mode(src):
            result[dest] = src
    return result


def root_exists(dest, *, allow_sudo=True):
    """Whether a path exists, asking sudo when its folder is root-only. A failed probe counts as present."""
    try:
        os.lstat(dest)
        return True
    except FileNotFoundError:
        return False
    except PermissionError:
        if not allow_sudo or os.environ.get("DOTFILES_NO_SUDO") == "1":
            return True
    probe = subprocess.run(["sudo", "-n", "sh", "-c", 'if [ -e "$1" ] || [ -L "$1" ]; then echo yes; else echo no; fi', "sh", str(dest)],
                           capture_output=True, text=True)
    return probe.stdout.strip() != "no"


def missing_seeds(plan, *, allow_sudo=True):
    """Seed files not on this machine yet. Their folder may be root-only (/etc/openrgb/profiles),
    so ask sudo when we can't look ourselves; without a cached sudo, assume they exist."""
    result = {}
    for rel, src in plan.seed.items():
        # On Python 3.13 and earlier even Path.is_symlink() can raise inside a
        # root-only directory. Only root_exists may probe the private leaf.
        guard_parents(Path("/"), rel)
        dest = Path("/") / rel
        if not root_exists(dest, allow_sudo=allow_sudo):
            result[dest] = src
    return result


def deploy_system(files):
    if openrgb.UNIT in files and openrgb.legacy_profile():
        # Read private data only as root, before replacing the service or its hooks.
        run("sudo", "/usr/bin/python3", "-IB", Path(openrgb.__file__).resolve())
    old = None
    for dest, src in files.items():
        if root_exists(dest):
            if old is None:
                old = Path(output("sudo", "mktemp", "-d", "/var/backups-dotfiles.XXXXXXXX")[0])
                progress.current.say(f"System backup: {old}")
            run("sudo", "install", "-D", "-m", "600", dest, old / dest.relative_to("/"))
        run("sudo", "install", "-D", "-m", f"{system_mode(src):o}", src, dest)
    if files:
        run("sudo", "systemctl", "daemon-reload")


def start_services(services):
    if services and kernel_replaced():
        # Starting now would fail on missing modules (nf_tables, overlay); they start on the next boot.
        run("sudo", "systemctl", "enable", *sorted(services))
    elif services:
        run("sudo", "systemctl", "enable", "--now", *sorted(services))


def kernel_replaced():
    """A package upgrade removed the running kernel's modules, so new kernel features need a reboot."""
    release = os.uname().release
    return not any(Path(base, release).is_dir() for base in ("/usr/lib/modules", "/lib/modules"))


def inactive(services, user=False):
    """Units not yet enabled and running. Without systemd (containers) everything counts."""
    if not shutil.which("systemctl"):
        return set(services)
    scope = ["--user"] if user else []
    def ok(action, name):
        return subprocess.run(["systemctl", *scope, action, "--quiet", name],
                              stderr=subprocess.DEVNULL).returncode == 0
    return {s for s in services if not ok("is-enabled", s) or not ok("is-active", s)}


def enable_user(units):
    """User units run as you, so no sudo."""
    if units:
        run("systemctl", "--user", "daemon-reload")
        run("systemctl", "--user", "enable", "--now", *sorted(units))


def reload_user_units(plan, home):
    """Let systemd read changed user units, even when nothing else had to be done.

    Their links stay the same when only the content changes, so systemd is the one that knows."""
    # The user manager reads units from the login home only.
    if home != Path(pwd.getpwuid(os.getuid()).pw_dir).resolve() or not shutil.which("systemctl"):
        return
    units = sorted(rel.name for rel in (*plan.links, *plan.generated) if rel.parent == Path(".config/systemd/user"))
    if not units:
        return
    state = subprocess.run(["systemctl", "--user", "show", "--property=NeedDaemonReload", *units],
                           capture_output=True, text=True).stdout
    if "NeedDaemonReload=yes" in state:
        subprocess.run(["systemctl", "--user", "daemon-reload"], check=True)


def missing_groups(groups, user=None):
    """Groups the user isn't in yet. A group that doesn't exist yet counts as missing."""
    user = user or pwd.getpwuid(os.getuid()).pw_name
    primary = pwd.getpwnam(user).pw_gid
    result = set()
    for name in groups:
        try:
            entry = grp.getgrnam(name)
        except KeyError:
            result.add(name)
            continue
        if user not in entry.gr_mem and entry.gr_gid != primary:
            result.add(name)
    return result


def join_groups(groups, user=None):
    user = user or pwd.getpwuid(os.getuid()).pw_name
    for name in sorted(groups):
        run("sudo", "usermod", "-aG", name, user)


def reload_running(units):
    """Apply new /etc config to units that are already running; leave stopped ones alone."""
    for unit in sorted(units):
        if subprocess.run(["systemctl", "is-active", "--quiet", unit]).returncode == 0:
            run("sudo", "systemctl", "reload-or-restart", unit)
