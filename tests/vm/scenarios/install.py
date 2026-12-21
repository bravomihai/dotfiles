import json
from pathlib import Path

from common import cmd, HOME, install, note, profile_home, repair, STATE

HOST = {"DOTFILES_HOST": "vm"}


def run():
    # Keep package and service changes out of the config-only fixtures.
    for path in sorted(Path("profiles").glob("*.toml")):
        name = path.stem
        cmd("./install.sh", "--profile", name, "--dry-run", timeout=420)
        def check(home, env):
            cmd("./install.sh", "--diff", "--dry-run", "--configs-only", env=env)
        profile_home(name, check)
    # Like a first install: the machine's own SSH signing key becomes the auto-sync trust anchor.
    (HOME / ".ssh").mkdir(mode=0o700, exist_ok=True)
    cmd("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", HOME / ".ssh/signing")
    cmd("git", "config", "--global", "gpg.format", "ssh")
    cmd("git", "config", "--global", "user.signingkey", HOME / ".ssh/signing.pub")
    install(env=HOST)
    assert json.loads((HOME / STATE).read_text())["profile"] == "dutchman"
    signing = (HOME / ".ssh/signing.pub").read_text().split()[1]
    assert signing in (HOME / ".config/dotfiles/allowed_signers").read_text()


def after_reboot():
    for unit in ("docker.service", "dotfiles-firewall.service"):
        cmd("systemctl", "is-active", unit)
    cmd("systemctl", "--user", "is-active", "dotfiles-sync.timer")
    repair(HOME, HOST, clean=True)
    before = (HOME / STATE).read_bytes()
    assert "Already up to date" in install(env=HOST)
    assert (HOME / STATE).read_bytes() == before
    report = json.loads(cmd("./install.sh", "--health", "--json", env=HOST, expected=(0, 1)))
    checks = {c["id"]: c for c in report["checks"]}
    assert report["schema_version"] == 1 and report["scope"]["profile"] == "dutchman"
    for key in ("configuration.links", "configuration.generated", "configuration.system",
                "services.system.docker.service", "services.system.dotfiles-firewall.service",
                "services.user.dotfiles-sync.timer", "services.groups"):
        assert checks[key]["status"] == "ok", checks[key]
    startup = cmd("nvim", "--headless", "-u", "NONE", "-i", "NONE", "-n", "-c",
                  "lua io.write(vim.pack and type(vim.pack.add) or 'missing')", "-c", "qa!")
    for key, check in checks.items():
        if check["status"] == "fail":
            assert key == "development.nvim" and startup == "missing", check
            note("SKIP native Neovim packages, vim.pack.add unavailable")
    note("Profiles, reboot, services, sync repair and repeat installation verified")
