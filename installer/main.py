#!/usr/bin/env python3
import argparse
import contextlib
import functools
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import adopt
import bootstrap
import diff as drift
import initramfs
import machine
import catalog as catalog_module
import menu
import openrgb
import preferences
import progress
import restore
import signers
import sync_report
from catalog import ROOT, VARIANTS, available, catalog, read, reasons, resolve, substitute
from apply import run
from apply import (changes, deploy_home, kernel_replaced, deploy_system, start_services, detach, enable_user, guard,
                   inactive, join_groups, lock,
                   missing_groups, reload_running, reload_user_units, state_dir,
                   link_matches, missing_seeds, output, present, system_changes)


def selection_for(previous, variant):
    if previous.get("variant") == variant:
        return previous
    return previous.get("others", {}).get(variant, {})


def replay_options(saved):
    def choose(key, specs, defaults):
        return [k for k in specs if k in saved.get(key, defaults)]
    return choose


def write_selection(path, data):
    if path.is_symlink():
        raise ValueError(f"Unexpected symlink: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as stream:
        json.dump(data, stream, indent=2)
        stream.write("\n")
    os.replace(stream.name, path)


def remember(home, roots, plan, previous, profile, preferences=None):
    path = state_dir(home) / "selection.json"
    if path.is_symlink():
        raise ValueError(f"Unexpected symlink: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    others = dict(previous.get("others", {}))
    if previous and previous["variant"] != plan.variant:
        others[previous["variant"]] = {k: v for k, v in previous.items() if k != "others"}
    others.pop(plan.variant, None)
    data = {"version": 4, "variant": plan.variant, "profile": profile, "roots": roots,
            "options": plan.modules, "others": others}
    data["preferences"] = {k: v for k, v in (preferences or {}).items()
                           if k in plan.modules and set(v) != set(plan.modules[k])}
    # Compare with the file, not with previous: loading drops retired modules from previous in memory only.
    try:
        if json.loads(path.read_text()) == data:
            return
    except (OSError, ValueError):
        pass
    write_selection(path, data)


def main():
    items = catalog()
    profiles = {p.stem: read(p, {"variant", "modules", "settings"}) for p in sorted(ROOT.glob("profiles/*.toml"))}
    parser = argparse.ArgumentParser(allow_abbrev=False, description="Personal Linux dotfiles. Choose a profile or a variant on the first run.")
    parser.add_argument("modules", nargs="*", help="module names, with all default features")
    parser.add_argument("-i", "--interactive", action="store_true", help="choose optional features")
    parser.add_argument("--profile", choices=profiles, help="machine profile and its declared variant")
    parser.add_argument("--variant", choices=VARIANTS)
    parser.add_argument("--configs-only", action="store_true", help="user files and preferences only, no packages or system changes")
    parser.add_argument("--dry-run", action="store_true", help="preview without applying")
    parser.add_argument("--list", action="store_true", help="list modules, or earlier runs with --restore")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--restore", nargs="?", const="latest", metavar="RUN",
                      help="undo the home changes of an earlier run (default: the latest)")
    mode.add_argument("--sync", action="store_true", help="refresh and verify user settings, then report pending system changes")
    mode.add_argument("--unmanaged", action="store_true", help="list config in ~ and ~/.config that no module owns")
    mode.add_argument("--adopt", metavar="PATH", help="copy ~/PATH into a new module and link it back (never commits)")
    mode.add_argument("--diff", action="store_true", help="show what drifted; in a terminal, choose repo or local per item")
    mode.add_argument("--remove", action="store_true", help="detach selected home links only")
    mode.add_argument("--health", action="store_true", help="diagnose the installation without changing it")
    parser.add_argument("--json", action="store_true", help="machine-readable --health or --sync report")
    args = parser.parse_intermixed_args()
    if args.health:
        return health_command(args, items, profiles, parser)
    if args.json and not args.sync:
        parser.error("--json requires --health or --sync")
    if args.sync:
        if args.interactive or args.variant or args.profile:
            parser.error("--sync uses the saved selection and variant. Omit -i, --variant and --profile.")
        args.configs_only = True
    if args.sync and args.json:
        # Keep plan output and progress out of the machine-readable stream.
        with contextlib.redirect_stdout(sys.stderr):
            result = dispatch(args, items, profiles, parser)
        print(json.dumps(result))
        return
    return dispatch(args, items, profiles, parser)


def dispatch(args, items, profiles, parser):
    if args.restore:
        return restore_command(args, parser)
    if args.unmanaged or args.adopt:
        return adopt_command(args, parser, items)
    if args.list and (args.sync or args.diff or args.remove):
        parser.error("--list combines only with --restore")
    if args.list:
        for key, spec in items.items():
            print(f"{key:24} {spec['name']}")
        return
    if args.remove and args.interactive:
        parser.error("--remove uses its own confirmation")
    if args.remove and (args.profile or not args.modules):
        parser.error("--remove needs explicit module names")
    if args.profile and args.variant:
        parser.error("choose --profile or --variant")
    backend = bootstrap.detect()
    catalog_module.BACKEND = backend.name if backend else "none"
    inventory = None
    if backend and not args.configs_only and not args.remove:
        # Read once, on first use (quitting at the first menu touches nothing): hides modules whose
        # core packages this distro can't install, and plans the packages later.
        inventory = functools.cache(lambda: (backend.installed(), backend.index()))
        catalog_module.INSTALLABLE = lambda package, names: bootstrap.installable(backend, package, names, *inventory())
        catalog_module.PACKAGE_STATUS = lambda package, names, source=None: package_status(
            backend, package, names, source, *inventory())
    home = Path.home().resolve()
    state = state_dir(home) / "selection.json"
    previous, gone = load_selection(state, profiles, items)
    if gone and not args.dry_run:
        # Modules deleted from the repo leave the saved selection silently; nothing is uninstalled.
        write_selection(state, previous)
    config = machine.load()
    nav = menu.Navigation()
    # A run that can install asks for sudo up front, before the menu, so the kernel can be kept off
    # a text console for the whole run. Previews, diffs and user-file-only runs never need it.
    early = (sys.stdin.isatty() and os.geteuid() != 0
             and not (args.diff or args.dry_run or args.configs_only or args.sync or args.remove))
    if early:
        progress.sudo_keepalive()
    with progress.quiet_console() if early else contextlib.nullcontext():
        return nav.run(lambda: configure(args, items, profiles, parser, home, state, previous, nav, backend,
                                         inventory, config))


def saved_profile(name, profiles):
    if name in profiles:
        return name
    # A retired profile leaves the saved variant, module list and options intact.
    alias = catalog_module.LEGACY_PROFILES.get(name)
    return alias if alias in profiles else None


def load_selection(state, profiles, items):
    previous = json.loads(state.read_text()) if state.is_file() else {}
    # Older plans recorded [] for a fixed, fully enabled Waybar.
    if previous.get("version", 1) == 1 and previous.get("options", {}).get("waybar") == []:
        del previous["options"]["waybar"]
    upgrade_selection(previous)
    for entry in [previous, *previous.get("others", {}).values()]:
        if entry.get("profile"):
            entry["profile"] = saved_profile(entry["profile"], profiles)
    gone = forget_removed(previous, items)
    return previous, gone


def health_command(args, items, profiles, parser):
    import health
    if args.interactive or args.dry_run or args.list or args.configs_only:
        parser.error("--health is a read-only mode. Omit -i, --dry-run, --list and --configs-only.")
    if args.profile and (args.variant or args.modules):
        parser.error("--health accepts a profile or individual modules")
    if args.variant and not args.modules:
        parser.error("--health --variant requires module names")
    if unknown := set(args.modules) - items.keys():
        parser.error("unknown modules: " + ", ".join(sorted(unknown)))
    report = health.Report()
    backend = bootstrap.detect()
    inventory = health.machine(report, backend)
    catalog_module.BACKEND = backend.name if backend else "none"
    if inventory:
        catalog_module.INSTALLABLE = lambda pkg, names: bootstrap.installable(backend, pkg, names, *inventory)
    home = Path.home().resolve()
    try:
        previous, gone = load_selection(state_dir(home) / "selection.json", profiles, items)
        if previous and (not isinstance(previous.get("roots"), list) or previous.get("variant") not in VARIANTS):
            raise ValueError("invalid active selection")
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        report.add("system.selection", "fail", "Unreadable or invalid saved selection.",
                   "Inspect selection.json and reapply your intended selection.")
        previous, gone = {}, set()
    try:
        config = machine.load()
        profile = args.profile
        scoped = bool(args.modules)
        replay = not profile and not scoped
        saved_name = config["profile"] or previous.get("profile")
        current = saved_profile(saved_name, profiles)
        if replay and saved_name and not current:
            report.add("system.profile", "warn", "Saved profile no longer exists.",
                       "The saved variant and module choices still apply.")
        if replay and not previous.get("roots"):
            report.add("system.scope", "skip", "No active saved modules.",
                       "Pass --profile NAME or a module and --variant to inspect defaults.")
            report.attempt("services.units", health.services, catalog_module.Plan("generic"), False)
            return report.finish(args.json)
        if replay or scoped:
            if replay:
                profile = current
            variant = args.variant or previous.get("variant") or profiles.get(current, {}).get("variant")
            if not variant:
                parser.error("Choose --variant for a module check before the first installation.")
            roots = args.modules if scoped else previous["roots"]
            saved = selection_for(previous, variant).get("options", {})
            choose = replay_options(saved)
        else:
            preset = profiles[profile]
            variant = preset["variant"]
            roots = preset["modules"]
            choose = None
        if variant not in VARIANTS:
            raise ValueError("Invalid variant")
        if not scoped:
            roots = substitute(roots, lambda key: usable(items, key, variant), items)
            unavailable = [key for key in roots if not usable(items, key, variant)]
            roots = [key for key in roots if key not in unavailable]
            if unavailable:
                report.add("system.unavailable_modules", "warn" if replay else "skip",
                           "Unavailable here " + ", ".join(unavailable), "Review module requirements.")
        if not roots:
            raise ValueError("No compatible modules")
        settings_profile = profile or (current if not args.variant else None)
        plan = resolve(items, roots, variant, choose, profile=settings_profile)
        if "autosync" in plan.modules and not config["autosync"]["enabled"]:
            plan.user_services.discard("dotfiles-sync.timer")
        initramfs.add_files(plan, items, initramfs.detect(), ROOT)
        report.scope = dict(profile=profile, variant=variant, modules=list(plan.modules),
                            source="modules" if scoped else "saved" if replay else "profile")
        report.add("system.scope", "ok", f"{profile or ', '.join(roots)} ({variant}) · {len(plan.modules)} modules")
        if choose:
            stale = [f"{k}.{opt}" for k, active in plan.modules.items() for opt in saved.get(k, []) if opt not in active]
            if stale:
                report.add("system.options", "warn", "Unavailable saved options " + ", ".join(stale),
                           "Review the module features in ./install.sh.")
        health.inspect(report, plan, home, backend, inventory, scoped)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, subprocess.SubprocessError) as error:
        report.add("system.plan", "fail", f"Cannot resolve the selected modules ({error}).",
                   "Review the profile and variant with ./install.sh --dry-run.")
    return report.finish(args.json)


