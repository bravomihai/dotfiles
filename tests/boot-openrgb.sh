#!/usr/bin/env bash
# Boot a disposable Arch test kernel and initramfs built with tests/initramfs.sh.
# Usage: tests/boot-openrgb.sh /path/to/vmlinuz-linux /path/to/test.img
# The guest has no disks, network or host devices. Its root wait keeps the initrd alive.
set -euo pipefail
kernel=$(realpath -e "$1")
image=$(realpath -e "$2")
work=$(mktemp -d)
pid=
cleanup() {
    if [[ -n $pid ]]; then
        kill "$pid" 2>/dev/null || true
        wait "$pid" 2>/dev/null || true
    fi
    rm -rf -- "$work"
}
trap cleanup EXIT
cd "$work"
case $(awk '/^vendor_id/ {print $3; exit}' /proc/cpuinfo) in
    AuthenticAMD|HygonGenuine) driver=i2c_piix4 ;;
    GenuineIntel) driver=i2c_i801 ;;
    *) echo "Unsupported CPU vendor" >&2; exit 1 ;;
esac

# Append a test-only unit drop-in. It observes module state without loading anything.
dir=etc/systemd/system/openrgb-early.service.d
mkdir -p "$dir"
cat > "$dir/probe.conf" <<EOF
[Service]
ExecStartPre=/bin/sh /check-drivers $driver
StandardOutput=tty
StandardError=tty
TTYPath=/dev/ttyS0
EOF
cat > check-drivers <<'EOF'
set -eu
echo
for module in "$1" i2c_dev; do
    if ! test -r "/sys/module/$module/initstate"; then
        echo "RGB probe: missing $module"
        exit 1
    fi
    read -r state < "/sys/module/$module/initstate"
    echo "RGB probe: $module $state"
    test "$state" = live
done
echo 'RGB probe: ready'
EOF
cp "$image" boot.img
truncate -s %4 boot.img
printf '%s\n' "$dir" "$dir/probe.conf" check-drivers | cpio -o -H newc --owner=0:0 --quiet >> boot.img
qemu-system-x86_64 -enable-kvm -cpu host -smp 2 -m 2048 -nodefaults -display none \
    -no-reboot -serial file:console.log -kernel "$kernel" -initrd boot.img \
    -append 'console=ttyS0 systemd.show_status=false root=/dev/vda rw rd.systemd.wants=openrgb-early.service' &
pid=$!
for _ in {1..90}; do
    if grep -q 'Profile loaded successfully' console.log 2>/dev/null; then break; fi
    if grep -q 'RGB probe: missing' console.log 2>/dev/null || ! kill -0 "$pid" 2>/dev/null; then break; fi
    sleep 1
done
grep -E 'RGB probe:|Profile loaded successfully|i2c_dev:|OpenRGB profile in the initramfs' console.log || true
awk -v driver="$driver" '
    $0 ~ "RGB probe: " driver " live" {bus=NR}
    /RGB probe: i2c_dev live/ {dev=NR}
    /RGB probe: ready/ {ready=NR}
    /Profile loaded successfully/ {loaded=NR}
    END {exit !(bus && dev && bus < dev && dev < ready && ready < loaded)}
' console.log || { tail -40 console.log >&2; exit 1; }
