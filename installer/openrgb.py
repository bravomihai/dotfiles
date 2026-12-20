"""Preserve private lighting settings before changing the early OpenRGB service."""
import json
import os
from pathlib import Path
import re
import sys
import tempfile

UNIT = Path("/etc/systemd/system/openrgb-early.service")
PROFILE = Path("/etc/openrgb/profiles/early-rgb.json")


def legacy_profile(unit=UNIT):
    if not unit.exists():
        return None
    match = re.search(r"^ExecStart=.*\s--profile[= ]+([A-Za-z0-9_-]+)\s*$", unit.read_text(), re.M)
    if not match:
        raise ValueError(f"Unrecognized OpenRGB service in {unit}. Review the profile manually.")
    return None if match[1] == "early-rgb" else match[1]


def read_profile(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Missing or indirect OpenRGB profile: {path}")
    data = json.loads(path.read_bytes())
    if not isinstance(data, dict) or not isinstance(data.get("controllers"), list):
        raise ValueError(f"Invalid OpenRGB profile: {path}")
    return data


def migrate(unit=UNIT, target=PROFILE):
    """Called before replacing the old unit. Never overwrite either private profile."""
    name = legacy_profile(unit)
    if not name:
        return
    if any(p.is_symlink() for p in target.parents):
        raise ValueError(f"Indirect OpenRGB directory: {target.parent}")
    if target.exists() or target.is_symlink():
        data = read_profile(target)
        if data.get("profile_name") != "early-rgb" or not data["controllers"]:
            raise ValueError(f"Review existing empty or mismatched {target} before switching profiles")
        print(f"Keeping existing {target}")
        return
    source = target.with_name(name + ".json")
    data = read_profile(source)
    data["profile_name"] = "early-rgb"
    # Publish a complete, private file without replacing a concurrently created profile.
    with tempfile.NamedTemporaryFile("w", dir=target.parent) as tmp:
        json.dump(data, tmp, indent=2)
        tmp.write("\n")
        tmp.flush()
        os.fsync(tmp.fileno())
        os.link(tmp.name, target)
    print(f"Copied {source} to {target}. Original retained.")


if __name__ == "__main__":
    try:
        migrate()
    except (OSError, ValueError) as error:
        sys.exit(f"OpenRGB migration stopped: {error}")
