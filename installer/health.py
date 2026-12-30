"""Read-only, noninteractive diagnostics. Never invoke the installer or fetch updates."""
import grp
import json
import os
from pathlib import Path
import platform
import tempfile
import shutil
import subprocess

import autosync
import bootstrap
import health_boot
import machine as machine_config
import preferences
import signers
from apply import guard, link_matches, missing_groups, system_mode
from catalog import ROOT

RECOVERABLE = (OSError, ValueError, RuntimeError, subprocess.SubprocessError)


class Report:
    def __init__(self):
        self.checks = []
        self.scope = {}

    def add(self, key, status, message, fix=None):
        self.checks.append(dict(id=key, status=status, message=message, fix=fix))

    def test(self, key, ok, good, bad, fix, severity="fail"):
        self.add(key, "ok" if ok else severity, good if ok else bad, None if ok else fix)

    def attempt(self, key, fn, *args):
        try:
            fn(self, *args)
        except RECOVERABLE as error:
            self.add(key, "warn", f"Could not inspect {key} ({type(error).__name__})",
                     "Check access and the required tools, then retry in your login session.")

    def finish(self, as_json):
        statuses = ("ok", "skip", "warn", "fail")
        counts = {s: sum(c["status"] == s for c in self.checks) for s in statuses}
        status = "fail" if counts["fail"] else "warn" if counts["warn"] else "ok"
        if as_json:
            print(json.dumps(dict(schema_version=1, status=status, scope=self.scope,
                                  counts=counts, checks=self.checks), indent=2))
        else:
            group = None
            for check in self.checks:
                section, _, label = check["id"].partition(".")
                if section != group:
                    print(f"\n{section.title()}")
                    group = section
                print(f"  [{check['status'].upper()}] {label}  {check['message']}")
                if check["fix"]:
                    print("        " + check["fix"])
            print("\n" + ", ".join(f"{n} {s}" for s, n in counts.items()))
        return int(status == "fail")


def query(*args, timeout=6, env=None):
    """Return None for a missing tool, timeout or unsuccessful probe. Never forward raw logs."""
    try:
        proc = subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                              errors="replace", timeout=timeout, env={**os.environ, "LC_ALL": "C",
                              "GIT_OPTIONAL_LOCKS": "0", "GIT_NO_LAZY_FETCH": "1", **(env or {})})
    except (OSError, subprocess.TimeoutExpired):
        return None
    return proc.stdout.strip() if proc.returncode == 0 else None


def machine(report, backend):
    try:
        distro = platform.freedesktop_os_release()["PRETTY_NAME"]
    except (OSError, KeyError):
        distro = platform.system()
    report.add("system.platform", "ok", f"{distro} · {platform.machine()} · {platform.release()}")
    if not backend:
        report.add("system.packages", "skip", "No supported package manager detected.")
        return None
    try:
        installed = backend.installed(timeout=15)
        index = backend.index(cache_only=True)
    except (OSError, subprocess.SubprocessError):
        report.add("system.packages", "warn", f"Cannot query {backend.name}.",
                   "Check the local package database and executable.")
        return None
    report.test("system.packages", index is not None, f"{backend.name} · {len(installed)} installed",
                f"{backend.name} · no local package index", "Refresh the package cache separately.", "warn")
    return installed, index


def files(report, plan, home):
    for kind, entries in (("links", plan.links), ("generated", plan.generated), ("system", plan.system)):
        if not entries:
            continue
        drift, unreadable = [], []
        for rel, expected in entries.items():
            try:
                path = guard(Path("/") if kind == "system" else home, rel)
                if kind == "links":
                    matches = link_matches(path, expected[0]) and path.is_file()
                else:
                    value = expected.encode() if kind == "generated" else expected.read_bytes()
                    matches = not path.is_symlink() and path.is_file() and path.read_bytes() == value
                    if kind == "system" and matches:
                        matches = path.stat().st_mode & 0o777 == system_mode(expected)
                if not matches:
                    drift.append(str(rel))
            except PermissionError:
                unreadable.append(str(rel))
            except (OSError, RuntimeError, ValueError):
                drift.append(str(rel))
        key = "configuration." + kind
        if unreadable:
            report.add(key + ".access", "skip", "Cannot read " + ", ".join(sorted(unreadable)),
                       "Check file permissions separately.")
        checked = len(entries) - len(unreadable)
        if checked:
            report.test(key, not drift, f"{checked} match", "Missing or changed " + ", ".join(sorted(drift)),
                        "Review ./install.sh --diff --dry-run and back up local edits before applying changes.",
                        "warn" if kind == "system" else "fail")
    if plan.gsettings:
        pending = preferences.changes(plan.gsettings)
        report.test("configuration.desktop", not pending, "Desktop preferences match.",
                    f"{len(pending)} preferences differ or are unavailable.",
                    "Check gsettings and your desktop session.", "warn")


