"""Inspect the running boot without reading private lighting settings or rebuilding images."""
from pathlib import Path
import platform
import re

import initramfs
import openrgb


def journal(report, text, driver):
    fix = "Review journalctl -b -u systemd-modules-load.service -u openrgb-early.service."
    if not text:
        report.add("boot.journal", "skip", "No accessible early boot journal.", fix)
        return
    lines = text.splitlines()
    start = next((i for i, line in enumerate(lines) if "Started Apply the OpenRGB profile" in line), None)
    if start is None:
        report.add("boot.order", "skip", "OpenRGB start time unavailable.", fix)
    else:
        def inserted(module):
            return next((i for i, line in enumerate(lines) if f"Inserted module '{module}'" in line), None)
        positions = [inserted(m) for m in (driver, "i2c_dev") if m]
        if any(i is not None and i >= start for i in positions):
            report.add("boot.order", "fail", "A driver loaded after OpenRGB started.", fix)
        elif not driver or None in positions:
            report.add("boot.order", "skip", "The journal does not prove both driver load times.", fix)
        else:
            report.add("boot.order", "ok", f"{driver} and i2c_dev loaded before OpenRGB.")
    loaded = "Profile loaded successfully" in text
    failed = re.search(r"failed to load profile|profile failed to load|openrgb-early.service: Failed", text, re.I)
    report.test("boot.profile", loaded and not failed, "OpenRGB confirmed profile loading.",
                "Profile load failed." if failed else "No profile load confirmation.", fix, "fail" if failed else "warn")


def image_path(tool):
    kernel = platform.release()
    if tool.name == "mkinitcpio":
        pkgbase = Path("/usr/lib/modules", kernel, "pkgbase").read_text().strip()
        return Path("/boot", f"initramfs-{pkgbase}.img")
    if tool.name == "dracut":
        return Path("/boot", f"initramfs-{kernel}.img")
    return Path("/boot", f"initrd.img-{kernel}")


def image(report, tool, driver, query):
    fix = f"Inspect the selected boot image with {tool.inspect} and review the OpenRGB hook."
    try:
        path = image_path(tool)
        path.stat()
    except OSError:
        report.add("boot.image", "skip", "The default image is private or unavailable.", fix)
        return
    listing = query(tool.inspect, str(path), timeout=30)
    if not listing:
        report.add("boot.image", "skip", f"Cannot inspect {path}.", fix)
        return
    required = ["usr/bin/openrgb", "libqoffscreen.so",
                "etc/openrgb/Configuration.json", "etc/openrgb/OpenRGB.json"]
    if tool.name == "initramfs-tools":
        required += ["scripts/init-top/openrgb", "etc/openrgb-driver"]
    else:
        required.append("openrgb-early.service")
    if tool.name == "mkinitcpio":
        required.append("modules-load.d/openrgb-early.conf")
    missing = [name for name in required if name not in listing]
    # OpenRGB 1.0+ saves profiles/early-rgb.json, the release candidates and 0.9 early-rgb.orp.
    if not any(p in listing for p in ("etc/openrgb/profiles/early-rgb.json", "etc/openrgb/early-rgb.orp")):
        missing.append("the early-rgb profile")
    for name in (driver, "i2c_dev"):
        if name and name + ".ko" not in listing.replace("-", "_"):
            missing.append(name)
    report.test("boot.image", not missing, f"OpenRGB files and drivers found in {path}.",
                f"Missing from {path} " + ", ".join(missing), fix, "warn")


def inspect(report, query):
    tool = initramfs.detect()
    driver, vendor = initramfs.smbus_driver()
    report.test("boot.tool", tool is not None, f"{tool.name if tool else ''} · {vendor}",
                "No supported initramfs tool.", "Check the image builder for this kernel.", "warn")
    if openrgb.legacy_profile():
        report.add("boot.migration", "warn", "The installed service uses an older profile name.",
                   "Back up /etc/openrgb privately and review the OpenRGB installation plan.")
    args = Path("/proc/cmdline").read_text().split()
    if not ({"rd.systemd.wants=openrgb-early.service", "openrgb.early"} & set(args)):
        report.add("boot.activation", "skip", "Early RGB was not requested for this boot.")
        return
    report.add("boot.activation", "ok", "Early RGB requested.")
    if tool:
        image(report, tool, driver, query)
    if "rd.systemd.wants=openrgb-early.service" in args:
        text = query("journalctl", "--no-pager", "-q", "-b", "-o", "short-monotonic",
                     "-u", "systemd-modules-load.service", "-u", "openrgb-early.service")
        journal(report, text, driver)
    else:
        report.add("boot.order", "skip", "The initramfs-tools script has no systemd service journal.")
