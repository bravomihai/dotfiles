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
         "user_services", "instead_of", "devices"}
PACKAGE = r"[a-z0-9][a-zA-Z0-9_+@.:-]*"
# The only place variants are named. server means headless.
VARIANTS = ("desktop", "laptop", "generic", "server")
# Migrate names stored before profiles were separated from device variants.
LEGACY_PROFILES = {"desktop": "blackpearl", "laptop": "silentmary", "server": "dutchman"}
# CPU architecture as uname -m reports it, e.g. x86_64 or aarch64.
MACHINE = platform.machine()
# Detected package backend name, "none" for configs-only, None to skip the check.
BACKEND = None
# installable(package, package_names) -> bool for this machine, or None to skip the check.
INSTALLABLE = None
# status(package, package_names, source=None) -> (name here, "new" | "installed" | "not packaged here"),
# or None when packages aren't looked at (configs only). Feeds the module menu.
PACKAGE_STATUS = None


def module_packages(item, extra=()):
    """A module's own packages as (common name, name here, status), extra sources for this backend included.
    extra: packages its variant adds."""
    if PACKAGE_STATUS is None:
        return []
    packages = dict.fromkeys([*item.get("packages", []), *extra])
    rows = [(p, *PACKAGE_STATUS(p, item.get("package_names", {}))) for p in packages]
    for source, names in item.get("extra", {}).get(BACKEND, {}).items():
        rows += [(n, *PACKAGE_STATUS(n, {}, source)) for n in names]
    # Packages this distro ships as one (clangd is part of Arch's clang) take one line.
    found = {}
    for row in rows:
        found.setdefault(row[1], row)
    return list(found.values())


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
            and all(Path(device).exists() for device in spec.get("devices", []))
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
            pattern = {"packages": PACKAGE, "services": PACKAGE, "reload": PACKAGE, "user_services": PACKAGE,
                       "devices": r"/dev/[a-zA-Z0-9/_-]+"}.get(key, NAME)
            if not isinstance(value, list) or not all(isinstance(s, str) and re.fullmatch(pattern, s) for s in value):
                raise ValueError(f"{path}: invalid {key}")
    return data


SETTING_TYPES = (bool, str, int, float, list, dict)


def same_kind(value, default):
    """A value must have its default's TOML type (integers and floats are both numbers)."""
    numbers = (int, float)
    if isinstance(default, bool) or isinstance(value, bool):
        return type(value) is type(default)
    if isinstance(default, numbers):
        return isinstance(value, numbers)
    return type(value) is type(default)


def check_settings(path, item):
    """[settings.<name>]: a default, and how it reaches the config: "include" puts it in the
    generated values file the static config reads; "merge" writes it as key into one of the
    module's own INI-style files (section.key), for formats that can't include another file."""
    settings = item.get("settings", {})
    if not isinstance(settings, dict):
        raise ValueError(f"{path}: expected [settings.<name>] tables")
    base = path.parent / "home"
    for name, spec in settings.items():
        if not re.fullmatch(r"[a-z][a-z0-9_]*", name) or not isinstance(spec, dict) or name in item.get("options", {}):
            raise ValueError(f"{path}: invalid setting {name}")
        delivery = spec.get("delivery")
        allowed = {"default", "delivery"} | ({"file", "key"} if delivery == "merge" else set())
        if set(spec) - allowed or not isinstance(spec.get("default"), SETTING_TYPES):
            raise ValueError(f"{path}: invalid setting {name}")
        if delivery == "include" and "values" not in item:
            raise ValueError(f"{path}: setting {name} needs a values file")
        if delivery == "merge" and not (isinstance(spec.get("file"), str) and (base / spec["file"]).is_file()
                                        and re.fullmatch(r"[A-Za-z][\w.-]*\.[A-Za-z][\w-]*", spec.get("key", ""))
                                        and isinstance(spec["default"], (bool, str, int, float))):
            raise ValueError(f"{path}: setting {name} merges into a missing file or key")
        if delivery not in ("include", "merge"):
            raise ValueError(f"{path}: setting {name} needs delivery include or merge")


