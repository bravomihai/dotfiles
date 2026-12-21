# Testing

Three layers, cheapest first. None of them installs anything on, or changes the configuration of, the machine you run them on.

| Layer | Runs | Where |
| --- | --- | --- |
| Unit tests | the suite, with temporary homes and real Stow | your machine, every CI run |
| Containers | the suite and every profile's dry run per distro; a real initramfs build | Docker locally, GitHub Actions on every push |
| VM lab | real installs, reboots, auto-sync, a desktop session, an early-boot initramfs | KVM locally, GitHub Actions on demand |

## Unit tests

```bash
python3 -B -m unittest discover -s tests -v
```

They use temporary home directories, real Stow and, if installed, Hyprland's config verifier. Tests whose tools are missing are skipped.

## Containers

```bash
docker run --rm -v "$PWD:/src:ro" debian:stable /src/tests/ci.sh
docker run --rm -v "$PWD:/src:ro" archlinux:latest /src/tests/initramfs.sh
```

`tests/ci.sh` installs the test tools, then as an unprivileged user runs the suite and `./install.sh --profile <p> --dry-run` for every profile. It supports `archlinux:latest`, `fedora:latest` and `debian:stable`. `tests/initramfs.sh` builds a real image with the early-RGB hook and checks what landed in it, on Arch and Fedora.

## VM lab

`tests/lab` tests the working tree, uncommitted and untracked (not ignored) files included, in disposable KVM guests. Nothing is pushed or deployed.

```bash
./tests/lab                          # every scenario on every distro
./tests/lab install                  # one scenario everywhere
./tests/lab -d arch                  # every scenario on one distro
./tests/lab desktop -d arch          # one scenario on one distro
./tests/lab boot -d fedora --debug   # then a shell in the guest and a VNC console
```

That's the whole interface: an optional scenario, `-d`/`--distro` and `--debug` (needs `-d` and a terminal). Images, snapshots, ports, parallelism and cleanup are automatic.

### Scenarios

| Scenario | Proves |
| --- | --- |
| `install` | every profile's dry run and diff; a real install of the server profile (`DOTFILES_HOST=vm`), reboot, services, `--sync` repairing a removed link, a repeat install that changes nothing, `--health` |
| `sync` | `--sync` repairs; auto-sync against a bare remote inside the guest with throwaway keys: unsigned and unknown-key commits refused, a dirty checkout or edited generated file blocks the update, an interrupted sync is retried, pending package work is reported, unpushed work is never overwritten |
| `recovery` | a personal edit to a managed file: `--diff` shows it, `--sync` refuses to overwrite it, the interactive diff replaces it with a backup, `--restore` brings it back and won't clobber a newer edit, `--remove` detaches one module only |
| `desktop` | desktop vs laptop configuration, then a real Hyprland session on a virtual display: config errors, monitors, Waybar, GTK and Qt themes, PipeWire, portals, a notification, a Kitty window, health checks and a screenshot |
| `boot` | builds a real initramfs with the OpenRGB hook, boots it in a second, diskless QEMU: the SMBus driver and `i2c_dev` must be live before OpenRGB starts and load a synthetic profile |

### Distros

Pinned cloud images, verified by SHA-256.

| | `arch` | `debian` (13) | `fedora` (45) |
| --- | --- | --- | --- |
| install, sync, recovery | full | full | full |
| desktop | full | configuration only (no Hyprland package) | configuration only (same) |
| boot | mkinitcpio, full | initramfs-tools image and its fallback; RGB skipped (no OpenRGB package) | dracut, full |

TODO: emulated arm64 target and Sway in `desktop`, details pending.

### Host needs

`/dev/kvm`, `qemu-system-x86_64`, `qemu-img`, `cloud-localds` (cloud-image-utils), `ssh`, `ssh-keygen`, `curl`, `git`, and `cpio` for `boot`. A full run takes about 15 minutes and 4.5 GB of RAM per parallel guest.

### Results

Each run prints a table and writes `~/.cache/dotfiles-vm/reports/<time>/result.json`. Next to it, per distro and scenario: `run.log` (every host and guest command), `console.log` (serial), `journal.log`, `installer.log`, `health.json`, and where they apply `desktop.png` and `desktop-debug.txt`. Images and baselines are cached in `~/.cache/dotfiles-vm`; set `VM_CACHE` to move it.

| Result | Means |
| --- | --- |
| `PASS` | every assertion held |
| `SKIP` | this distro can't do it (named in the detail); a limitation, not a failure |
| `FAIL` | the reason and the log to open |

Exit code 0 when nothing failed, 1 otherwise, 130 when cancelled (Ctrl+C stops every guest).

### Debugging

With `--debug`, after the scenario (pass or fail) you get an SSH shell in the guest, and the run prints the guest's private VNC socket, for example `vncviewer /tmp/lab-…/display`. Leaving the shell discards the guest.

### How it works

Each distro gets one provisioned baseline (cloud-init, a throwaway SSH key, the tools, a frozen copy of the tree), and each scenario runs on its own copy-on-write snapshot of it. SSH goes over a free localhost port; there are no shared folders, and your SSH agent and config are never used. Guests carry a lab-only serial number and scenario code refuses to run anywhere else. Everything but the reports is removed at the end, even on failure.

## CI

| Workflow | When | Runs |
| --- | --- | --- |
| `CI` (`.github/workflows/ci.yml`) | every push and pull request | `tests/ci.sh` in Arch, Fedora and Debian containers |
| `VM lab` (`.github/workflows/vm.yml`) | manually | `tests/lab -d <distro>`, one job per distro, reports kept as artifacts |

Run the lab locally before anything reaches a real machine.
