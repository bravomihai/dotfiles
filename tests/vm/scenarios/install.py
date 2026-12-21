import json

from common import cmd, HOME, install, note, repair, STATE

HOST = {"DOTFILES_HOST": "vm"}


def run():
    # Every profile's preview and config-only diff run in container CI on each distro; here, the real install.
    # A server never commits: no Git signing key here. Its user writes the trusted public key into
    # allowed_signers by hand before the first install. The installer must preserve it.
    cmd("git", "config", "--global", "--unset-all", "user.signingkey", expected=(0, 5))
    (HOME / ".ssh").mkdir(mode=0o700, exist_ok=True)
    cmd("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", HOME / ".ssh/author")
    author = (HOME / ".ssh/author.pub").read_text().split()
    signers = HOME / ".config/dotfiles/allowed_signers"
    signers.parent.mkdir(parents=True, exist_ok=True)
    signers.write_text(f'* namespaces="git" {author[0]} {author[1]}\n')
    out = install(env=HOST)
    assert "Auto-sync needs a trusted key" not in out, out
    assert json.loads((HOME / STATE).read_text())["profile"] == "dutchman"
    assert signers.read_text() == f'* namespaces="git" {author[0]} {author[1]}\n', "installer rewrote allowed_signers"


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
