# Auto-sync

Every machine pulls its own updates. Nothing ever pushes into a machine, and a machine only applies commits signed by a key it trusts.

## What it does

The `autosync` module installs a user timer (`dotfiles-sync.timer`) that runs two minutes after boot and then on the module's `schedule` setting: hourly, daily on the `server` variant. Each run:

```mermaid
flowchart LR
    F["git fetch"] --> D{"behind, clean, not ahead,<br/>tip signed by a trusted key?"}
    D -->|yes| P["git merge --ff-only"] --> S["install.sh --sync --json"] --> N["notify what's pending"]
    D -->|no| K["skip and notify why"]
```

- It follows `remote` and `branch` from `[autosync]` in `~/.config/dotfiles/config.toml` ([configuration.md](configuration.md#machine-config)). A checkout on another branch is skipped.
- A dirty tree or local commits mean skip and notify. It never stashes, resets or overwrites your work.
- Sync applies user files only ([install.md](install.md#sync-after-pulling)) and never runs sudo. Package, `/etc`, service and group work is reported as pending; run `./install.sh` to apply it.
- If a sync fails or its report is invalid, it retries the same commit on the next clean run.
- Notifications go to the desktop (`notify-send`) and, if `notify` holds an ntfy topic URL, to your phone.

On a headless machine, run `sudo loginctl enable-linger $USER` once so the timer runs without a login. Set `enabled = false` in `config.toml` to pause it.

## Trust

A machine trusts the keys in its own `~/.config/dotfiles/allowed_signers`, never a file in the repo, so no commit can vouch for itself. Updates are checked with `git verify-commit` against that file.

The first install writes it from `git config --global user.signingkey` (SSH keys only; set it up as in [forking.md](forking.md#2-set-up-commit-signing)). Without a key the install works as usual, auto-sync stays off, and the installer and `--health` say how to fix it: set the key and run `./install.sh` again.

The file is never overwritten afterwards. To trust another key, for example a laptop that signs with its own, add a line by hand:

```text
* namespaces="git" ssh-ed25519 AAAA…
```

This is why upstream changes must be merged locally with `git merge -S` and others' commits re-signed with `git cherry-pick -S` ([forking.md](forking.md#taking-upstream-changes)).

## Checking it

```bash
systemctl --user list-timers dotfiles-sync.timer
journalctl --user -u dotfiles-sync.service
./install.sh --health autosync
```

`--health` checks the timer, signatures, pending retries and the last fetched upstream; run `git fetch` first for a fresh comparison.
