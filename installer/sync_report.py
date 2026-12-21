"""Verification and the shared manual/automatic sync report."""
import json

import preferences
from apply import changes, inactive, missing_groups, missing_seeds, system_changes


def verify(plan, home):
    files = changes(plan, home)
    settings = preferences.changes(plan.gsettings)
    if files or settings:
        drift = [str(path) for path in files] + [f"{s}.{k}" for s, k in settings]
        raise ValueError("Sync verification failed for " + ", ".join(sorted(drift)))


def manual_actions(plan, packages):
    # This path only observes. In particular, never probe private seeds with sudo.
    files = system_changes(plan) | missing_seeds(plan, allow_sudo=False)
    groups = {
        "packages": packages.official,
        "aur": packages.aur,
        "system_files": files,
        "system_services": inactive(plan.services),
        "user_services": inactive(plan.user_services, user=True),
        "groups": missing_groups(plan.groups),
    }
    return {name: sorted(map(str, values)) for name, values in groups.items() if values}


def describe(pending):
    return [f"{key.replace('_', ' ')}: {', '.join(values)}" for key, values in pending.items()]


def read_pending(text):
    """Only acknowledge a completed sync. Bad output must leave the retry marker intact."""
    data = json.loads(text)
    if not isinstance(data, dict) or data.get("schema_version") != 1:
        raise ValueError("Unknown sync report format")
    pending = data.get("pending")
    if (not isinstance(pending, dict) or data.get("status") != ("pending" if pending else "ok")
            or any(not isinstance(values, list) or not values or not all(isinstance(v, str) for v in values)
                   for values in pending.values())):
        raise ValueError("Invalid sync report")
    return pending


def result(plan, home, todo, desktop, conflicts, preview, package_query):
    if not preview:
        verify(plan, home)
    packages = package_query()
    pending = manual_actions(plan, packages)
    return {
        "schema_version": 1,
        "status": "preview" if preview else "pending" if pending else "ok",
        "files": sorted(map(str, todo)),
        "settings": sorted(f"{s}.{k}" for s, k in desktop),
        "conflicts": sorted(map(str, conflicts)),
        "pending": pending,
        "skipped_packages": sorted(packages.skipped),
    }


def display(report):
    if report["status"] != "preview":
        print("User settings verified.")
    if report["pending"]:
        print("Manual installation needed")
        for line in describe(report["pending"]):
            print("  " + line)
        print("Review ./install.sh --diff --dry-run before applying changes.")
    if report["skipped_packages"]:
        print("Unavailable packages:", ", ".join(report["skipped_packages"]))
