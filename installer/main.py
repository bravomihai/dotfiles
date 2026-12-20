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
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import adopt
import bootstrap
import diff as drift
import hosts
import initramfs
import catalog as catalog_module
import menu
import preferences
import progress
import restore
from catalog import ROOT, VARIANTS, available, catalog, read, reasons, resolve
from apply import run
from apply import (changes, deploy_home, kernel_replaced, deploy_system, detach, enable_user, guard, inactive, join_groups,
                   missing_groups, reload_running, state_dir, unmet,
                   link_matches, output, present, system_changes)


def selection_for(previous, variant):
    if previous.get("variant") == variant:
        return previous
    return previous.get("others", {}).get(variant, {})


def replay_options(saved):
    def choose(key, specs, defaults):
        return [k for k in specs if k in saved.get(key, defaults)]
    return choose


def remember(home, roots, plan, previous, profile, preferences=None):
    path = state_dir(home) / "selection.json"
    if path.is_symlink():
        raise ValueError(f"Unexpected symlink: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    others = dict(previous.get("others", {}))
    if previous and previous["variant"] != plan.variant:
        others[previous["variant"]] = {k: v for k, v in previous.items() if k != "others"}
    others.pop(plan.variant, None)
    data = {"version": 3, "variant": plan.variant, "profile": profile, "roots": roots,
            "options": plan.modules, "others": others}
    data["preferences"] = {k: v for k, v in (preferences or {}).items()
                           if k in plan.modules and set(v) != set(plan.modules[k])}
    if data == previous:
        return
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as stream:
        json.dump(data, stream, indent=2)
        stream.write("\n")
    os.replace(stream.name, path)


def main():
    items = catalog()
    profiles = {p.stem: read(p, {"variant", "modules"}) for p in sorted(ROOT.glob("profiles/*.toml"))}
    parser = argparse.ArgumentParser(allow_abbrev=False, description="Personal Linux dotfiles. No arguments opens the profile menu.")
    parser.add_argument("modules", nargs="*", help="module names, with all default features")
    parser.add_argument("-i", "--interactive", action="store_true", help="choose optional features")
    parser.add_argument("--profile", choices=profiles, help="interactive installation preset")
    parser.add_argument("--variant", choices=VARIANTS)
    parser.add_argument("--configs-only", action="store_true", help="user files and preferences only, no packages or system changes")
    parser.add_argument("--dry-run", action="store_true", help="preview without applying")
    parser.add_argument("--list", action="store_true", help="list modules, or earlier runs with --restore")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--restore", nargs="?", const="latest", metavar="RUN",
                      help="undo the home changes of an earlier run (default: the latest)")
    mode.add_argument("--sync", action="store_true", help="refresh user files and preferences for saved modules")
    mode.add_argument("--check", action="store_true", help="report drift (exit 1 for differences)")
    mode.add_argument("--unmanaged", action="store_true", help="list config in ~ and ~/.config that no module owns")
    mode.add_argument("--adopt", metavar="PATH", help="copy ~/PATH into a new module and link it back (never commits)")
    mode.add_argument("--diff", action="store_true", help="show what drifted; in a terminal, choose repo or local per item")
    mode.add_argument("--remove", action="store_true", help="detach selected home links only")
    args = parser.parse_intermixed_args()
    if args.sync:
        if args.interactive or args.variant or args.profile:
            parser.error("--sync uses the saved selection and variant. Omit -i, --variant and --profile.")
        args.configs_only = True
    if args.restore:
        return restore_command(args, parser)
    if args.unmanaged or args.adopt:
        return adopt_command(args, parser, items)
    # --diff inspects exactly like --check, then shows and resolves the details.
    args.check = args.check or args.diff
    if args.list and (args.sync or args.check or args.remove):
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
    host = hosts.load(hosts.name(), profiles)
    backend = bootstrap.detect()
    catalog_module.BACKEND = backend.name if backend else "none"
    inventory = None
    if backend and not args.configs_only and not args.remove:
        # Read once, on first use (quitting at the first menu touches nothing): hides modules whose
        # core packages this distro can't install, and plans the packages later.
        inventory = functools.cache(lambda: (backend.installed(), backend.index()))
        catalog_module.INSTALLABLE = lambda package, names: bootstrap.installable(backend, package, names, *inventory())
    home = Path.home().resolve()
    state = state_dir(home) / "selection.json"
    previous = json.loads(state.read_text()) if state.is_file() else {}
    # Older plans recorded [] for a fixed, fully enabled Waybar.
    if previous.get("version", 1) == 1 and previous.get("options", {}).get("waybar") == []:
        del previous["options"]["waybar"]
    gone = forget_removed(previous, items)
    if gone:
        print("No longer in this checkout, dropped from the saved selection:", ", ".join(sorted(gone)))
    nav = menu.Navigation()
    return nav.run(lambda: configure(args, items, profiles, parser, home, state, previous, nav, backend, host,
                                         inventory))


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
    name = adopt.adopt(home, rel)
    plan = resolve(catalog(), [name], args.variant or "generic")
    deploy_home(plan, home)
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
    restore.apply(home, run, remove, put_back)
    print("Done. The saved selection is unchanged; run --check to compare.")
    return 1 if conflicts else None


