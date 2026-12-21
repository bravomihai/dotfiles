"""One interactive projection of the same dependency graph used by install."""
import curses
from collections import Counter
from dataclasses import dataclass
import tomllib

from catalog import ROOT, module_packages, resolve, reasons, options_for
import progress

# Menu sections, from each module's `category`; others follow alphabetically.
SECTIONS = ("Shell", "Desktop", "Appearance", "Development", "System")


@dataclass(frozen=True)
class Row:
    path: tuple
    prefix: str
    module: str
    option: str | None
    children: bool
    # Set on the read-only package lines under a module: (name here, status, modules needing it).
    package: tuple | None = None
    # Set on a section row (a category); its modules show only while it is open.
    section: str | None = None


class Scrollable:
    def viewport(self, rows):
        self.top = max(0, min(self.top, self.cursor, len(self.keys) - rows))
        self.top = max(self.top, self.cursor - rows + 1)
        return range(self.top, min(self.top + rows, len(self.keys)))

    def move(self, key, rows):
        if key in (curses.KEY_UP, ord("k")):
            self.cursor = (self.cursor - 1) % len(self.keys)
        elif key in (curses.KEY_DOWN, ord("j")):
            self.cursor = (self.cursor + 1) % len(self.keys)
        elif key == curses.KEY_PPAGE:
            self.cursor = max(0, self.cursor - rows)
        elif key == curses.KEY_NPAGE:
            self.cursor = min(len(self.keys) - 1, self.cursor + rows)
        elif key == curses.KEY_HOME:
            self.cursor = 0
        elif key == curses.KEY_END:
            self.cursor = len(self.keys) - 1