def check_values(path, items, values):
    """{module: {setting: value}} from a variant or profile: only declared settings, with their type."""
    if not isinstance(values, dict):
        raise ValueError(f"{path}: expected [settings] tables")
    for key, table in values.items():
        declared = items[key].get("settings", {}) if key in items else None
        if declared is None or not isinstance(table, dict):
            raise ValueError(f"{path}: settings for unknown module {key}")
        for name, value in table.items():
            if name not in declared or not same_kind(value, declared[name]["default"]):
                raise ValueError(f"{path}: invalid {key} setting {name}")
    return values


def profile_values(items, profile, root=ROOT):
    """A profile's own setting values, the last layer over module defaults and the variant."""
    path = root / "profiles" / f"{profile}.toml"
    if not profile or not re.fullmatch(NAME, profile) or not path.is_file():
        return {}
    return check_values(path, items, read(path, {"variant", "modules", "settings"}).get("settings", {}))


def lua(value):
    """A TOML value as a Lua literal: tables keep their keys, lists their order."""
    if isinstance(value, bool):
        return str(value).lower()
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, str):
        escaped = value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\r", "\\r")
        return f'"{escaped}"'
    if isinstance(value, list):
        return "{ " + ", ".join(lua(v) for v in value) + " }" if value else "{}"
    return "{ " + ", ".join(f"[{lua(k)}] = {lua(v)}" for k, v in value.items()) + " }" if value else "{}"


def ini(value):
    return str(value).lower() if isinstance(value, bool) else str(value)


def merge(text, key, value):
    """Replace one Section.Key in an INI-style file, keeping every other line as it is."""
    section, _, name = key.rpartition(".")
    lines = text.splitlines()
    current, end = None, None
    for number, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            if current == section:
                break
            current = stripped[1:-1].strip()
            end = number + 1 if current == section else end
            continue
        if current == section:
            end = number + 1 if stripped else end
            field, sep, _ = line.partition("=")
            if sep and field.strip() == name:
                lines[number] = field + sep + (" " if line[len(field) + 1:].startswith(" ") else "") + ini(value)
                return "\n".join(lines) + "\n"
    if end is None:
        lines += ["", f"[{section}]"] if lines else [f"[{section}]"]
        end = len(lines)
    lines.insert(end, f"{name}={ini(value)}")
    return "\n".join(lines) + "\n"


def catalog(root=ROOT):
    result = {}
    for path in sorted(root.glob("modules/*/module.toml")):
        key = path.parent.name
        item = read(path, LISTS | {"name", "category", "options", "values", "settings", "layout", "gsettings",
                                   "package_names", "extra", "initramfs", "opt_in"})
        if not isinstance(item.get("opt_in", False), bool):
            raise ValueError(f"{path}: opt_in must be true or false")
        check_settings(path, item)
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
                    # One widget, or one per compositor (Waybar disables the ones whose compositor isn't running).
                    widgets = spec.get("widget")
                    widgets = [widgets] if isinstance(widgets, str) else widgets
                    if (not isinstance(widgets, list) or not widgets or not all(isinstance(w, str) for w in widgets)
                            or spec.get("position") not in ("left", "center", "right")):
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
    for key, item in result.items():
        if set(item.get("instead_of", [])) - (result.keys() - {key}):
            raise ValueError(f"{key}: instead_of names an unknown module")
    return result


def substitute(roots, usable, items):
    """A wanted module this machine can't run gives way to one that declares instead_of it (Hyprland → Sway).

    usable(key) says whether a module resolves here. Roots stay in order; nothing is added twice."""
    result = []
    for key in roots:
        if not usable(key):
            key = next((k for k, item in items.items() if key in item.get("instead_of", []) and usable(k)), key)
        if key not in result:
            result.append(key)
    return result


