"""Use only synthetic commits, keys and a bare remote inside this guest."""
import json
from pathlib import Path
import tempfile

from common import cmd, HOME, install, note, profile_home, repair, sync


def run():
    for name in ("silentmary", "dutchman"):
        profile_home(name, repair)
    install("--variant", "generic", "bash", "nvim", "--configs-only")
    with tempfile.TemporaryDirectory() as tmp:
        updates(Path(tmp))
    note("Manual repair, trust checks, pending actions, divergence and interrupted sync verified")


def updates(tmp):
    remote = tmp / "remote.git"
    for name in ("trusted", "unknown"):
        cmd("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", tmp / name)
    # Trust is only what the user writes into allowed_signers. A first install creates it with comments only,
    # even with a signing key in Git config. The timer starts independently of trust.
    cmd("git", "config", "--global", "gpg.format", "ssh")
    cmd("git", "config", "--global", "user.signingkey", tmp / "trusted.pub")
    signers = HOME / ".config/dotfiles/allowed_signers"
    signers.unlink(missing_ok=True)
    assert "Auto-sync needs a trusted key" in install("autosync")
    timer = "dotfiles-sync.timer"
    service = "dotfiles-sync.service"
    cmd("systemctl", "--user", "is-enabled", timer)
    cmd("systemctl", "--user", "is-active", timer)
    header = signers.read_text()
    assert header.startswith("#") and all(l.startswith("#") or not l.strip() for l in header.splitlines()), header
    trusted = (tmp / "trusted.pub").read_text().split()
    authorized = header + f'* namespaces="git" {trusted[0]} {trusted[1]}\n'
    settings = HOME / ".config/dotfiles/config.toml"
    config = settings.read_text()
    # No checkout yet, so auto-sync defaults to stable, the branch CI fast-forwards; this remote serves it.
    assert 'remote = "origin"' in config and 'branch = "stable"' in config, config
    assert not Path(".git").exists() and not Path(".allowed_signers").exists()
    cmd("git", "init", "-b", "stable")
    cmd("git", "init", "--bare", "-b", "stable", remote)

    def git(*args, **kwargs):
        return cmd("git", *args, echo=False, **kwargs)

    for name, value in (("user.name", "Lab"), ("user.email", "lab@example.invalid"),
                        ("gpg.format", "ssh"), ("user.signingkey", tmp / "trusted")):
        git("config", name, value)
    git("add", "-A")
    git("commit", "-S", "-m", "test: seed lab")
    git("remote", "add", "origin", remote)
    git("push", "-u", "origin", "stable")
    marker = Path(".git/dotfiles-sync-pending")
    target = HOME / ".config/bash/lab"

    def update(name, signer="trusted"):
        # Write the candidate tree in a separate index to keep the tested checkout clean.
        env = {"GIT_INDEX_FILE": str(tmp / "index")}
        git("read-tree", "HEAD", env=env)
        blob = git("hash-object", "-w", "--stdin", data=name)
        git("update-index", "--add", "--cacheinfo", f"100644,{blob},modules/bash/home/.config/bash/lab", env=env)
        tree = git("write-tree", env=env)
        sign = ["-S"] if signer else []
        tip = git("-c", f"user.signingkey={tmp / signer}", "commit-tree", tree, "-p", "HEAD",
                  *sign, "-m", "test: " + name)
        # Each candidate replaces stable in the guest-only remote, the branch config.toml follows.
        git("push", "--force", "origin", f"{tip}:refs/heads/stable")
        return tip

    def auto(code, message):
        text = cmd("python3", "-IB", "installer/autosync.py", expected=(code,))
        assert message in text, text

    first = git("rev-parse", "HEAD")
    cmd("systemctl", "--user", "start", service, expected=(1,))
    assert cmd("systemctl", "--user", "show", "-p", "ExecMainStatus", "--value", service) == "1"
    cmd("systemctl", "--user", "is-active", timer)
    # The placeholder is valid Base64 but OpenSSH cannot read it as a public key.
    signers.write_text(header + '* namespaces="git" ssh-ed25519 AAAA\n')
    auto(1, "has no valid key")
    assert "Auto-sync needs a trusted key" in install("autosync", "--dry-run")
    health = json.loads(cmd("./install.sh", "--health", "autosync", "--json"))
    checks = {c["id"]: c for c in health["checks"]}
    assert checks["automation.signers"]["status"] == "warn", checks
    assert checks["services.user.dotfiles-sync.timer"]["status"] == "ok", checks
    # Pausing skips validation and fetching without disabling an existing timer.
    assert "enabled = true" in config
    settings.write_text(config.replace("enabled = true", "enabled = false"))
    auto(0, "auto-sync is off")
    cmd("systemctl", "--user", "is-active", timer)
    settings.write_text(config)
    assert not Path(".git/FETCH_HEAD").exists()
    signers.write_text(authorized)
    cmd("systemctl", "--user", "start", service)
    assert Path(".git/FETCH_HEAD").is_file()
    # Changed units count right away: the timer is a generated file, the service a link into the checkout.
    module = Path("modules/autosync")
    source = module / "home/.config/systemd/user" / service
    manifest = module / "module.toml"
    for path, old, new in ((manifest, 'default = "hourly"', 'default = "yearly"'),
                           (source, "Description=dotfiles: pull", "Description=changed: pull")):
        assert old in path.read_text()
        path.write_text(path.read_text().replace(old, new))
    sync()
    assert "OnCalendar=*-01-01" in cmd("systemctl", "--user", "show", "-p", "TimersCalendar", timer)
    assert "changed:" in cmd("systemctl", "--user", "show", "-p", "Description", service)
    git("checkout", "--", module)
    sync()
    assert "OnCalendar=*-01-01" not in cmd("systemctl", "--user", "show", "-p", "TimersCalendar", timer)
    # Prevent a scheduled run racing the synthetic commits below.
    cmd("systemctl", "--user", "stop", timer)
    assert cmd("systemctl", "--user", "is-active", timer, expected=(3,)) == "inactive"
    note("Empty and invalid keys blocked fetch. Pause, recovery and manual timer stop verified.")
    for key in ("", "unknown"):
        update(key or "unsigned", key)
        auto(1, "not signed")
        assert git("rev-parse", "HEAD") == first and not target.exists() and not marker.exists()
    tip = update("approved")
    dirty = Path("dirty")
    dirty.write_text("local")
    auto(1, "uncommitted")
    assert git("rev-parse", "HEAD") == first and dirty.read_text() == "local"
    dirty.unlink()
    # An edited generated file must block unattended changes, even after fast-forward.
    options = HOME / ".config/nvim/dotfiles_options.lua"
    original = options.read_bytes()
    options.write_text("personal")
    auto(1, "Local changes")
    assert marker.read_text().strip() == tip == git("rev-parse", "HEAD")
    assert options.read_text() == "personal" and not target.exists()
    options.write_bytes(original)
    auto(0, "retry after interrupted sync")
    assert target.read_text() == "approved" and not marker.exists()
    assert sync()["pending"]["packages"]  # Config-only setup deliberately lacks development packages.
    accepted = update("accepted")
    signers.write_text(header)
    auto(1, "has no valid key")
    assert git("rev-parse", "HEAD") == tip and target.read_text() == "approved"
    signers.write_text(authorized)
    auto(0, "Manual installation needed")
    assert git("rev-parse", "HEAD") == accepted
    assert target.read_text() == "accepted"
    update("divergent")
    git("commit", "-S", "--allow-empty", "-m", "test: local work")
    before = git("rev-parse", "HEAD")
    auto(1, "unpushed")
    assert git("rev-parse", "HEAD") == before
