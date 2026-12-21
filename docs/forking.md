# Forking

How to make the repo yours. Everything under `~/.config/dotfiles/` is generated, so nothing has to exist before the first run.

## 1. Fork and clone

Fork on GitHub and use `main` on your development machine.

```bash
git clone -b main git@github.com:YOU/dotfiles.git ~/dotfiles
cd ~/dotfiles
git remote add upstream https://github.com/bravomihai/dotfiles.git
```

`stable` is moved by your fork's own CI. GitHub keeps Actions off on a new fork until you enable them on its Actions tab, and until the first green run there is no `stable` to clone or fetch (auto-sync notifies that the fetch failed). Branch protection rules don't carry over to forks either: if you want only CI to move `stable`, protect it in your fork's settings and allow GitHub Actions to push to it.

## 2. Set up commit signing

Auto-sync only applies commits signed by a key listed in the machine's own `~/.config/dotfiles/allowed_signers`. You add that key yourself on every machine, including ones that never commit ([autosync.md](autosync.md#trust)). On the machine you commit from, set up signing in your own `~/.gitconfig`, which the Git module never touches:

```bash
git config --global gpg.format ssh
git config --global user.signingkey ~/.ssh/id_ed25519.pub
git config --global commit.gpgsign true
```

Your `user.name` and `user.email` belong in the same file. Then put the public key in `allowed_signers` on each machine:

```bash
mkdir -p ~/.config/dotfiles
echo "* namespaces=\"git\" $(cut -d' ' -f1,2 ~/.ssh/id_ed25519.pub)" >> ~/.config/dotfiles/allowed_signers
```

On other machines, paste the same line into that file by hand.

## 3. Create your profile

Copy the closest profile and name it after the machine:

```bash
cp profiles/generic.toml profiles/<hostname>.toml
```

Edit `variant`, `modules` and any `[settings.<module>]` values ([configuration.md](configuration.md#profiles)). [modules.md](modules.md) lists what each module offers.

## 4. Install

```bash
./install.sh --profile <hostname>
```

This records the profile in `~/.config/dotfiles/config.toml`, so later runs and auto-sync use it without asking. On another machine, clone your fork with `-b stable` and run the same with that machine's profile ([autosync.md](autosync.md#stable-and-main)). To preselect profiles by hostname instead, add `hosts/<hostname>.toml` ([configuration.md](configuration.md#which-profile-a-machine-gets)).

## 5. Commit

```bash
git add profiles/<hostname>.toml
git commit -S -m "feat(profiles): add <hostname>"
git push
```

## Changing things later

| You want | Do |
| --- | --- |
| A change on every machine | Edit the module's files. Linked files take effect at once; commit them. |
| A different value on one machine | Set it in that machine's profile under `[settings.<module>]`. |
| A per-machine value the module doesn't declare | Declare it in the module's `module.toml` with today's value as the default, then set it in the profile. |
| Different modules | Edit the profile's `modules`, or tick them in the menu. |

## Taking upstream changes

Merge locally, so the merge commit carries your signature:

```bash
git fetch upstream
git merge -S upstream/main
git push
```

Don't use GitHub's **Sync fork** button: it makes an unsigned merge on GitHub, and every machine's auto-sync refuses it. Resolve conflicts in your own profiles in your favour.

## Taking someone else's commits

Their signature means nothing to your machines, so re-sign what you take, and read it first: once you sign it, every machine of yours applies it.

```bash
git fetch https://github.com/THEM/dotfiles.git main
git cherry-pick -S <commit>
```
