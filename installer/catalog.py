"""Read declarative manifests. Resolution never runs shell commands."""
import json
import platform
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NAME = r"[a-z0-9][a-z0-9_-]*"
LISTS = {"packages", "core", "dependencies", "services", "variants", "arch", "backends", "groups", "reload",
         "user_services", "local_files"}
PACKAGE = r"[a-z0-9][a-zA-Z0-9_+@.:-]*"
# The only place variants are named. server means headless.
VARIANTS = ("desktop", "laptop", "generic", "server")
# CPU architecture as uname -m reports it, e.g. x86_64 or aarch64.
MACHINE = platform.machine()
# Detected package backend name, "none" for configs-only, None to skip the check.
BACKEND = None
# installable(package, package_names) -> bool for this machine, or None to skip the check.
INSTALLABLE = None
# status(package, package_names, source=None) -> (name here, "new" | "installed" | "not packaged here"),
# or None when packages aren't looked at (configs only). Feeds the module menu.
PACKAGE_STATUS = None


def module_packages(item):
    """A module's own packages as (common name, name here, status), extra sources for this backend included."""
    if PACKAGE_STATUS is None:
        return []
    rows = [(p, *PACKAGE_STATUS(p, item.get("package_names", {}))) for p in item.get("packages", [])]
    for source, names in item.get("extra", {}).get(BACKEND, {}).items():
        rows += [(n, *PACKAGE_STATUS(n, {}, source)) for n in names]
    return rows


def available(spec, variant, machine=None, core=None, names=None):
    """A module or option without variants/arch/backends lists is available everywhere.

    core: packages it can't do without (a module's `core`, all of an option's
    packages). If one can't be installed here, neither can the module or option.
    """
    machine = machine or MACHINE
    core = spec.get("core", []) if core is None else core
    names = spec.get("package_names", {}) if names is None else names
    return (variant in spec.get("variants", [variant])
            and machine in spec.get("arch", [machine])
            and (BACKEND is None or BACKEND in spec.get("backends", [BACKEND]))
            and (INSTALLABLE is None or all(INSTALLABLE(p, names) for p in core)))


def package_tables(path, data):
    """[package_names.<distro or backend>] maps and [extra.<backend>] sources."""
    names = data.get("package_names", {})
    extra = data.get("extra", {})
    if not isinstance(names, dict) or not isinstance(extra, dict):
        raise ValueError(f"{path}: expected package_names/extra tables")
    for key, table in names.items():
        if (not re.fullmatch(NAME, key) or not isinstance(table, dict) or not all(
                re.fullmatch(PACKAGE, k) and (v is False or isinstance(v, str) and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_+@.:-]*", v))
                for k, v in table.items())):
            raise ValueError(f"{path}: invalid package_names.{key}")
    for backend, sources in extra.items():
        if not re.fullmatch(NAME, backend) or not isinstance(sources, dict) or not all(
                re.fullmatch(NAME, src) and isinstance(v, list) and all(
                    isinstance(x, str) and re.fullmatch(PACKAGE, x) for x in v)
                for src, v in sources.items()):
            raise ValueError(f"{path}: invalid extra.{backend}")


def read(path, allowed):
    with path.open("rb") as stream:
        data = tomllib.load(stream)
    for key, value in data.items():
        if key not in allowed:
            raise ValueError(f"{path}: unknown key {key}")
        if key in LISTS | {"modules"}:
            home_path = r"(?!.*\.\.)[.a-zA-Z0-9_][.a-zA-Z0-9_/-]*"
            pattern = {"packages": PACKAGE, "services": PACKAGE, "reload": PACKAGE, "user_services": PACKAGE,
                       "local_files": home_path}.get(key, NAME)
            if not isinstance(value, list) or not all(isinstance(s, str) and re.fullmatch(pattern, s) for s in value):
                raise ValueError(f"{path}: invalid {key}")
    return data