def services(report, plan, scoped):
    for user, units in ((False, plan.services), (True, plan.user_services)):
        if scoped and not units:
            continue
        key = "services.user" if user else "services.system"
        cmd = ["systemctl", *(["--user"] if user else []), "--no-pager"]
        failed = query(*cmd, "--failed", "--no-legend", "--plain", "list-units")
        if failed is None:
            report.add(key, "skip", "Cannot reach systemd.", "Check the system or user session bus.")
            continue
        if not scoped:
            names = [line.split()[0] for line in failed.splitlines() if line.strip()]
            report.test(key, not names, "No failed units.", "Failed units " + ", ".join(names),
                        "Inspect the affected units with systemctl status and journalctl.", "warn")
        for unit in sorted(units):
            # is-enabled can report "alias" even when its target is disabled.
            enabled = query(*cmd, "show", "--property=UnitFileState", "--value", unit)
            active = query(*cmd, "is-active", unit)
            report.test(key + "." + unit, enabled in ("enabled", "enabled-runtime") and active == "active",
                        "Enabled and active.", "Missing, disabled or inactive.",
                        f"Inspect systemctl {'--user ' if user else ''}status {unit}.")
    if plan.groups:
        absent = missing_groups(plan.groups)
        gids = {*os.getgroups(), os.getgid()}
        pending = {name for name in plan.groups - absent if grp.getgrnam(name).gr_gid not in gids}
        report.test("services.groups", not (absent or pending), "Required groups active.",
                    "Missing session groups " + ", ".join(sorted(absent | pending)),
                    "Review group membership and log out and back in after changes.")


def automation(report, home):
    entry = home / "dotfiles/installer/autosync.py"
    report.test("automation.entry", entry.is_file() and entry.resolve() == Path(autosync.__file__).resolve()
                and os.access(home / "dotfiles/install.sh", os.X_OK), "Timer points to this checkout.",
                "The timer cannot run this checkout.", "Check the ~/dotfiles path and install.sh permissions.")
    config = machine_config.load()["autosync"]
    if not config["enabled"]:
        report.add("automation.enabled", "skip", f"Auto-sync is off in {machine_config.path()}.",
                   "Set enabled = true under [autosync] to turn it on.")
        return
    trusted = signers.path()
    if not signers.trusted(trusted):
        report.add("automation.signers", "warn", "Auto-sync cannot apply updates.", signers.hint(trusted))
        return
    if not (ROOT / ".git").exists():
        report.add("automation.git", "skip", "No Git metadata in this copy.",
                   "Use a Git checkout to enable signed updates.")
        return
    def git(*args):
        return query("git", "-C", str(ROOT), *args)
    head = git("rev-parse", "HEAD")
    if not head:
        report.add("automation.git", "warn", "Cannot read HEAD.", "Check git status in this checkout.")
        return
    report.test("automation.signature", autosync.verify(head), "HEAD matches a trusted signer.",
                "HEAD is not signed by a key in the local signer list.",
                f"Review git log --show-signature and {trusted}.")
    dirty = git("status", "--porcelain")
    report.test("automation.worktree", dirty == "", "Clean checkout.", "Local changes or unreadable status.",
                "Review git status before auto-sync.", "warn")
    marker = git("rev-parse", "--git-path", "dotfiles-sync-pending")
    if marker and (ROOT / marker).is_file():
        report.add("automation.retry", "warn", "An interrupted sync left a pending update.",
                   "Review journalctl --user -u dotfiles-sync.service before the next retry.")
    upstream = git("rev-parse", "--verify", f"refs/remotes/{config['remote']}/{config['branch']}")
    if upstream and (lost := autosync.rewritten(config, upstream)):
        report.add("automation.history", "fail", f"The remote branch was rewritten and lost {lost[:12]}.",
                   "Check who pushed it before you move this checkout to the new history by hand.")
    counts = git("rev-list", "--left-right", "--count", f"HEAD...refs/remotes/{config['remote']}/{config['branch']}")
    if counts is None:
        report.add("automation.upstream", "warn", "No readable upstream.", "Check git branch -vv.")
        return
    ahead, behind = map(int, counts.split())
    report.test("automation.upstream", not (ahead or behind), "Matches the last fetched upstream.",
                f"{ahead} ahead, {behind} behind the last fetched upstream.",
                "Review git status and the auto-sync journal.", "warn")
    if behind:
        report.test("automation.update", autosync.verify(f"refs/remotes/{config['remote']}/{config['branch']}"), "Upstream signature verified.",
                    "Upstream tip failed signature verification.", "Review the incoming commit and trusted signers.")


