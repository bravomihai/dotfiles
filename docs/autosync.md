# Auto-sync

Every machine pulls its own updates. Nothing ever pushes into a machine, and a machine only applies commits signed by a key it trusts.

## What it does

The `autosync` module installs a user timer (`dotfiles-sync.timer`) that runs two minutes after boot and then on the module's `schedule` setting: hourly, daily on the `server` variant. Each run:

```mermaid
flowchart LR
    A{"Updates enabled?"} -->|no| B["Exit quietly"]
    A -->|yes| C{"Trusted key configured?"}
    C -->|no| E["Report missing key and fail"]
    C -->|yes| F["git fetch"] --> D{"behind, clean, not ahead,<br/>tip signed by a trusted key?"}
    D -->|yes| P["git merge --ff-only"] --> S["install.sh --sync --json"] --> N["notify what's pending"]
    D -->|no| K["skip and notify why"]
```

- It follows `remote` and `branch` from `[autosync]` in `~/.config/dotfiles/config.toml` ([configuration.md](configuration.md#machine-config)). A checkout on another branch is skipped.
- A dirty tree or local commits mean skip and notify. It never stashes, resets or overwrites your work.
- Sync applies user files only ([install.md](install.md#sync-after-pulling)) and never runs sudo. Package, `/etc`, service and group work is reported as pending; run `./install.sh` to apply it.
- If a sync fails or its report is invalid, it checks the signature of the same commit again and retries it on the next clean run.
- Notifications go to the desktop (`notify-send`) and, if `notify` holds an ntfy topic URL, to your phone.

On a headless machine, run `sudo loginctl enable-linger $USER` once so the timer runs without a login. Set `enabled = false` under `[autosync]` in `config.toml` to pause updates. An existing timer can still wake the service, which then exits quietly.

To stop the timer manually, run `systemctl --user stop dotfiles-sync.timer`. To keep it stopped across logins, run `systemctl --user disable --now dotfiles-sync.timer`. Start it again with `systemctl --user enable --now dotfiles-sync.timer`. A full install that includes `autosync` with `enabled = true` also enables the timer.

## Stable and main

You commit and push to `main`. When CI passes on a push to `main` (every container job, x86_64 and arm64), its last job fast-forwards `stable` to that commit. Machines that only use the dotfiles follow `stable`, so a commit that breaks CI never reaches them.

- The job only fast-forwards. It pushes the same commit, so your signatures stay and auto-sync's trust check still applies. If `stable` ever holds a commit `main` doesn't, the job fails and leaves it alone.
- A machine follows whatever its checkout tracks. Clone with `git clone -b stable …` for a machine that should only get tested commits. Keep the machine you develop on on `main`, where auto-sync skips with a note whenever you have unpushed commits.
- To move a machine over later, run `git switch stable` in its checkout and set `branch = "stable"` in its `config.toml`.
- The VM lab workflow is manual and doesn't move `stable`. Run the lab before you push.

## Trust

A machine trusts the keys in its own `~/.config/dotfiles/allowed_signers`, never a file in the repo, so no commit can vouch for itself. The installer, health check and sync service use OpenSSH's `ssh-keygen` to check the public key data. Updates are checked with `git verify-commit` against that file. Only SSH signatures count: a GPG or X.509 signature is refused, whatever the keyring says.

You fill it, on every machine, by hand. When the file is missing, the installer creates it with only a comment that explains what it is and the line format. It never writes a key into it, not even your own `user.signingkey`, and never changes it once it exists. A machine that never commits, such as a server, needs no signing key of its own, only this file.

Add one line per key you sign commits with, the public key as in its `.pub` file:

```text
* namespaces="git" ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAA… you@laptop
```

Get the key with `cat ~/.ssh/id_ed25519.pub` on the machine you commit from, or copy it from your password manager's SSH key item.

The timer runs even if the signer list is empty. If the file is missing or contains only comments, each scheduled attempt reports the problem and fails before fetching. Adding a key takes effect on the next run without reinstalling or restarting the timer. Removing the last key blocks updates again.

This is why upstream changes must be merged locally with `git merge -S` and others' commits re-signed with `git cherry-pick -S` ([forking.md](forking.md#taking-upstream-changes)).

## Checking it

```bash
systemctl --user list-timers dotfiles-sync.timer
journalctl --user -u dotfiles-sync.service
./install.sh --health autosync
```

`--health` checks the timer, signatures, pending retries and the last fetched upstream; run `git fetch` first for a fresh comparison.
