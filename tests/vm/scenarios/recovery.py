import json

from common import cmd, note, profile_home, STATE


def exercise(home, env):
    def cli(*args, **kw):
        return cmd("./install.sh", *args, env=env, **kw)

    link = home / ".bashrc"
    state = home / STATE
    before = state.read_bytes()
    link.unlink()
    link.write_text("personal edit\n")
    diff = cli("--diff", "--dry-run", "--configs-only", expected=(1,))
    assert "personal edit" in diff and link.read_text() == "personal edit\n"
    cli("--sync", "--json", expected=(1,))
    assert not link.is_symlink() and state.read_bytes() == before
    # Exercise the real interactive diff branch through a pseudo-terminal.
    cmd("script", "-qec", "./install.sh --diff --configs-only", "/dev/null", data="r\n", env=env)
    assert link.is_symlink()
    assert "put back" in cli("--restore", "--dry-run")
    cli("--restore", data="y\n")
    assert not link.is_symlink() and link.read_text() == "personal edit\n"
    assert state.read_bytes() == before
    cli("--sync", data="y\n")
    link.unlink()
    link.write_text("newer edit")
    cli("--restore", data="y\n", expected=(1,))
    assert link.read_text() == "newer edit"
    cli("--sync", data="y\n")
    cli("--remove", "bash", data="y\n")
    assert not link.exists() and not link.is_symlink()
    assert (home / ".config/nvim/init.lua").is_symlink()
    assert "bash" not in json.loads(state.read_text())["roots"]


def run():
    for name in ("silentmary", "dutchman"):
        profile_home(name, exercise)
    note("Diff resolution, backup, restore, conflict preservation and selective removal verified")