def forget_removed(previous, items):
    """Modules deleted from the repo vanish from the saved selection instead of breaking --sync/--check."""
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


def extra_packages(home, env=None):
    """Your own extra packages from ~/.config/dotfiles/extra-packages.txt (see bootstrap.parse_extra)."""
    env = os.environ if env is None else env
    path = Path(env.get("XDG_CONFIG_HOME") or home / ".config") / "dotfiles/extra-packages.txt"
    plain, extra = bootstrap.parse_extra(path.read_text(), path) if path.is_file() else (set(), {})
    return path, plain, extra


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


def module_view(plan, request, backend, installed, index, limit=3):
    """The plan as you picked it: one line per module, packages capped at `limit`.

    ✓ installs everything new it needs; ◐ works, but some extras aren't
    packaged here; modules with nothing new share one line.
    """
    new, missing = {}, {}
    for package, owner in plan.owners.items():
        extra = next(((b, src) for (b, src), names in plan.extra.items() if package in names), None)
        if extra:
            if extra[0] != backend.name:
                missing.setdefault(owner, []).append(package)
            elif package in request.aur:
                new.setdefault(owner, []).append(package)
            continue
        if not bootstrap.installable(backend, package, plan.package_names, installed, index):
            missing.setdefault(owner, []).append(package)
        elif (name := backend.name_for(package, plan.package_names)) in request.official:
            new.setdefault(owner, []).append(name)

    def names(values):
        values = sorted(set(values))
        return ", ".join(values[:limit]) + (f" +{len(values) - limit}" if len(values) > limit else "")

    width = max(map(len, plan.modules), default=0)
    lines, ready = [], []
    for key in plan.modules:
        if key not in new and key not in missing:
            ready.append(key)
            continue
        mark = progress.GLYPHS["part"] if key in missing else progress.GLYPHS["done"]
        parts = [names(new[key])] if key in new else ["nothing new"]
        if key in missing:
            parts.append("not packaged here: " + names(missing[key]))
        lines.append(f"  {mark} {key:<{width}}  " + " · ".join(parts))
    for owner in set(new) - set(plan.modules):
        lines.append(f"  {progress.GLYPHS['done']} {owner:<{width}}  {names(new[owner])}")
    header = [f"Installing with {backend.name}:"] if lines else []
    if ready:
        lines.append(f"  {progress.GLYPHS['rest']} already set up or config only: " + ", ".join(ready))
    return header + lines


def usable(items, key, variant):
    """Whether a module and everything it needs exist for this variant, CPU and backend."""
    try:
        resolve(items, [key], variant, graph_only=True)
    except ValueError:
        return False
    return True


