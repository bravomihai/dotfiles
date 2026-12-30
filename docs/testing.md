# Testing

Three layers, cheapest first. None of them installs anything on, or changes the configuration of, the machine you run them on.

| Layer | Runs | Where |
| --- | --- | --- |
| Unit tests | the suite, with temporary homes and real Stow | your machine, every CI run |
| Containers | the suite, which previews every profile against the distro's package index; a real initramfs build | Docker locally, GitHub Actions on every push (x86_64 and arm64) |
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

`tests/ci.sh` installs the test tools, then runs the suite as an unprivileged user. The suite previews every profile (`./install.sh --profile <p> --dry-run`) against that container's real package index, and checks that `docs/modules.md` matches the manifests. It supports `archlinux:latest`, `fedora:latest` and `debian:stable`. `tests/initramfs.sh` builds a real image with the early-RGB hook and checks what landed in it, on Arch and Fedora.

## VM lab

`tests/lab` tests the working tree, uncommitted and untracked (not ignored) files included, in disposable guests. Nothing is pushed or deployed.

```bash
./tests/lab                          # every scenario on the KVM distros (arch, debian, fedora)
./tests/lab -d debian-arm64          # every scenario on the emulated arm64 guest (opt-in, slow)
./tests/lab install                  # one scenario everywhere
./tests/lab -d arch                  # every scenario on one distro
./tests/lab desktop -d arch          # one scenario on one distro
./tests/lab boot -d fedora --debug   # then a shell in the guest and a VNC console
```

That's the whole interface: an optional scenario, `-d`/`--distro` and `--debug` (needs `-d` and a terminal). Images, snapshots, ports, parallelism and cleanup are automatic.

### Scenarios

| Scenario | Proves |
| --- | --- |
| `install` | an explicit install of the upstream server profile with a headless Neovim startup check, reboot, services, `--sync` repairing a removed link, a repeat install that changes nothing, `--health` |
| `sync` | `--sync` repairs; auto-sync against a bare remote inside the guest with throwaway keys: timer stays active with empty or malformed keys, pausing skips the fetch, adding a key allows the next run, removing the last key blocks updates, manual timer stop verified, unsigned and unknown-key commits refused, a dirty checkout or edited generated file blocks the update, an interrupted sync is retried, pending package work is reported, unpushed work is never overwritten |
| `recovery` | a personal edit to a managed file: `--diff` shows it, `--sync` refuses to overwrite it, the interactive diff replaces it with a backup, `--restore` brings it back and won't clobber a newer edit, `--remove` detaches one module only |
| `desktop` | desktop vs laptop configuration, then a real Hyprland session (Arch) or the Sway session that stands in for it (Debian, Fedora) on a virtual display: config errors or Sway's socket, monitors, Waybar, GTK and Qt themes (the Qt one through `environment.d` under Sway), PipeWire, portals, a notification, a Kitty window, health checks and a screenshot |
| `boot` | builds a real initramfs with the OpenRGB hook, boots it in a second, diskless QEMU: the SMBus driver and `i2c_dev` must be live before OpenRGB starts and load a synthetic profile |
| `hibernate` | Arch only: the module refuses missing and unencrypted swap, and closing the lid then only suspends; with a swap file on LUKS, under UEFI, the command and suspend-then-hibernate power the guest off and the next boot brings the same session back. No NVIDIA card in the guest, so that part is only unit-tested. |

### Distros

Pinned cloud images, verified by SHA-256. Debian uses the `generic` image, not `genericcloud`: the cloud kernel has no display drivers.

| | `arch` | `debian` (13) | `fedora` (45) | `debian-arm64` (13, emulated) |
| --- | --- | --- | --- | --- |
| install, sync, recovery | full | full | full | full |
| desktop | Hyprland session | Sway session | Sway session | configuration only: a software-rendered session under emulation adds nothing the native guests don't |
| hibernate | full | skipped | skipped | skipped |
| boot | mkinitcpio, full | initramfs-tools image and its fallback; RGB skipped (no OpenRGB package) | dracut, full | initramfs-tools image and its fallback; early RGB is x86_64-only |

**The arm64 guest** covers the Pi's CPU architecture. There is no KVM across architectures, so QEMU emulates it (TCG) with UEFI firmware. That makes it several times slower, so a bare `./tests/lab` leaves it out and only `-d debian-arm64` runs it. Every host and guest timeout for it is stretched by a fixed factor, and no assertion changes.

### Host needs

Install the **Testing (VM lab)** module: `./install.sh testing`, or Development → Testing (VM lab) in the menu. It holds the lab's host packages for Arch, Debian and Fedora (QEMU for x86_64 and, as its `arm64` option, for arm64 with UEFI firmware, plus qemu-img, cloud-image-utils, UEFI firmware, OpenSSH, Python, Git, curl and cpio). `./tests/lab` checks that same list before it starts, names whatever is missing and points at the module. The module is never ticked by default or by select-all, and it is hidden on machines without `/dev/kvm` or with a non-x86_64 CPU. You also need read/write access to `/dev/kvm`.

A full run of the KVM distros takes about 15 minutes and 4.5 GB of RAM per parallel guest.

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
| `CI` (`.github/workflows/ci.yml`) | every push and pull request | `tests/ci.sh` in Arch, Fedora and Debian containers, and Debian on a native arm64 runner |
| `VM lab` (`.github/workflows/vm.yml`) | manually | `tests/lab -d <distro>`, one job per distro including `debian-arm64`, host packages from the Testing module, reports kept as artifacts |

Run the lab locally before anything reaches a real machine.