def adopt_command(args, parser, items):
    if args.modules or args.profile or args.interactive or args.list:
        parser.error("--unmanaged and --adopt take no modules or profiles")
    home = Path.home().resolve()
    if args.unmanaged:
        found = adopt.unmanaged(home, items)
        print(*found, sep="\n")
        return 1 if found else None
    rel = Path(args.adopt).expanduser()
    rel = rel.relative_to(home) if rel.is_absolute() else rel
    if ".." in rel.parts:
        parser.error("--adopt takes a path inside your home directory")
    reasons = adopt.refusals(home, rel, items) if (home / rel).exists() else []
    name = adopt.module_name(rel)
    print(f"Adopt ~/{rel} as modules/{name}")
    if reasons:
        raise ValueError("Refusing to adopt:\n  " + "\n  ".join(reasons))
    if args.dry_run:
        return
    held = lock(home)
    name = adopt.adopt(home, rel)
    plan = resolve(catalog(), [name], args.variant or "generic")
    deploy_home(plan, home)
    held.close()
    print(f"Linked. Review with: git status modules/{name}  (nothing was committed)")


def restore_command(args, parser):
    if args.modules or args.profile or args.variant or args.interactive:
        parser.error("--restore takes only a run name, --list and --dry-run")
    home = Path.home().resolve()
    if args.list:
        for run in restore.runs(home):
            print(restore.describe(run))
        return
    run = restore.pick(home, None if args.restore == "latest" else args.restore)
    remove, put_back, conflicts = restore.plan(home, run)
    print(f"Restore {run.name}")
    for rel in remove:
        print("  remove", rel)
    for rel, _ in put_back:
        print("  put back", rel)
    for line in conflicts:
        print("  keep (", line, ")", sep="")
    if not remove and not put_back:
        print("Nothing to restore.")
        return 1 if conflicts else None
    if args.dry_run:
        return
    if input("Restore these files? [y/N] ").strip().lower() != "y":
        raise SystemExit("Cancelled.")
    with lock(home):
        kept = restore.apply(home, run, remove, put_back)
    for rel in kept:
        print(f"  kept {rel}: it changed in the meantime")
    print("Done. The saved selection is unchanged. Run ./install.sh --diff --dry-run to compare.")
    return 1 if conflicts or kept else None


