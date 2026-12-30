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

## If waking up fails

The machine boots normally, without the old session. To skip a saved image on purpose, press `e` on the entry in the boot menu and add `noresume`. `journalctl -b -g 'hibern|PM:'` says what went wrong.