class ModuleTree(Scrollable):
    def __init__(self, items, variant, available, defaults, saved=None, grouped=False):
        self.items = {k: {**v, "options": options_for(v, variant, items=items)} for k, v in items.items()}
        self.variant = variant
        self.available = list(available)
        self.chosen = set(defaults)
        self.features = {
            k: {name for name, spec in item.get("options", {}).items() if spec.get("default", True)}
            for k, item in self.items.items()
        }
        for key, names in (saved or {}).items():
            if key in self.items:
                self.features[key] = set(names).intersection(self.items[key]["options"])
        # Each module's own packages, with the distro's names and whether they're new here.
        self.packages = {k: module_packages(self.items[k], self.variant_packages(k)) for k in self.available}
        uses = Counter(common for rows in self.packages.values() for common in {row[0] for row in rows})
        self.users = {common: sorted(k for k, rows in self.packages.items() if common in {r[0] for r in rows})
                      for common, n in uses.items() if n > 1}
        # The full menu groups modules into sections that start closed; a menu of a few named
        # modules (install.sh nvim -i) lists them directly.
        self.grouped = grouped
        self.open = set()
        self.cursor = self.top = 0
        self.rows = []
        self.refresh()

    def options(self, module, specs, defaults):
        return [key for key in specs if key in self.features[module]]

    def refresh(self):
        requested = [k for k in self.available if k in self.chosen]
        self.plan = resolve(self.items, requested, self.variant, self.options, graph_only=True)
        # Discard redundant selections now, so disabling the last requester
        # releases its dependency even when it was previously selected alone.
        self.roots = self.plan.independent(requested)
        self.chosen = set(self.roots)
        self.edges = {}
        for child, parents in self.plan.required_by.items():
            for parent, options in parents.items():
                for option in options:
                    self.edges.setdefault((parent, option), []).append(child)
        self.rebuild()

    def rebuild(self):
        # Paths identify occurrences. Choices belong to the module, so two
        # branches sharing a dependency always agree on its configuration.
        focus = self.rows[self.cursor].path if self.rows else ()
        self.rows = []

        def append(path, module, option=None, prefix="", indent=""):
            # Keep the parent feature as the toggle. A single target supplies
            # its children directly, including its own editable options.
            deps = self.edges.get((module, option), ())
            owner = module if option is None else None
            if option is not None and len(deps) == 1:
                owner = deps[0]
                deps = self.edges.get((owner, None), ())
            children = []
            if option and option in self.features[module]:
                children.extend((module, opt) for opt in self.items[module]["options"]
                                if opt.rpartition(".")[0] == option)
            if owner is not None:
                children.extend((owner, opt) for opt in self.items[owner]["options"] if "." not in opt)
            children.extend((dep, None) for dep in deps)
            packages = self.packages.get(module, []) if option is None else []
            self.rows.append(Row(path, prefix, module, option, bool(children or packages)))
            if path not in self.open:
                return
            for i, (common, name, status) in enumerate(packages):
                last = i == len(packages) - 1 and not children
                self.rows.append(Row(path + ("package:" + common,), indent + ("└─ " if last else "├─ "), module,
                                     None, False, (name, status, self.users.get(common, []))))
            for i, (child, opt) in enumerate(children):
                last = i == len(children) - 1
                suffix = "." + opt if opt else child
                append(path + (suffix,), child, opt, indent + ("└─ " if last else "├─ "),
                       indent + ("   " if last else "│  "))

        # Shared dependencies live under each requesting branch and return
        # to their section when released.
        if not self.grouped:
            for key in self.available:
                if key not in self.plan.required_by:
                    append((key,), key)
        for section, keys in self.sections().items() if self.grouped else ():
            path = ("section:" + section,)
            self.rows.append(Row(path, "", "", None, True, section=section))
            if path not in self.open:
                continue
            for i, key in enumerate(keys):
                last = i == len(keys) - 1
                append((key,), key, None, "└─ " if last else "├─ ", "   " if last else "│  ")
        indices = {r.path: i for i, r in enumerate(self.rows)}
        while focus and focus not in indices:
            focus = focus[:-1]
        self.cursor = indices.get(focus, min(self.cursor, len(self.rows) - 1))
        self.keys = list(range(len(self.rows)))

    def variant_packages(self, key):
        """Packages this variant adds to the module (its variant.toml), so the tree shows what gets installed."""
        path = ROOT / "modules" / key / "variants" / self.variant / "variant.toml"
        if not path.is_file():
            return []
        with path.open("rb") as stream:
            return tomllib.load(stream).get("packages", [])

    def sections(self):
        """Top-level modules by section, sorted by name; modules something else requires sit under it."""
        groups = {}
        for key in self.available:
            if key not in self.plan.required_by:
                groups.setdefault(self.items[key].get("category", "Other"), []).append(key)
        order = sorted(groups, key=lambda s: (SECTIONS.index(s) if s in SECTIONS else len(SECTIONS), s))
        return {s: sorted(groups[s], key=lambda k: self.items[k]["name"].casefold()) for s in order}

    def describe(self, i):
        row = self.rows[i]
        if row.section:
            # An unticked opt-in module doesn't make a section look partly chosen.
            keys = [k for k in self.sections()[row.section] if k in self.chosen or not self.items[k].get("opt_in")]
            chosen = sum(k in self.chosen for k in keys)
            mark = "[x]" if chosen == len(keys) else "[ ]" if not chosen else "[-]"
            arrow = progress.GLYPHS["open" if row.path in self.open else "closed"]
            width = max(map(len, self.sections()))
            return f"{arrow} {mark} {row.section:<{width}}  {chosen}/{len(keys)}", "normal"
        if row.package:
            name, status, users = row.package
            count = f" ({len(users)})" if users else ""
            return f"{row.prefix}{name}{count}  · {status}", "muted"
        key, opt = row.module, row.option
        item = self.items[key]
        # Only rows that open get an arrow column; the rest start right after the tree lines.
        arrow = progress.GLYPHS["open" if row.path in self.open else "closed"] + " " if row.children else ""
        role = "normal"
        if opt is None:
            why = reasons(self.plan, key)
            if key in self.chosen:
                mark = "[x]"
            elif why:
                mark, role = "[+]", "accent"
            else:
                mark = "[ ]"
            name = item["name"]
            if len(row.path) > 1 and key != name.lower():
                name += f"  · {key}"
        else:
            spec = item["options"][opt]
            active = opt in self.features[key]
            mark = "[x]" if active else "[ ]"
            name = spec.get("name", opt)
            targets = self.edges.get((key, opt), ())
            if len(targets) == 1:
                target = targets[0]
                if target not in name.lower() and self.items[target]["name"].lower() != name.lower():
                    name += f"  · {target}"
            if key not in self.plan.modules:
                role = "muted"
                name += "  · preset only"
            elif not active:
                kept = [d for d in spec.get("modules", [])
                        if d in self.plan.modules and d.casefold() != name.casefold()
                        and self.items[d]["name"].casefold() != name.casefold()]
                if kept:
                    name += "  · still included: " + ", ".join(kept)
        return f"{row.prefix}{arrow}{mark} {name}", role

    def automatic(self, row):
        return row.section is None and row.package is None and row.option is None and row.module in self.plan.modules and row.module not in self.chosen

    def hint(self):
        row = self.rows[self.cursor]
        if row.section:
            return f"{row.section}  ·  Space toggles all {len(self.sections()[row.section])} modules"
        if row.package:
            name, status, users = row.package
            return f"{name}: {status}" + (" · needed by " + ", ".join(users) if users else "")
        key, opt = row.module, row.option
        if opt:
            spec = self.items[key]["options"][opt]
            if opt not in self.features[key]:
                kept = [d for d in spec.get("modules", []) if d in self.plan.modules]
                if kept:
                    return f"{key}.{opt} off · " + ", ".join(
                        f"{d} via {reasons(self.plan, d) or 'standalone selection'}" for d in kept)
            deps = spec.get("modules", []) + spec.get("packages", [])
            return f"{key}.{opt}  →  " + (", ".join(deps) or spec.get("name", opt))
        why = reasons(self.plan, key)
        if why:
            if self.automatic(row):
                return f"{key} required by {why} · change parent feature"
            return f"{key} required by {why}"
        return key + "  ·  " + (", ".join(row[1] for row in self.packages.get(key, []))
                                or ", ".join(self.items[key].get("packages", [])))

    def handle(self, key, rows):
        row = self.rows[self.cursor]
        if key in (curses.KEY_RIGHT, ord("l"), ord("t")):
            if row.children and row.path not in self.open:
                self.open.add(row.path)
                self.rebuild()
                # Show newly opened children even at the bottom of a small terminal.
                end = self.cursor + 1
                while end < min(len(self.rows), self.cursor + rows) and len(self.rows[end].prefix) > len(row.prefix):
                    end += 1
                self.top = max(self.top, end - rows)
            elif row.children and key != ord("t"):
                self.cursor += 1
            elif row.children:
                self.open.remove(row.path)
                self.rebuild()
        elif key in (curses.KEY_LEFT, ord("h")):
            if row.path in self.open and row.children:
                self.open.remove(row.path)
                self.rebuild()
            elif len(row.path) > 1:
                self.cursor = next(i for i, r in enumerate(self.rows) if r.path == row.path[:-1])
            elif not row.section and self.grouped:
                # A top-level module's parent is its section row.
                self.cursor = max(i for i, r in enumerate(self.rows[:self.cursor]) if r.section)
        elif key in (32, ord("a"), ord("n")):
            if row.package:
                return
            if row.section and key == 32:
                # Opt-in modules (the VM lab's tools) are only ever ticked one by one.
                keys = [k for k in self.sections()[row.section] if not self.items[k].get("opt_in")]
                if all(k in self.chosen for k in keys):
                    self.chosen.difference_update(keys)
                else:
                    self.chosen.update(k for k in keys if k not in self.plan.modules)
                self.refresh()
                return
            if row.option:
                selection = self.features[row.module]
                parent = row.option.rpartition(".")[0]
                keys = [opt for opt in self.items[row.module]["options"]
                        if opt.rpartition(".")[0] == parent]
                choice = row.option
            else:
                if key == 32 and self.automatic(row):
                    return
                if len(row.path) > 1 and key != 32:
                    return
                selection, keys, choice = self.chosen, self.available, row.module
                if choice not in keys and not row.section:
                    return  # CLI scoped to specific roots
            if key == 32:
                selection.symmetric_difference_update([choice])
            elif key == ord("a"):
                if row.option:
                    selection.update(keys)
                else:
                    selection.update(k for k in keys if k not in self.plan.modules
                                     and not self.items[k].get("opt_in"))
            else:
                selection.difference_update(keys)
            self.refresh()
        elif key in (10, 13, curses.KEY_ENTER):
            if self.roots:
                return self.roots
        else:
            self.move(key, rows)