def catalog(root=ROOT):
    result = {}
    for path in sorted(root.glob("modules/*/module.toml")):
        key = path.parent.name
        item = read(path, LISTS | {"name", "category", "options", "settings", "layout", "gsettings",
                                   "package_names", "extra", "initramfs"})
        package_tables(path, item)
        if not isinstance(item.get("initramfs", False), bool):
            raise ValueError(f"{path}: initramfs must be true or false")
        if not re.fullmatch(NAME, key) or not isinstance(item.get("name"), str):
            raise ValueError(f"Invalid module {path}")
        if set(item.get("core", [])) - set(item.get("packages", [])):
            raise ValueError(f"{path}: core packages must be listed in packages")
        settings = item.get("gsettings", {})
        if not isinstance(settings, dict):
            raise ValueError(f"{path}: expected gsettings tables")
        for schema, entries in settings.items():
            if (not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9.-]*", schema) or not isinstance(entries, dict)
                    or not all(re.fullmatch(r"[a-z][a-z0-9-]*", k) and isinstance(v, str)
                               for k, v in entries.items())):
                raise ValueError(f"{path}: invalid gsettings values for {schema}")
        options = item.get("options", {})
        if not isinstance(options, dict):
            raise ValueError(f"{path}: expected option tables")
        seen = set()
        for opt, spec in options.items():
            parent, _, leaf = opt.rpartition(".")
            if (not re.fullmatch(NAME, leaf) or (parent and parent not in seen)
                    or opt.startswith(".") or not isinstance(spec, dict)):
                raise ValueError(f"{path}: invalid option or missing parent {opt}")
            seen.add(opt)
            allowed = {"name", "packages", "modules", "default", "variants", "arch", "backends"}
            if "layout" in item:
                allowed.update({"config", "disabled_config"})
                if not parent:
                    allowed.update({"widget", "position"})
                    if not isinstance(spec.get("widget"), str) or spec.get("position") not in ("left", "center", "right"):
                        raise ValueError(f"{path}: invalid widget {opt}")
                if any(not isinstance(spec.get(field, {}), dict) for field in ("config", "disabled_config")):
                    raise ValueError(f"{path}: invalid widget configuration {opt}")
            if set(spec) - allowed or not isinstance(spec.get("default", True), bool):
                raise ValueError(f"{path}: invalid option {opt}")
            for k in ("packages","modules","variants","arch","backends"):
                if not isinstance(spec.get(k, []), list) or not all(
                    isinstance(x, str) and re.fullmatch(PACKAGE, x)
                    for x in spec.get(k, [])
                ):
                    raise ValueError(f"{path}: invalid {opt}.{k}")
        for spec in [item, *options.values()]:
            unknown = set(spec.get("variants", [])) - set(VARIANTS)
            if unknown:
                raise ValueError(f"{path}: unknown variants {sorted(unknown)}")
        result[key] = item
    return result


def options_for(item, variant, machine=None, *, check_packages=True):
    result = {}
    for key, spec in item.get("options", {}).items():
        parent = key.rpartition(".")[0]
        if (not parent or parent in result) and available(
                spec, variant, machine, core=spec.get("packages", []) if check_packages else [],
                names=item.get("package_names", {})):
            result[key] = spec
    return result


def render_layout(options, active):
    """Render Waybar widget order and optional actions from the manifest."""
    layout = {f"modules-{side}": [] for side in ("left", "center", "right")}
    for key, spec in options.items():
        root = key.split(".")[0]
        parent = key.rpartition(".")[0]
        if root not in active or (parent and parent not in active):
            continue
        widget = options[root]["widget"]
        if key == root:
            layout["modules-" + spec["position"]].append(widget)
        config = spec.get("config" if key in active else "disabled_config")
        if config:
            layout.setdefault(widget, {}).update(config)
    return json.dumps(layout, indent=4) + "\n"


@dataclass
class Plan:
    variant: str
    modules: dict = field(default_factory=dict)
    # Record every incoming edge, including repeated uses of shared modules.
    required_by: dict = field(default_factory=dict)
    packages: set = field(default_factory=set)
    # (backend, source) -> names, from [extra.<backend>] tables
    extra: dict = field(default_factory=dict)
    # distro ID or backend -> {common name: distro name, or False for "not packaged"}
    package_names: dict = field(default_factory=dict)
    services: set = field(default_factory=set)
    # Groups the user joins, units reloaded after /etc changes.
    groups: set = field(default_factory=set)
    reload: set = field(default_factory=set)
    user_services: set = field(default_factory=set)
    # Optional hand-written files (secrets, identity) that --diff --dry-run mentions when missing.
    local_files: dict = field(default_factory=dict)
    links: dict = field(default_factory=dict)
    gsettings: dict = field(default_factory=dict)
    generated: dict = field(default_factory=dict)
    system: dict = field(default_factory=dict)
    # /etc files created once, when missing, then left to the user (an empty profile to edit).
    seed: dict = field(default_factory=dict)

    def independent(self, selected):
        """Keep only roots of the resolved acyclic graph, in selection order."""
        return [key for key in selected if key not in self.required_by]


def files(directory):
    for src in sorted(directory.rglob("*")):
        if src.is_symlink():
            raise ValueError(f"Unexpected symlink in source: {src}")
        if src.is_file():
            yield src.relative_to(directory), src