def configure(args, items, profiles, parser, home, state, previous, nav, backend=None, host=None, inventory=None):
    profile = args.profile
    notes = []
    scope = set(args.modules) if args.sync and args.modules else None
    replay = args.sync or (args.check and not profile and not args.modules)
    if replay:
        if not previous:
            parser.error("No saved selection. Apply a profile or module first.")
        if scope:
            unknown = scope.difference(previous["options"])
            if unknown:
                parser.error("Not in saved selection: " + ", ".join(sorted(unknown)))
    if not replay and not profile and not args.modules and host:
        profile = host.profile
        notes.append(f"Profile: {profile} (from hosts/{host.path.name})")
    if not replay and not profile and not args.modules:
        if args.check:
            parser.error("specify modules or --profile for noninteractive inspection")
        last = previous.get("profile") or previous.get("variant")
        if last not in profiles:
            # A guess only preselects; it never applies on its own.
            last, rule = hosts.detect()
            print(f"Suggested profile: {last} ({rule})")
        profile = nav.select(
            "Profile", {name: name for name in profiles}, [last] if last in profiles else [], single=True)[0]
    if host and host.profile != (previous.get("profile") if replay else profile):
        host = None
    nav.scope = profile
    preset = profiles.get(profile, {})
    variant = preset.get("variant", args.variant or previous.get("variant", "generic"))
    if variant not in VARIANTS:
        parser.error("invalid profile variant")
    interactive = args.interactive or (profile and not args.check and (not args.dry_run or not args.profile))
    saved = selection_for(previous, variant)
    nav.saved = {**saved.get("options", {}), **saved.get("preferences", {})}
    nav.preferences = {}
    initial = preset.get("modules", [])
    if host and not replay:
        initial = host.roots(initial)
    # A profile is a wish list: drop what this machine can't run instead of failing.
    dropped = [m for m in initial if not usable(items, m, variant)]
    initial = [m for m in initial if m not in dropped]
    if profile and interactive and saved.get("profile", profile) == profile:
        initial = saved.get("roots", initial)
    roots = previous["roots"] if replay else list(dict.fromkeys(initial + args.modules))
    # Modules that need a hand-made home file first (an SSH key, the ntfy topic) stay out of the menu
    # and the profile until it exists; the full plan in the log says so. Typed names still report it.
    waiting = {k: rel for k, v in items.items() for rel in v.get("requires", [])
               if k not in args.modules and unmet({rel: k}, home)}
    roots = [r for r in roots if r not in waiting]
    # Saved picks this machine can no longer install drop out with a note; typed module names still fail loudly.
    gone = [r for r in roots if r not in args.modules and not usable(items, r, variant)]
    dropped += [r for r in gone if r not in dropped]
    roots = [r for r in roots if r not in gone]
    chooser = None
    if interactive:
        # Only modules that fully resolve here (dependencies included), so "select all" can't fail.
        labels = {k: f"{v.get('category', 'Other')} / {v['name']}" for k,v in items.items()
                  if k not in waiting and usable(items, k, variant)}
        if set(roots) - labels.keys():
            parser.error(f"Unavailable for {variant}: {set(roots)-labels.keys()}")
        if menu.terminal():
            roots, chooser = nav.modules(items, variant, list(labels) if profile else roots, roots)
        else:
            nav.graph = lambda selected: resolve(items, selected, variant, nav.saved_options, graph_only=True)
            if profile:
                roots = nav.select("Top-level modules", labels, roots, modules=True)
            nav.roots = roots
            chooser = nav.options
    if not roots:
        raise SystemExit("No modules selected.")
    if replay:
        chooser = replay_options(previous["options"])
    plan = resolve(items, roots, variant, chooser, file_scope=scope)
    if scope and scope.difference(plan.modules):
        parser.error("Requested module is no longer active in this checkout.")
    if host and not scope:
        plan.generated.update(host.render_vars())
    image_tool = initramfs.detect()
    feeds_image = initramfs.add_files(plan, items, image_tool, ROOT)
    if not args.remove:
        roots = plan.independent(roots)

    def save_selection():
        if args.sync or args.dry_run or args.check:
            return
        preferences = {**saved.get("preferences", {}), **plan.modules, **nav.preferences}
        if not profile and saved:
            # Editing a module inside a profile must retain unrelated roots.
            combined = list(dict.fromkeys(saved["roots"] + roots))
            merged = resolve(items, combined, variant,
                             replay_options({**nav.saved, **plan.modules}), graph_only=True)
            remember(home, merged.independent(combined), merged, previous, saved.get("profile"), preferences)
        else:
            remember(home, roots, plan, previous, profile, preferences)

    summary = notes + [f"Variant: {variant}"]
    # Applying in a terminal shows a short plan; the full one goes to the log. Previews and pipes get it all.
    short = sys.stdout.isatty() and not (args.dry_run or args.check)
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
    # Kept out of the menu and the short plan; the full plan (and so the log) names them.
    for key in waiting:
        if key in initial or (interactive and profile and usable(items, key, variant)):
            report(f"Blocked: {key} (create ~/{waiting[key]} first, then run the installer again)")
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
            detach(plan, home)
            if previous and set(roots).intersection(previous["roots"]):
                if remaining:
                    remember(home, remaining, required, previous, previous.get("profile"), previous.get("preferences"))
                elif not state.is_symlink():
                    state.unlink()
        return
    todo = changes(plan, home)
    conflicts = [r for r in todo if present(home/r)]
    desktop = preferences.changes(plan.gsettings)
    request = bootstrap.Packages(set(), set(), False)
    system, services, groups, blocked, user_units = {}, set(), set(), {}, set()
    if not args.configs_only:
        extras_file, extras, extras_sources = extra_packages(home)
        if extras or extras_sources:
            plan.packages |= extras
            for source, names in extras_sources.items():
                plan.extra.setdefault(source, set()).update(names)
                for name in names:
                    plan.owners.setdefault(name, "extra-packages")
            for name in extras:
                plan.owners.setdefault(name, "extra-packages")
            listed = extras | {f"{s[1]}:{n}" for s, names in extras_sources.items() for n in names}
            report(f"Extra packages from {extras_file}:", *sorted(listed))
        installed, index = inventory() if inventory else (backend.installed(), backend.index())
        request = bootstrap.packages(plan, installed, backend, index)
        for key, units in orphaned_services(items, plan, backend, request.skipped).items():
            report(f"Skipped services ({key} isn't installable here):", *sorted(units), keep=True)
        system = system_changes(plan)
        services = inactive(plan.services)
        user_units = inactive(plan.user_services, user=True)
        groups = missing_groups(plan.groups)
        blocked = unmet(plan.requires, home)
    elif plan.links and not shutil.which("stow"):
        raise ValueError("GNU Stow is required for --configs-only")
    if args.configs_only:
        report("User settings only. Skipping package and system checks.", keep=True)
    for line in bootstrap.describe(request, backend):
        # Build steps (the AUR helper) stay visible; package lists show per module instead.
        report(*line, keep=line[0].startswith("Build"))
    if backend is not None and not args.configs_only:
        brief.extend(module_view(plan, request, backend, installed, index))
    for (schema, key), value in desktop.items():
        report("User setting:", schema, key, "→", value)
    report(f"Home changes: {len(todo)}")
    if desktop:
        brief.append(f"Desktop settings: {len(desktop)}")
    if todo:
        replaced = sum(rel in conflicts for rel in todo)
        brief.append(f"Home: {len(todo)} files" + (f", {replaced} replaced (backed up first)" if replaced else ""))
    if system:
        brief.append(f"System files: {len(system)}" + (" (reloads running services)" if plan.reload else ""))
    for rel in todo:
        report("  backup + replace" if rel in conflicts else "  create", rel)
    report("System files:", *system)
    report("Enable/start:", *sorted(services), keep=bool(services))
    if user_units:
        report("Enable/start (user):", *sorted(user_units), keep=True)
    if groups:
        report("Join groups (log out and back in after):", *sorted(groups), keep=True)
    if system and plan.reload:
        report("Reload if running:", *sorted(plan.reload))
    for rel, module in sorted(blocked.items()):
        report(f"Blocked: {module} needs a non-empty ~/{rel} first", keep=True)
    rebuild = image_tool and any(dest.relative_to("/") in feeds_image for dest in system)
    if feeds_image and not args.configs_only:
        driver, vendor = initramfs.smbus_driver()
        report(f"Initramfs: {image_tool.name if image_tool else 'no supported tool found'};"
               f" SMBus driver {driver or 'none'} ({vendor})", keep=True)
        if rebuild:
            report("Rebuild initramfs:", " ".join(image_tool.rebuild), keep=True)
        report("Early RGB stays opt-in: kernel command line and preset are yours to change. See README.", keep=True)
    packages_pending = request.pending
    pending = bool(packages_pending or system or services or todo or desktop or groups or user_units)
    if args.check:
        # Hint only: hand-written local files are optional and never change the exit code.
        for rel, module in sorted(plan.local_files.items()):
            if not (home / rel).exists():
                report(f"Note: optional ~/{rel} ({module}) not found", keep=True)
    if short:
        # Clear what a menu left below the cursor (consoles without an alternate screen keep it).
        print("\x1b[J", end="")
        print(*brief, sep="\n")
    else:
        print(*summary, sep="\n")
    if not pending:
        if interactive and not args.dry_run and not args.check and not menu.confirm(bool(nav.index)):
            raise SystemExit("Cancelled.")
        save_selection()
        print("Already up to date.")
        return
    if args.diff:
        ask = drift.prompt if sys.stdin.isatty() and sys.stdout.isatty() else None
        return drift.run(plan, home, system, ask) or (1 if packages_pending or services or groups or user_units else 0)
    if args.check:
        return 1
    if args.dry_run:
        return
    if os.geteuid() == 0:
        raise ValueError("Run as your regular user")
    if blocked:
        raise ValueError("Unmet requirements. Nothing was changed.")
    if interactive or conflicts or system or services or packages_pending or groups or user_units:
        if not menu.confirm(bool(nav.index)):
            raise SystemExit("Cancelled.")
    reporter = progress.configure(state_dir(home), summary)
    with tempfile.TemporaryDirectory(prefix="dotfiles-helper-") as tmp:
        # Every question comes before the first step, so a run never stops halfway.
        helper = bootstrap.review_helper(Path(tmp)) if request.helper else None
        root = packages_pending or system or services or groups or rebuild
        if sys.stdin.isatty() and root:
            progress.sudo_keepalive()
        try:
            with progress.quiet_console() if root else contextlib.nullcontext():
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
              "then run ./install.sh --check")
    save_selection()
    print(f"Done. Full log: {reporter.log_path}")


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
        with reporter.stage("Home files") as step:
            count = len(changes(plan, home))
            deploy_home(plan, home)
            step.count(count, count)
    if system or services:
        with reporter.stage("System files") as step:
            deploy_system(system, services)
            step.detail = ", ".join(f"{n} {what}" for n, what in ((len(system), "files"), (len(services), "services")) if n)
    if image_tool:
        with reporter.stage("Initramfs"):
            run(*image_tool.rebuild, parse=progress.parse_lines)
    if user_units:
        with reporter.stage("User services"):
            enable_user(user_units)
    if system and plan.reload:
        with reporter.stage("Reload services"):
            reload_running(plan.reload)
    if groups:
        with reporter.stage("Groups") as step:
            join_groups(groups)
            step.detail = ", ".join(sorted(groups))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (KeyboardInterrupt, EOFError):
        sys.exit("Cancelled.")
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(f"Error: {error}")
