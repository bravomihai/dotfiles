#!/bin/sh
# Build a real initramfs with the early-RGB hook inside a throwaway container and
# check what landed in the image. Needs root in the container, never on the host.
# Local use: docker run --rm -v "$PWD:/src:ro" archlinux:latest /src/tests/initramfs.sh
set -eu
. /etc/os-release
src=$(cd -- "$(dirname -- "$0")/.." && pwd)
module="$src/modules/openrgb"

# Stand-in private files: the real ones stay on the machine.
mkdir -p /etc/openrgb/profiles
echo '{}' > /etc/openrgb/Configuration.json
echo '{}' > /etc/openrgb/OpenRGB.json
cp "$module/seed/etc/openrgb/profiles/early-rgb.json" /etc/openrgb/profiles/
grep -q vendor_id /proc/cpuinfo || { echo "no vendor_id in /proc/cpuinfo" >&2; exit 1; }
install -Dm644 "$module/system/etc/systemd/system/openrgb-early.service" /etc/systemd/system/openrgb-early.service

case "$ID" in
arch)
    pacman -Syu --noconfirm --needed mkinitcpio linux openrgb qt6-base systemd >/dev/null
    cp -r "$module/initramfs/mkinitcpio/etc/." /etc/
    kver=$(ls /usr/lib/modules | head -1)
    mkinitcpio -c /etc/mkinitcpio-openrgb.conf -k "$kver" -g /tmp/test.img >/tmp/build.log 2>&1 \
        || { cat /tmp/build.log; exit 1; }
    list=$(lsinitcpio /tmp/test.img)
    ;;
fedora)
    dnf install -y -q dracut kernel-core kernel-modules openrgb >/dev/null
    cp -r "$module/initramfs/dracut/etc/." /etc/
    kver=$(ls /usr/lib/modules | head -1)
    dracut --force --no-hostonly --kver "$kver" /tmp/test.img >/tmp/build.log 2>&1 || { cat /tmp/build.log; exit 1; }
    list=$(lsinitrd /tmp/test.img)
    ;;
# Debian stable doesn't package OpenRGB, so its initramfs-tools hook is only syntax-checked.
*) echo "No initramfs recipe for $ID" >&2; exit 1 ;;
esac

driver=$(awk -F': ' '/^vendor_id/ {print $2; exit}' /proc/cpuinfo)
case "$driver" in AuthenticAMD) driver=i2c-piix4 ;; GenuineIntel) driver=i2c-i801 ;; esac
status=0
for want in usr/bin/openrgb libqoffscreen.so etc/systemd/system/openrgb-early.service \
            etc/openrgb/profiles/early-rgb.json i2c-dev "$driver"; do
    if printf '%s\n' "$list" | grep -q -- "$want"; then echo "ok   $want"; else echo "MISS $want"; status=1; fi
done
if [ "${LAB_EXPORT_KERNEL:-}" = 1 ]; then
    kernel="/usr/lib/modules/$kver/vmlinuz"
    [ -f "$kernel" ] || kernel="/boot/vmlinuz-$kver"
    install -m600 "$kernel" /tmp/kernel
fi
exit $status