def inspect(report, plan, home, backend, inventory, scoped):
    if inventory:
        installed, index = inventory
        packages = bootstrap.packages(plan, installed, backend, index)
        missing = packages.official | packages.aur
        report.test("system.required", not missing, "Requested packages installed.",
                    "Missing packages " + ", ".join(sorted(missing)),
                    "Preview the selected modules with ./install.sh --dry-run.", "fail" if index else "warn")
        if packages.skipped:
            report.add("system.unavailable", "skip", ", ".join(sorted(packages.skipped)))
    report.attempt("configuration.files", files, plan, home)
    report.attempt("services.units", services, plan, scoped)
    if {"hyprland", "sway", "waybar"} & plan.modules.keys():
        report.attempt("desktop.session", desktop, plan)
    report.attempt("development.tools", development, plan)
    if "openrgb" in plan.modules:
        report.attempt("boot.openrgb", health_boot.inspect, query)
    if "hibernate" in plan.modules:
        report.attempt("boot.hibernate", hibernation)
    if "autosync" in plan.modules:
        report.attempt("automation.git", automation, home)


def hibernation(report):
    """The module's own checks: encrypted swap, and a boot that can load the image."""
    proc = subprocess.run(["/etc/dotfiles/hibernate", "--check"], stdin=subprocess.DEVNULL, capture_output=True,
                          text=True, timeout=60)
    # The last line only says that it refused.
    report.test("boot.hibernate", proc.returncode == 0, "Ready to hibernate.",
                " ".join(proc.stderr.splitlines()[:-1]) or "The check failed.", "See docs/hibernate.md.", "warn")


def desktop(report, plan):
    if os.environ.get("SWAYSOCK") and "sway" in plan.modules:
        return sway(report, plan)
    hypr = plan.modules.get("hyprland", [])
    if not os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
        report.add("desktop.session", "skip", "No Hyprland or Sway session.",
                   "Retry from a terminal inside Hyprland or Sway.")
        return
    if "hyprland" in plan.modules:
        errors = query("hyprctl", "configerrors")
        report.test("desktop.hyprland", errors == "", "No configuration errors.",
                    "Hyprland reported errors or did not respond.", "Run hyprctl configerrors.")
        monitors = json.loads(query("hyprctl", "-j", "monitors") or "[]")
        active = [m for m in monitors if not m.get("disabled")]
        outputs = [m.get("output", "") for m in plan.values.get("hyprland", {}).get("monitors", [])]
        expected = [o.removeprefix("desc:") for o in outputs if o.startswith("desc:")]
        missing = set(expected) - {m.get("description") for m in active}
        report.test("desktop.monitors", bool(active) and not missing, f"{len(active)} active.",
                    f"{len(active)} active, {len(missing)} configured displays missing.",
                    "Compare hyprctl monitors with the monitors setting of your profile.", "warn")
        units = ["xdg-desktop-portal", "xdg-desktop-portal-hyprland"]
        if "media" in hypr:
            units += ["pipewire", "pipewire-pulse", "wireplumber"]
        for unit in units:
            report.test("desktop." + unit, query("systemctl", "--user", "is-active", unit + ".service") == "active",
                        "Running.", "Inactive or unavailable in this session.",
                        f"Inspect systemctl --user status {unit}. Some services start on demand.", "warn")
    waybar(report, plan, hypr)