def upgrade_selection(previous):
    """Version 4 split Hyprland's looks into Appearance modules. Keep what an older run installed:
    Waybar, Mako and Qt came along with Hyprland's options, the window look and animations were part of it."""
    for entry in [previous, *previous.get("others", {}).values()]:
        if not entry or entry.get("version", 1) >= 4:
            continue
        had = entry.get("options", {})
        roots = entry.setdefault("roots", [])
        extra = [m for m in ("waybar", "mako", "qt") if m in had]
        if "hyprland" in had:
            extra += ["hypr-look", "hypr-animations"]
        roots += [m for m in extra if m not in roots]
        if "hyprland" in had:
            had["hyprland"] = [o for o in had["hyprland"] if o != "qt"]
        entry["version"] = 4


def forget_removed(previous, items):
    """Modules deleted from the repo vanish from the saved selection instead of breaking --sync/--diff."""
    gone = set()
    for entry in [previous, *previous.get("others", {}).values()]:
        if not entry:
            continue
        gone |= {m for m in entry.get("roots", []) if m not in items}
        entry["roots"] = [m for m in entry.get("roots", []) if m in items]
        for key in ("options", "preferences"):
            gone |= set(entry.get(key, {})) - items.keys()
            entry[key] = {k: v for k, v in entry.get(key, {}).items() if k in items}
    return gone


