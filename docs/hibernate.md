# Hibernate

Hibernating writes memory to disk and powers the machine off. The next boot asks for the disk passphrase as usual, then brings the session back.

```bash
hibernate           # save memory to disk and power off
hibernate --check   # only say whether that would work here
```

On a laptop, closing the lid suspends, and after two hours on battery the machine hibernates. Plugged in, it stays suspended. Desktops only get the command.

Install it with `./install.sh hibernate`, or System → Hibernate in the menu. It is never ticked by default. For now it is Arch-only.

## What it needs

The module never creates or resizes swap and never changes boot settings. `hibernate` refuses until the machine has:

| Need | Why |
| --- | --- |
| Swap on disk, about the size of your RAM | zram lives in memory, so it doesn't count |
| All of that swap on LUKS | the image holds everything in memory, unlocked passwords included |
| A systemd initramfs (mkinitcpio's `systemd` hook), or `resume=` on the kernel command line | something has to load the image at boot. With UEFI and systemd no `resume=` is needed. |
| NVIDIA only: the driver not in the initramfs | see below |
| The running kernel's modules still installed | reboot after a kernel update first |

If a check fails when the lid closes, the laptop only suspends.

## NVIDIA

If the driver loads in the initramfs, the machine hibernates, but waking up fails: the driver refuses to hand the card to the saved system, Linux boots normally and the open programs are lost. The journal then says `pci_pm_freeze(): nv_pmops_freeze [nvidia] returns -5`.

Remove the `nvidia` names from `MODULES=()` in `/etc/mkinitcpio.conf`, rebuild one kernel's image, for example with `sudo mkinitcpio -p linux`, and reboot. Keep another kernel's image untouched until that boot worked. The passphrase prompt then uses the firmware's basic display, and the driver loads right after it.

## Black passphrase prompt on wake

Seen on a Gigabyte X870 board with an RTX 5080: after hibernating, the screen stayed black until the disk was unlocked, while normal boots showed the prompt. The machine was only waiting: typing the passphrase or PIN blind still brought the session back.

What fixed it was a visit to the firmware settings. The likely setting is **ErP**, which cuts standby power when the machine is off, so waking becomes a full cold start. It wasn't tested apart from other settings.

| With ErP on | Effect |
| --- | --- |
| Keyboard lights after a shutdown | should go off; without it they stayed lit |
| Start from off | firmware takes about 54 s instead of 18 s |
| Reboot | unchanged, about 17 s |
| Power on by keyboard or network | usually stops working |

Don't set `HibernateMode=shutdown` to fix the prompt on an NVIDIA machine. The prompt did show, but the machine never powered off: the session was saved and the fans kept running until a long press on the power button. Others [report the same](https://forums.developer.nvidia.com/t/hibernate-never-powers-off-stuck-in-nv-pci-shutdown-nv-drm-dev-unload-rtx-5070-laptop-nvidia-open-610-57/382485) with NVIDIA's open driver, versions 610 to 620. The default mode powers off properly.

## If waking up fails

The machine boots normally, without the old session. To skip a saved image on purpose, press `e` on the entry in the boot menu and add `noresume`. `journalctl -b -g 'hibern|PM:'` says what went wrong.
