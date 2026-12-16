"""String-valued desktop settings. Keep all writes in the user's session."""
import os
import shutil
import subprocess

from apply import run


def changes(settings):
    if not settings:
        return {}
    if not shutil.which("gsettings"):
        return dict(settings)
    pending = {}
    for (schema, key), value in settings.items():
        current = subprocess.run(["gsettings", "get", schema, key], text=True, capture_output=True)
        if current.returncode or current.stdout.strip() != repr(value):
            pending[schema, key] = value
    return pending


def apply(settings):
    if not settings:
        return
    needs_bus = not os.environ.get("DBUS_SESSION_BUS_ADDRESS") and os.environ.get("GSETTINGS_BACKEND", "dconf") == "dconf"
    prefix = ["dbus-run-session", "--"] if needs_bus else []
    try:
        for (schema, key), value in settings.items():
            run(*prefix, "gsettings", "set", schema, key, value)
        if changes(settings):
            raise ValueError("Changes did not persist")
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        raise ValueError("Cannot save desktop preferences. Run ./install.sh gtk to install "
                         "the prerequisites and retry in your user session.") from exc