def sync_packages(items, plan, backend):
    if not backend:
        return bootstrap.Packages(set(), set(), False)
    installed = backend.installed(timeout=15)
    request = bootstrap.packages(plan, installed, backend, backend.index(cache_only=True))
    orphaned_services(items, plan, backend, request.skipped)
    return request


def orphaned_services(items, plan, backend, skipped):
    """Drop the units of modules whose packages this distro can't provide; they would never exist."""
    missing = {line.split(" ", 1)[0] for line in skipped}
    dropped = {}
    for key in plan.modules:
        item = items[key]
        names = set(item.get("packages", []))
        names |= {backend.name_for(p, plan.package_names) for p in names} - {None}
        if names & missing:
            units = (set(item.get("services", [])) | set(item.get("user_services", []))) & (
                plan.services | plan.user_services)
            if units:
                plan.services -= units
                plan.user_services -= units
                dropped[key] = units
    return dropped


def package_count(plan, request, backend, installed, index):
    """One line for the short plan; which package belongs to which module is in the menu, every name in the log."""
    new = len(request.official) + len(request.aur)
    missing = sum(not bootstrap.installable(backend, p, plan.package_names, installed, index) for p in plan.packages)
    if not new and not missing:
        return []
    parts = [f"{new} new" if new else "nothing new"] + ([f"{missing} not packaged here"] if missing else [])
    return [f"Packages ({backend.name}): " + ", ".join(parts)]


def package_status(backend, package, names, source, installed, index):
    """How one package stands on this machine, under the name this distro uses."""
    name = package if source else backend.name_for(package, names)
    if name is None:
        return package, "not packaged here"
    if name in installed:
        return name, "installed"
    if source:
        return name, f"new ({source})"
    if index is not None and name not in index:
        return name, "not packaged here"
    return name, "new"


def unit_names(units):
    """Service units by their plain name; other kinds (timers) keep the suffix that says what they are."""
    return ", ".join(sorted(u.removesuffix(".service") for u in units))