def options_for(item, variant, machine=None, *, check_packages=True, items=None):
    """The options offered here. With items, an option that needs a module this machine can't run is hidden too,
    the same way as one whose packages are missing (e.g. a helper a distro doesn't package)."""
    def module_ok(name):
        spec = (items or {}).get(name)
        return spec is None or available(spec, variant, machine, core=spec.get("core", []) if check_packages else [],
                                         names=spec.get("package_names", {}))
    result = {}
    for key, spec in item.get("options", {}).items():
        parent = key.rpartition(".")[0]
        if (not parent or parent in result) and available(
                spec, variant, machine, core=spec.get("packages", []) if check_packages else [],
                names=item.get("package_names", {})) and all(map(module_ok, spec.get("modules", []))):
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
        widgets = options[root]["widget"]
        widgets = [widgets] if isinstance(widgets, str) else widgets
        if key == root:
            layout["modules-" + spec["position"]].extend(widgets)
        config = spec.get("config" if key in active else "disabled_config")
        for widget in widgets if config else []:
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
    links: dict = field(default_factory=dict)
    # module -> {setting: value} after the default, variant and profile layers.
    values: dict = field(default_factory=dict)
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
    """Setting values stack: the module's default, then its variant.toml, then the profile's [settings.<module>]."""
    plan = Plan(variant)
    mine = profile_values(items, profile, root) if profile else {}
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
        options = options_for(item, variant, machine, items=items)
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
        values = {name: spec["default"] for name, spec in item.get("settings", {}).items()}
        if (extra / "variant.toml").exists():
            override = read(extra / "variant.toml", LISTS - {"variants", "arch", "backends"} | {"package_names", "extra", "settings"})
            package_tables(extra / "variant.toml", override)
            values.update(check_values(extra / "variant.toml", items, {key: override.get("settings", {})})[key])
            collect(key, override)
            for dep in override.get("dependencies", []):
                require(key, dep)
        values.update(mine.get(key, {}))
        plan.values[key] = values
        if not graph_only and (file_scope is None or key in file_scope):
            collect_files(item, base, extra, active, values)
        plan.modules[key] = active
        visiting.pop()

    def collect_files(item, base, extra, active, values):
        for schema, entries in item.get("gsettings", {}).items():
            for key, value in entries.items():
                if (schema, key) in plan.gsettings:
                    raise ValueError(f"Conflicting setting: {schema}.{key}")
                plan.gsettings[schema, key] = value
        for folder in (base, extra):
            for rel, src in files(folder / "home"):
                if rel in plan.links or rel in plan.generated:
                    raise ValueError(f"Conflicting home target: {rel}")
                plan.links[rel] = (src, folder)
            for rel, src in files(folder / "system"):
                if rel.parts[0] != "etc" or rel in plan.system:
                    raise ValueError(f"Invalid system target: {rel}")
                plan.system[rel] = src
            for rel, src in files(folder / "seed"):
                if rel.parts[0] != "etc" or rel in plan.system or rel in plan.seed:
                    raise ValueError(f"Invalid seed target: {rel}")
                plan.seed[rel] = src
        # "merge" settings turn one of the module's files into a generated copy with those keys set.
        merged = {}
        for name, spec in item.get("settings", {}).items():
            if spec["delivery"] == "merge":
                rel = Path(spec["file"])
                text = merged.get(rel) or (base / "home" / rel).read_text()
                merged[rel] = merge(text, spec["key"], values[name])
        for rel, text in merged.items():
            del plan.links[rel]
            plan.generated[rel] = text
        # A sync replays saved choices without filtering by package availability.
        # Emit the same disabled values at install time, even for hidden options.
        options = options_for(item, variant, machine, check_packages=False)
        for target in ("values", "layout"):
            if target not in item:
                continue
            rel = Path(item[target])
            if rel.is_absolute() or ".." in rel.parts or rel.parts[0] != ".config" or rel in plan.links or rel in plan.generated:
                raise ValueError(f"Invalid option target: {rel}")
            if target == "layout":
                plan.generated[rel] = render_layout(options, active)
                continue
            # Menu options as booleans, then "include" settings with their stacked values.
            table = {k: k in active for k in options}
            table.update({name: values[name] for name, spec in item.get("settings", {}).items()
                          if spec["delivery"] == "include"})
            if rel.suffix == ".json":
                plan.generated[rel] = json.dumps(table, indent=4) + "\n"
                continue
            lines = [f"    [{lua(k)}] = {lua(v)}," for k, v in table.items()]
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