def resolve(items, roots, variant, choose=None, root=ROOT, *, graph_only=False, file_scope=None, machine=None,
            profile=None):
    """profile names profiles/<profile>/<module>/home files that replace that module's own targets:
    one machine's hardware settings without a variant of its own."""
    plan = Plan(variant)
    machine = machine or MACHINE
    visiting = []

    def collect(key, spec):
        # Resolve the full graph, but only report requirements owned by named sync modules.
        if file_scope is not None and key not in file_scope:
            return
        plan.packages.update(spec.get("packages", []))
        for backend, sources in spec.get("extra", {}).items():
            for source, names in sources.items():
                plan.extra.setdefault((backend, source), set()).update(names)
        for key, table in spec.get("package_names", {}).items():
            plan.package_names.setdefault(key, {}).update(table)
        plan.services.update(spec.get("services", []))
        plan.groups.update(spec.get("groups", []))
        plan.reload.update(spec.get("reload", []))
        plan.user_services.update(spec.get("user_services", []))

    def require(parent, child, option=None):
        plan.required_by.setdefault(child, {}).setdefault(parent, set()).add(option)
        visit(child)

    def visit(key):
        if key in visiting:
            raise ValueError("Dependency cycle: " + " -> ".join(visiting + [key]))
        if key in plan.modules:
            return
        if key not in items:
            raise ValueError(f"Unknown module: {key}")
        item = items[key]
        if variant not in item.get("variants", [variant]):
            raise ValueError(f"{key} unavailable for {variant}")
        if not available(item, variant, machine):
            raise ValueError(f"{key} unavailable here (CPU {machine}, package manager or missing core packages)")
        visiting.append(key)
        base = root / "modules" / key
        extra = base / "variants" / variant
        options = options_for(item, variant, machine)
        active = [k for k, v in options.items() if v.get("default", True)]
        if choose and options:
            active = choose(key, options, active)
        # Hidden selections stay in the menu but never contribute packages.
        selected = set(active)
        active = []
        for name in options:
            parent = name.rpartition(".")[0]
            if name in selected and (not parent or parent in active):
                active.append(name)
        for dep in item.get("dependencies", []):
            require(key, dep)
        for opt in active:
            spec = options[opt]
            collect(key, spec)
            for dep in spec.get("modules", []):
                require(key, dep, opt)
        collect(key, item)
        for rel in item.get("local_files", []):
            plan.local_files.setdefault(rel, key)
        if (extra / "variant.toml").exists():
            override = read(extra / "variant.toml", LISTS - {"variants", "arch", "backends"} | {"package_names", "extra"})
            package_tables(extra / "variant.toml", override)
            collect(key, override)
            for dep in override.get("dependencies", []):
                require(key, dep)
        if not graph_only and (file_scope is None or key in file_scope):
            own = root / "profiles" / profile / key if profile and re.fullmatch(NAME, profile) else None
            collect_files(item, base, extra, own, active)
        plan.modules[key] = active
        visiting.pop()

    def collect_files(item, base, extra, own, active):
        for schema, entries in item.get("gsettings", {}).items():
            for key, value in entries.items():
                if (schema, key) in plan.gsettings:
                    raise ValueError(f"Conflicting setting: {schema}.{key}")
                plan.gsettings[schema, key] = value
        mine = set()
        for folder in (base, extra):
            for rel, src in files(folder / "home"):
                if rel in plan.links or rel in plan.generated:
                    raise ValueError(f"Conflicting home target: {rel}")
                plan.links[rel] = (src, folder)
                mine.add(rel)
            for rel, src in files(folder / "system"):
                if rel.parts[0] != "etc" or rel in plan.system:
                    raise ValueError(f"Invalid system target: {rel}")
                plan.system[rel] = src
            for rel, src in files(folder / "seed"):
                if rel.parts[0] != "etc" or rel in plan.system or rel in plan.seed:
                    raise ValueError(f"Invalid seed target: {rel}")
                plan.seed[rel] = src
        if own:
            for rel, src in files(own / "home"):
                if rel not in mine:
                    raise ValueError(f"{own}: {rel} replaces nothing in this module")
                plan.links[rel] = (src, own)
        # A sync replays saved choices without filtering by package availability.
        # Emit the same disabled values at install time, even for hidden options.
        options = options_for(item, variant, machine, check_packages=False)
        for target in ("settings", "layout"):
            if target not in item:
                continue
            rel = Path(item[target])
            if rel.is_absolute() or ".." in rel.parts or rel.parts[0] != ".config" or rel in plan.links or rel in plan.generated:
                raise ValueError(f"Invalid option target: {rel}")
            if target == "layout":
                plan.generated[rel] = render_layout(options, active)
                continue
            lines = ['    ["%s"] = %s,' % (k, str(k in active).lower()) for k in options]
            plan.generated[rel] = "return {\n" + "\n".join(lines) + "\n}\n"

    for name in roots:
        visit(name)
    if plan.links:
        plan.packages.add("stow")
    return plan

def reasons(plan, key):
    """Show direct callers, grouping multiple options of the same caller."""
    labels = []
    for parent, options in plan.required_by.get(key, {}).items():
        names = sorted(o for o in options if o is not None)
        labels.append(parent + (" (" + ", ".join(names) + ")" if names else ""))
    return ", ".join(labels)