def usable(items, key, variant):
    """Whether a module and everything it needs exist for this variant, CPU and backend."""
    try:
        resolve(items, [key], variant, graph_only=True)
    except ValueError:
        return False
    return True


def configure(args, items, profiles, parser, home, state, previous, nav, backend=None, inventory=None,
              config=None):
    config = config or machine.load()
    current = saved_profile(config["profile"] or previous.get("profile"), profiles)
    profile = args.profile
    variant = args.variant
    notes = []
    scope = set(args.modules) if args.sync and args.modules else None
    replay = args.sync or (args.diff and not profile and not args.modules and not variant)
    if replay:
        if not previous:
            parser.error("No saved selection. Apply a profile or module first.")
        if scope:
            unknown = scope.difference(previous["options"])
            if unknown:
                parser.error("Not in saved selection: " + ", ".join(sorted(unknown)))
        variant = previous["variant"]
    elif not profile and not variant:
        if current:
            if not args.modules:
                profile = current
                notes.append(f"Profile: {profile} (from {machine.path()})")
            variant = profiles[current]["variant"]
        elif previous.get("variant"):
            variant = previous["variant"]
        else:
            profile, variant = nav.configuration(profiles, VARIANTS, modules=bool(args.modules))
    if profile:
        variant = profiles[profile]["variant"]
    if variant not in VARIANTS:
        parser.error("invalid profile variant")
    full_menu = not args.modules or bool(profile)
    interactive = args.interactive or (not replay and not args.diff and full_menu
                                       and (not args.dry_run or not args.profile))
    saved = selection_for(previous, variant)
    nav.scope = (profile, variant)
    nav.saved = {**saved.get("options", {}), **saved.get("preferences", {})}
    nav.preferences = {}
    initial = profiles.get(profile, {}).get("modules", [])
    # A profile is a wish list: swap in a declared stand-in (Sway for Hyprland), then drop what still can't run.
    initial = substitute(initial, lambda key: usable(items, key, variant), items)
    dropped = [m for m in initial if not usable(items, m, variant)]
    initial = [m for m in initial if m not in dropped]
    if full_menu and interactive and saved.get("profile") == profile:
        initial = saved.get("roots", initial)
    roots = previous["roots"] if replay else list(dict.fromkeys(initial + args.modules))
    # Saved picks this machine can no longer install drop out with a note; typed module names still fail loudly.
    gone = [r for r in roots if r not in args.modules and not usable(items, r, variant)]
    dropped += [r for r in gone if r not in dropped]
    roots = [r for r in roots if r not in gone]
    chooser = None
    if interactive:
        # Only modules that fully resolve here (dependencies included), so "select all" can't fail.
        labels = {k: f"{v.get('category', 'Other')} / {v['name']}" for k,v in items.items()
                  if usable(items, k, variant)}
        if set(roots) - labels.keys():
            parser.error(f"Unavailable for {variant}: {set(roots)-labels.keys()}")
        if menu.terminal():
            roots, chooser = nav.modules(items, variant, list(labels) if full_menu else roots, roots, grouped=full_menu)
        else:
            nav.graph = lambda selected: resolve(items, selected, variant, nav.saved_options, graph_only=True)
            if full_menu:
                roots = nav.select("Top-level modules", labels, roots, modules=True,
                                   manual={k for k in labels if items[k].get("opt_in")})
            nav.roots = roots
            chooser = nav.options
    if not roots and not (replay and not previous["roots"]):
        raise SystemExit("No modules selected.")
    if replay:
        chooser = replay_options(previous["options"])
    # Editing modules outside a profile keeps the machine's profile, and with it its setting values.
    machine_profile = profile or (current if not args.variant else None)
    plan = resolve(items, roots, variant, chooser, file_scope=scope, profile=machine_profile)
    if scope and scope.difference(plan.modules):
        parser.error("Requested module is no longer active in this checkout.")
    image_tool = initramfs.detect()
    feeds_image = initramfs.add_files(plan, items, image_tool, ROOT, scope=scope)
    if not args.remove:
        roots = plan.independent(roots)

    def save_selection():
        if args.dry_run or args.diff:
            return
        # Older installs get their config.toml here, including from auto-sync's own --sync.
        machine.save({**machine.load(repo=ROOT), "profile": machine_profile})
        if args.sync:
            return
        preferences = {**saved.get("preferences", {}), **plan.modules, **nav.preferences}
        if args.modules and not profile and saved:
            # Editing a module inside a profile must retain unrelated roots.
            combined = list(dict.fromkeys(saved["roots"] + roots))
            merged = resolve(items, combined, variant,
                             replay_options({**nav.saved, **plan.modules}), graph_only=True)
            remember(home, merged.independent(combined), merged, previous, machine_profile, preferences)
        else:
            remember(home, roots, plan, previous, profile, preferences)

    summary = notes + [f"Variant: {variant}"]
    # Applying in a terminal shows a short plan; the full one goes to the log. Previews and pipes get it all.
    short = sys.stdout.isatty() and not (args.dry_run or args.diff)
    brief = notes + [f"Variant: {variant}"]
    if backend is None and not args.configs_only:
        summary.append("No supported package manager found. User settings only.")
        args.configs_only = True

    def report(*parts, keep=False):
        line = " ".join(str(part) for part in parts if part)
        summary.append(line)
        if keep:
            brief.append(line)


    # Modules tied to another package manager (automatic updates for each) aren't news when they drop out.
    dropped = [m for m in dropped if "backends" not in items[m]]
    if dropped and not replay:
        report("Not available here:", ", ".join(dropped), keep=True)
    elif gone:
        report("Not available here, left out:", ", ".join(gone), keep=True)
    if args.sync:
        report("Sync:", ", ".join(sorted(scope)) if scope else "all saved user settings", keep=True)
    chosen = [k for k in plan.modules if k in roots and (not scope or k in scope)]
    automatic = len([k for k in plan.modules if k not in roots and (not scope or k in scope)])
    if args.configs_only or backend is None:
        brief.append("Modules: " + ", ".join(chosen) + (f" (+{automatic} automatic)" if automatic else ""))
    for key, selected in plan.modules.items():
        if scope and key not in scope:
            continue
        marker = "[x]" if key in roots else "[+]"
        reason = reasons(plan, key)
        report(f"  {marker} {key}", ", ".join(selected), "← " + reason if reason else "")
    # Auto-sync trusts only the keys the user put in this machine's allowed_signers. The installer creates
    # the file with an explanatory comment when it is missing and never writes a key into it.
    new_signers = "autosync" in plan.modules and not args.remove and not signers.path().exists()
    if new_signers:
        report(f"Create {signers.path()} (comments only: you add your signing keys)", keep=True)
    if "autosync" in plan.modules and not config["autosync"]["enabled"]:
        plan.user_services.discard("dotfiles-sync.timer")
        report(f"Auto-sync is off in {machine.path()}", keep=True)
    elif "autosync" in plan.modules and not args.remove and not signers.trusted():
        report(signers.hint(), keep=True)
    if args.remove:
        remaining = [k for k in previous.get("roots", []) if k not in roots]
        if remaining:
            required = resolve(items, remaining, previous["variant"], replay_options(previous["options"]))
            shared = set(roots).intersection(required.modules)
            if shared:
                raise ValueError(f"Still required by the last selection: {sorted(shared)}")
        # Dependencies shared by other applications stay installed.
        plan.links = {r: pair for r, pair in plan.links.items()
                      if pair[1].relative_to(ROOT / "modules").parts[0] in roots}
        links = [r for r,(s,_) in plan.links.items() if link_matches(guard(home,r),s)]
        print("Detach only:", *links, sep="\n  ")
        if links and not args.dry_run and input("Detach these links? [y/N] ").lower() == "y":
            held = lock(home)
            detach(plan, home)
            if previous and set(roots).intersection(previous["roots"]):
                if remaining:
                    remember(home, remaining, required, previous, previous.get("profile"), previous.get("preferences"))
                elif not state.is_symlink():
                    state.unlink()
            held.close()
        return
    todo = changes(plan, home)

    def replaced(todo):
        found = [r for r in todo if present(home/r)]
        if args.sync:
            found = [r for r in found if r not in plan.generated or not restore.managed_generated(home, r)]
        return found

    conflicts = replaced(todo)
    desktop = preferences.changes(plan.gsettings)
    request = bootstrap.Packages(set(), set(), False)
    system, services, groups, user_units = {}, set(), set(), set()
    if not args.configs_only:
        installed, index = inventory() if inventory else (backend.installed(), backend.index())
        request = bootstrap.packages(plan, installed, backend, index)
        for key, units in orphaned_services(items, plan, backend, request.skipped).items():
            report(f"Skipped services ({key} isn't installable here):", *sorted(units), keep=True)
        # Seeds join the system files only while missing; once there they are the user's, never drift.
        system = system_changes(plan) | missing_seeds(plan)
        if "openrgb" in plan.modules:
            feeds_image.add(openrgb.PROFILE.relative_to("/"))
            if openrgb.UNIT in system and openrgb.legacy_profile():
                # The migration creates the private profile itself. Never seed over it.
                system.pop(openrgb.PROFILE, None)
                report("OpenRGB: preserve the old boot profile as early-rgb if missing.",
                       "An existing profile is kept. Empty or invalid targets stop migration.", keep=True)
        services = inactive(plan.services)
        user_units = inactive(plan.user_services, user=True)
        groups = missing_groups(plan.groups)
    elif plan.links and not shutil.which("stow"):
        raise ValueError("GNU Stow is required for --configs-only")
    if args.configs_only and not args.sync:
        report("User settings only. Skipping package and system checks.", keep=True)
    for line in bootstrap.describe(request, backend):
        # Build steps (the AUR helper) stay visible; package lists show per module instead.
        report(*line, keep=line[0].startswith("Build"))
    if backend is not None and not args.configs_only:
        brief.extend(package_count(plan, request, backend, installed, index))
    for (schema, key), value in desktop.items():
        report("User setting:", schema, key, "→", value)
    # The short plan names what changes; replacements, backups and reloads are in the full plan (and the log).
    report(f"User files: {len(todo)}")
    if desktop:
        brief.append(f"Desktop settings: {len(desktop)}")
    if todo:
        brief.append(f"User files: {len(todo)}")
    if system:
        brief.append(f"System files: {len(system)}")
    for rel in todo:
        report("  backup + replace" if rel in conflicts else "  create", rel)
    report("System files:", *system)
    if services:
        report("System services:", unit_names(services), keep=True)
    if user_units:
        report("User services:", unit_names(user_units), keep=True)
    if groups:
        report("Groups:", ", ".join(sorted(groups)), keep=True)
    if system and plan.reload:
        report("Reload if running:", *sorted(plan.reload))
    owed = initramfs.owed(state_dir(home))
    rebuild = image_tool and not args.configs_only and bool(feeds_image) and (
        owed.exists() or any(dest.relative_to("/") in feeds_image for dest in system))
    if feeds_image and not args.configs_only:
        driver, vendor = initramfs.smbus_driver()
        report(f"Initramfs: {image_tool.name if image_tool else 'no supported tool found'};"
               f" SMBus driver {driver or 'none'} ({vendor})", keep=True)
        if rebuild:
            report("Rebuild initramfs:", " ".join(image_tool.rebuild), keep=True)
        report("Early RGB stays opt-in: kernel command line and preset are yours to change. See docs/install.md#hardware-notes.", keep=True)
    packages_pending = request.pending
    pending = bool(packages_pending or system or services or todo or desktop or groups or user_units or new_signers or rebuild)
    if short:
        # Clear what a menu left below the cursor (consoles without an alternate screen keep it).
        print("\x1b[J", end="")
        print(*brief, sep="\n")
    else:
        print(*summary, sep="\n")

    def finish_sync():
        result = sync_report.result(plan, home, todo, desktop, conflicts, args.dry_run,
                                    lambda: sync_packages(items, plan, backend))
        if args.json:
            return result
        sync_report.display(result)

    if not pending:
        if args.sync:
            print("User settings: Already up to date.")
            save_selection()
            if not args.dry_run:
                reload_user_units(plan, home)
            return finish_sync()
        if interactive and not args.dry_run and not args.diff and not menu.confirm(bool(nav.index)):
            raise SystemExit("Cancelled.")
        save_selection()
        if not args.dry_run and not args.diff:
            reload_user_units(plan, home)
        print("Already up to date.")
        return
    if args.diff:
        ask = drift.prompt if not args.dry_run and sys.stdin.isatty() and sys.stdout.isatty() else None
        reloads = {dest: items[src.relative_to(ROOT / "modules").parts[0]].get("reload", ())
                   for dest, src in system.items()}
        held = lock(home) if ask else contextlib.nullcontext()
        with held:
            left = drift.run(plan, home, system, ask, image_tool=image_tool, feeds_image=feeds_image, reloads=reloads)
        return left or int(bool(packages_pending or services or groups or user_units or desktop
                                or owed.exists() and rebuild))
    if args.dry_run:
        return finish_sync() if args.sync else None
    if os.geteuid() == 0:
        raise ValueError("Run as your regular user")
    if args.sync and conflicts and (args.json or os.environ.get("DOTFILES_AUTO_SYNC") == "1"):
        raise ValueError("Local changes require interactive --sync: " + ", ".join(map(str, conflicts)))
    if interactive or conflicts or system or services or packages_pending or groups or user_units or rebuild:
        if not menu.confirm(bool(nav.index)):
            raise SystemExit("Cancelled.")
    held = lock(home)
    # The plan may have been on screen for a while. Replace only what it named.
    if new := set(replaced(changes(plan, home))).difference(conflicts):
        raise ValueError("Changed since the plan was made, so nothing was done: " + ", ".join(sorted(map(str, new))))
    if new_signers:
        signers.create()
    reporter = progress.configure(state_dir(home), summary)
    with tempfile.TemporaryDirectory(prefix="dotfiles-helper-") as tmp:
        # Every question comes before the first step, so a run never stops halfway.
        helper = bootstrap.review_helper(Path(tmp)) if request.helper else None
        root = packages_pending or system or services or groups or rebuild
        if sys.stdin.isatty() and root:
            progress.sudo_keepalive()
        started = time.monotonic()
        try:
            with progress.hold_keys(), progress.quiet_console() if root else contextlib.nullcontext():
                apply_steps(plan, home, request, backend, desktop, system, services, rebuild and image_tool,
                            user_units, groups, reporter, helper)
        except BaseException as error:
            reporter.finish(error or type(error).__name__)
            raise
        reporter.finish()
    if services and inactive(services):
        if not kernel_replaced():
            raise ValueError("Check systemd service status")
        print("The kernel was upgraded: reboot to start", ", ".join(sorted(inactive(services))),
              "then run ./install.sh --health")
    save_selection()
    reload_user_units(plan, home)
    held.close()
    print(f"Full log: {reporter.log_path}")
    if args.sync:
        return finish_sync()
    print(f"Done ({progress.elapsed(time.monotonic() - started)})")


