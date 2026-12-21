"""Which profile a machine gets on its first run: hosts/<name>.toml, else a hardware guess.

The name comes from $DOTFILES_HOST, then the system hostname. After the first run the profile
lives in ~/.config/dotfiles/config.toml, so host files only matter for a machine's first install.
"""
from dataclasses import dataclass, field
import os
from pathlib import Path
import platform
import re

from catalog import NAME, ROOT, MACHINE, read

# DMI chassis types that mean "portable": laptop, notebook, sub-notebook,
# portable, convertible, detachable.
PORTABLE = {"8", "9", "10", "14", "31", "32"}


# Old preset names were also variant names. Exact user-defined names win.
RENAMED = {"desktop": "blackpearl", "laptop": "silentmary", "server": "dutchman"}


def profile_name(name, profiles):
    if name in profiles:
        return name
    return RENAMED.get(name, name)


def suggest(profiles, variant):
    """Prefer the shipped machine for this variant, then a matching custom profile."""
    preferred = profile_name(variant, profiles)
    matches = [name for name, spec in profiles.items() if spec.get("variant") == variant]
    return preferred if preferred in matches else next(iter(matches), None)


@dataclass
class Host:
    name: str
    path: Path
    profile: str
    extra: list = field(default_factory=list)
    skip: list = field(default_factory=list)

    def roots(self, modules):
        return [m for m in dict.fromkeys(modules + self.extra) if m not in self.skip]


def name(env=None):
    env = os.environ if env is None else env
    if env.get("DOTFILES_HOST"):
        return env["DOTFILES_HOST"]
    return platform.node().split(".")[0]


def load(host_name, profiles, root=ROOT):
    if not re.fullmatch(NAME, host_name or ""):
        return None
    path = root / "hosts" / f"{host_name}.toml"
    if not path.is_file():
        return None
    data = read(path, {"profile", "extra", "skip"})
    for key in ("extra", "skip"):
        value = data.get(key, [])
        if not isinstance(value, list) or not all(isinstance(m, str) and re.fullmatch(NAME, m) for m in value):
            raise ValueError(f"{path}: invalid {key}")
    profile = data.get("profile")
    if not isinstance(profile, str) or profile_name(profile, profiles) not in profiles:
        raise ValueError(f"{path}: unknown profile {data.get('profile')!r}")
    return Host(host_name, path, profile_name(profile, profiles), data.get("extra", []), data.get("skip", []))


def detect(sysfs=Path("/sys"), machine=None):
    """Best guess at a device variant and the rule that produced it."""
    chassis = sysfs / "class/dmi/id/chassis_type"
    if chassis.is_file() and chassis.read_text().strip() in PORTABLE:
        return "laptop", "DMI chassis type is portable"
    if any((sysfs / "class/power_supply").glob("BAT*")):
        return "laptop", "a battery is present"
    if (machine or MACHINE) == "aarch64":
        return "server", "CPU is aarch64"
    return "desktop", "no laptop or aarch64 signal"
