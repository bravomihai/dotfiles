import json

from common import cmd, HOME, install, note, repair, STATE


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
    out = install("--profile", "dutchman")
    assert "Auto-sync needs a trusted key" not in out, out
    saved = json.loads((HOME / STATE).read_text())
    assert saved["profile"] == "dutchman" and saved["variant"] == "server"
    assert "docker" not in saved["options"] and saved["options"]["nvim"] == []
    assert signers.read_text() == f'* namespaces="git" {author[0]} {author[1]}\n', "installer rewrote allowed_signers"


def after_reboot():
    cmd("systemctl", "--user", "is-active", "dotfiles-sync.timer")
    repair(HOME, clean=True)
    before = (HOME / STATE).read_bytes()
    assert "Already up to date" in install()
    assert (HOME / STATE).read_bytes() == before
    report = json.loads(cmd("./install.sh", "--health", "--json"))
    checks = {c["id"]: c for c in report["checks"]}
    assert report["schema_version"] == 1 and report["scope"]["profile"] == "dutchman"
    for key in ("configuration.links", "configuration.generated", "configuration.system",
                "services.user.dotfiles-sync.timer"):
        assert checks[key]["status"] == "ok", checks[key]
    assert "services.groups" not in checks and "development.nvim" not in checks
    cmd("nvim", "--headless", "-i", "NONE", "-n", "-c",
        "lua if vim.v.errmsg ~= '' or not vim.o.number then vim.cmd('cquit') end", "-c", "qa!")
    note("Server profile, minimal Neovim, reboot, services, sync repair and repeat installation verified")