def apply_steps(plan, home, request, backend, desktop, system, services, image_tool,
                user_units, groups, reporter, helper=None):
    """The apply phase, one titled step each, shown as progress lines."""
    if request.official:
        with reporter.stage("Packages") as step:
            step.count(0, len(request.official))
            backend.install(request.official)
            step.done = max(step.done, step.total or 0)
    if request.helper:
        with reporter.stage("AUR helper"):
            bootstrap.build_helper(helper)
    if request.aur:
        with reporter.stage("AUR packages") as step:
            step.count(0, len(request.aur))
            bootstrap.install_aur(request.aur)
            step.done = step.total
    if desktop:
        with reporter.stage("Desktop settings") as step:
            preferences.apply(desktop)
            step.count(len(desktop), len(desktop))
    if changes(plan, home):
        with reporter.stage("User files") as step:
            count = len(changes(plan, home))
            deploy_home(plan, home)
            step.count(count, count)
    owed = initramfs.owed(state_dir(home))
    if image_tool:
        owed.touch()
    if system:
        with reporter.stage("System files") as step:
            deploy_system(system)
            # Running services pick up their new /etc files here; stopped ones read them when they start.
            if plan.reload:
                reload_running(plan.reload)
            step.count(len(system), len(system))
    if image_tool:
        with reporter.stage("Boot image"):
            run(*image_tool.rebuild, parse=progress.parse_lines)
        owed.unlink()
    if services:
        with reporter.stage("System services") as step:
            start_services(services)
            step.detail = unit_names(services)
    if user_units:
        with reporter.stage("User services") as step:
            enable_user(user_units)
            step.detail = unit_names(user_units)
    if groups:
        with reporter.stage("Groups") as step:
            join_groups(groups)
            step.detail = ", ".join(sorted(groups))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (KeyboardInterrupt, EOFError):
        sys.exit("Cancelled.")
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(f"Error: {error}")