def sway(report, plan):
    options = plan.modules["sway"]
    report.test("desktop.sway", bool(query("swaymsg", "-t", "get_version")), "Sway answers on its socket.",
                "Sway did not respond.", "Check swaymsg -t get_version and Sway's log.")
    outputs = json.loads(query("swaymsg", "-r", "-t", "get_outputs") or "[]")
    active = [o for o in outputs if o.get("active")]
    names = {" ".join(filter(None, (o.get("make"), o.get("model"), o.get("serial")))) for o in active}
    wanted = [m.get("output", "") for m in plan.values.get("sway", {}).get("monitors", [])]
    missing = {o.removeprefix("desc:") for o in wanted if o.startswith("desc:")} - names
    report.test("desktop.monitors", bool(active) and not missing, f"{len(active)} active.",
                f"{len(active)} active, {len(missing)} configured displays missing.",
                "Compare swaymsg -t get_outputs with the monitors setting of your profile.", "warn")
    units = ["xdg-desktop-portal", "xdg-desktop-portal-wlr"]
    if "media" in options:
        units += ["pipewire", "pipewire-pulse", "wireplumber"]
    for unit in units:
        report.test("desktop." + unit, query("systemctl", "--user", "is-active", unit + ".service") == "active",
                    "Running.", "Inactive or unavailable in this session.",
                    f"Inspect systemctl --user status {unit}. Some services start on demand.", "warn")
    waybar(report, plan, options)


def waybar(report, plan, options):
    if "bar" in options or "waybar" in plan.modules:
        report.test("desktop.waybar", bool(query("pgrep", "-u", str(os.getuid()), "-x", "waybar")),
                    "Running.", "No Waybar process detected.", "Check Waybar startup and configuration.", "warn")


def development(report, plan):
    commands = {"clang": ["clang"], "node": ["node", "npm"], "python": ["python3", "uv"],
                "latex": ["pdflatex"], "cuda": ["nvcc"]}
    needed = {exe for mod in plan.modules for exe in commands.get(mod, [])}
    if "pnpm" in plan.modules.get("node", []):
        needed.add("pnpm")
    if "nvim" in plan.modules and not plan.values.get("nvim", {}).get("minimal"):
        # Probe the exact API without loading user configuration, plugins or ShaDa.
        with tempfile.TemporaryDirectory() as tmp:
            result = query("nvim", "--headless", "-u", "NONE", "-i", "NONE", "-n",
                           "-c", "lua io.write(vim.pack and type(vim.pack.add) or 'missing')", "-c", "qa!",
                           env={"HOME": tmp, **{k: tmp for k in ("XDG_CONFIG_HOME", "XDG_DATA_HOME",
                                                                "XDG_STATE_HOME", "XDG_CACHE_HOME")}})
        report.test("development.nvim", result == "function", "Neovim supports vim.pack.add.",
                    "Neovim missing or vim.pack.add unavailable.",
                    "Check nvim --version and use a build with native vim.pack support.")
        lsps = {"python": ["pyright-langserver"], "typescript": ["typescript-language-server", "tsc", "npm"],
                "cpp": ["clangd", "clang-format"], "arduino": ["arduino-cli", "arduino-language-server", "clangd"],
                "clipboard": ["wl-copy", "wl-paste"]}
        for option in plan.modules["nvim"]:
            needed.update(lsps.get(option, []))
    if needed:
        missing = sorted(exe for exe in needed if not shutil.which(exe))
        report.test("development.commands", not missing, f"{len(needed)} commands on PATH.",
                    "Missing " + ", ".join(missing), "Review enabled features, tool packages and PATH.", "warn")
