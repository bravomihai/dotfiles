"""One selector for profiles, modules and feature flags. No package logic here."""
import curses
import os
import sys
import termios
import tty

from catalog import reasons
from module_tree import ModuleTree, Scrollable
from dataclasses import dataclass, field

import progress
import theme


class Back(Exception):
    """Return one step without applying the plan."""


def terminal():
    return (sys.stdin.isatty() and sys.stdout.isatty()
            and os.environ.get("TERM", "") not in ("", "dumb"))


class Navigation:
    """Replay confirmed answers until the first page to edit.

    The dependency resolver discovers pages dynamically. Only its current
    path is replayed, so removing a dependency also removes its questions.
    """
    def __init__(self):
        self.states = {}
        self.saved = {}
        self.preferences = {}
        self.path = []
        self.scope = None
        self.index = 0

    def run(self, action):
        while True:
            self.index = 0
            self.scope = None
            try:
                return action()
            except Back:
                self.path = self.path[:max(0, self.index - 1)]

    def configuration(self, profiles, variants, *, modules):
        # Distinct internal keys let a machine have the same name as a variant.
        labels = {} if modules else {
            f"profile:{name}": f"{name} ({spec['variant']}) · profile" for name, spec in profiles.items()
        }
        labels.update({f"variant:{name}": f"{name} · variant" for name in variants})
        title = "Variant" if modules else "Profile or variant"
        choice, = self.select(title, labels, [], single=True)
        kind, name = choice.split(":", 1)
        return (name, None) if kind == "profile" else (None, name)

    def modules(self, items, variant, available, defaults, grouped=False):
        page = (self.scope, "modules", tuple(available))
        if page not in self.states:
            self.states[page] = ModuleTree(items, variant, available, defaults, self.saved, grouped)
        state = self.states[page]
        roots = _display(f"Modules · {variant}", None, state, bool(self.index))
        self.path = self.path[:self.index] + [page]
        self.index += 1
        # Preserve hidden children separately from the active install plan.
        self.preferences = {key: sorted(state.features[key]) for key in state.plan.modules}
        return roots, state.options

    def saved_options(self, key, specs, defaults):
        page = (self.scope, f"{key} · optional features", tuple(specs))
        state = self.states.get(page)
        chosen = self.saved.get(key, defaults) if state is None else state.chosen
        return [opt for opt in specs if opt in chosen]

    def select(self, title, labels, defaults, single=False, modules=False, manual=()):
        """manual: keys "a" (select all) leaves alone; they are ticked one at a time."""
        if not labels:
            raise ValueError(f"No choices for {title}")
        page = (self.scope, title, tuple(labels))
        if self.index < len(self.path) and self.path[self.index] == page:
            state = self.states[page]
            answer = state.handle(10, 1)
        else:
            self.path = self.path[:self.index]
            if page not in self.states:
                state = Selection(list(labels), set(defaults), single, manual=set(manual))
                if single and defaults:
                    state.cursor = state.keys.index(next(iter(defaults)))
                self.states[page] = state
            state = self.states[page]

            def dependencies():
                roots = [k for k in state.keys if k in state.chosen] if modules else self.roots
                return self.graph(roots), roots

            graph = None if single else dependencies
            if terminal():
                answer = _display(title, labels, state, bool(self.index))
            else:
                answer = _line_select(title, labels, state, graph if modules else None)
            self.path.append(page)
        self.index += 1
        return answer

    def options(self, key, specs, defaults):
        labels = {k: v.get("name", k) for k, v in specs.items()}
        selected = self.select(f"{key} · optional features", labels, self.saved_options(key, specs, defaults))
        self.preferences[key] = selected
        return selected



@dataclass
class Selection(Scrollable):
    keys: list[str]
    chosen: set[str]
    single: bool = False
    cursor: int = 0
    top: int = 0
    manual: set = field(default_factory=set)

    def __post_init__(self):
        if self.single and not self.chosen:
            self.cursor = -1

    def handle(self, key, rows):
        if key == 27:
            raise Back
        if key in (ord("q"), 3):
            raise SystemExit("Cancelled.")
        if key in (10, 13, curses.KEY_ENTER):
            if self.single:
                return [self.keys[self.cursor]] if self.cursor >= 0 else None
            return [k for k in self.keys if k in self.chosen]
        if self.cursor < 0:
            if key in (curses.KEY_UP, ord("k"), curses.KEY_END):
                self.cursor = len(self.keys) - 1
            elif key in (curses.KEY_DOWN, ord("j"), curses.KEY_HOME):
                self.cursor = 0
            return
        self.move(key, rows)
        if not self.single:
            if key == ord(" "):
                self.chosen.symmetric_difference_update([self.keys[self.cursor]])
            elif key == ord("a"):
                self.chosen = set(self.keys) - self.manual | (self.chosen & self.manual)
            elif key == ord("n"):
                self.chosen.clear()


def _read_key(screen):
    key = screen.getch()
    if key != 27:
        return key
    # Some terminal emulators send normal-mode arrows even with keypad enabled.
    screen.nodelay(True)
    try:
        prefix = screen.getch()
        if prefix == ord("q"):
            return prefix
        if prefix in (ord("["), ord("O")):
            return {65: curses.KEY_UP, 66: curses.KEY_DOWN, 67: curses.KEY_RIGHT, 68: curses.KEY_LEFT,
                    72: curses.KEY_HOME, 70: curses.KEY_END}.get(screen.getch(), -1)
        if prefix != -1:
            curses.ungetch(prefix)
        return 27
    finally:
        screen.nodelay(False)


def _row(key, label, chosen, plan):
    why = reasons(plan, key) if plan else ""
    marker = "[x]" if key in chosen else "[+]" if why else "[ ]"
    return f"{marker} {label}" + (f"  ← {why}" if why else "")


def _screen(screen, title, labels, state, can_back):
    curses.set_escdelay(80)
    try:
        curses.curs_set(0)
    except curses.error:
        pass
    colors = theme.styles()
    modules = isinstance(state, ModuleTree)
    previous = {}
    size = None
    # On a text console the kernel prints straight onto the screen, and turning that down needs
    # root, which isn't asked for until after the menu. Paint every line each second instead,
    # so a stray kernel message is gone within a second.
    console = progress.on_text_console()
    while True:
        if console:
            previous.clear()
        height, width = screen.getmaxyx()
        if size != (height, width):
            size = (height, width)
            screen.clear()
            screen.refresh()
            previous.clear()
        rows = max(1, height - 5)
        frame = {}

        def line(y, text, role="normal"):
            frame[y] = (text[:width-1].ljust(width-1), role)

        if height < 6 or width < 24:
            line(0, "Resize terminal (q exits)")
        else:
            position = f"{state.cursor + 1}/{len(state.keys)}"
            if state.cursor < 0:
                position = "Move to a choice to continue"
            line(0, f" {title}", "accent")
            if modules:
                auto = len(state.plan.modules) - len(state.roots)
                line(1, f" {position}   [x] {len(state.roots)} selected   [+] {auto} automatic", "muted")
            else:
                line(1, f" {position}", "muted")
            for y, i in enumerate(state.viewport(rows), 2):
                focused = i == state.cursor
                if modules:
                    text, role = state.describe(i)
                else:
                    text = ("(*) " if focused else "( ) ") + labels[state.keys[i]]
                    role = "normal"
                # The highlight bar marks the cursor; no extra column for it.
                line(y, f" {text}", "focus" if focused else role)

            back = "Esc back   " if can_back else ""
            if modules:
                line(height - 3, " " + (state.hint() if state.roots else "Select a module to continue"), "muted")
                row = state.rows[state.cursor]
                keys = " Space toggle   → expand   ← collapse"
                if state.automatic(row):
                    keys = " [+] automatic · edit parent feature"
                if row.option or len(row.path) == 1:
                    keys += "   a all   n none"

                line(height - 2, keys, "accent")
            line(height - 1, f" ↑/↓ move   Enter continue   {back}q quit", "status")

        # ANSI truecolor leaves the terminal's own palette untouched. curses
        # handles raw keys, resizing and restoration of the alternate screen.
        for y in range(height):
            frame.setdefault(y, (" " * (width - 1), "normal"))
            if previous.get(y) != frame[y]:
                text, role = frame[y]
                sys.stdout.write(f"\033[{y+1};1H{colors[role]}{text}\033[0m")
        sys.stdout.flush()
        previous = frame
        # _read_key leaves the screen blocking, so set the wake-up again each time.
        screen.timeout(1000 if console else -1)
        key = _read_key(screen)
        if key == -1:
            continue
        if key in (ord("q"), 3):
            raise SystemExit("Cancelled.")
        if key == 27 and can_back:
            raise Back
        if key == 27 or height < 6 or width < 24:
            continue
        result = state.handle(key, rows)
        if result is not None:
            return result


def _display(*args):
    try:
        return curses.wrapper(_screen, *args)
    except curses.error as exc:
        raise ValueError(f"Unable to initialize terminal ({exc}). Check TERM and terminfo.") from exc
    finally:
        # Terminal emulators put the shell back from their alternate screen. The Linux console has
        # none, so the menu would stay under the plan: wipe it.
        if progress.on_text_console():
            sys.stdout.write("\x1b[H\x1b[2J")
            sys.stdout.flush()


def confirm(can_back):
    if not terminal():
        return input("Go ahead? [y/N] ").strip().lower() == "y"
    prompt = "Go ahead? [y/N · Esc back · q quit] " if can_back else "Go ahead? [y/N] "
    fd = sys.stdin.fileno()
    before = termios.tcgetattr(fd)
    try:
        tty.setcbreak(fd)
        print(prompt, end="", flush=True)
        key = os.read(fd, 1)
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, before)
        print()
    if can_back and key == b"\x1b":
        raise Back
    return key.lower() == b"y"


def _line_select(title, labels, state, graph):
    keys, chosen, single = state.keys, state.chosen, state.single
    while True:
        print(f"\n{title}")
        plan = graph()[0] if graph else None
        if plan:
            chosen.difference_update(plan.required_by)
            keys = plan.independent(state.keys)
        for i, key in enumerate(keys, 1):
            print(f"  {i:2} {_row(key, labels[key], chosen, plan)}")
        automatic = set(plan.modules) - chosen if plan else set()
        prompt = "Number" if single else "Toggle numbers, a = all, n = none"
        if not single or chosen:
            prompt += ", Enter = accept"
        answer = input(prompt + ", q = cancel > ").strip()
        if answer == "q":
            raise SystemExit("Cancelled.")
        if not answer:
            if chosen or not single:
                return [k for k in keys if k in chosen]
            continue
        if not single and answer in ("a", "n"):
            kept = chosen & state.manual if answer == "a" else set()
            chosen.clear()
            if answer == "a":
                chosen.update(set(keys) - automatic - state.manual | kept)
            continue
        parts = answer.replace(",", " ").split()
        if not parts or not all(p.isdecimal() and 1 <= int(p) <= len(keys) for p in parts):
            print("Invalid selection")
            continue
        if single:
            if len(parts) == 1:
                state.cursor = int(parts[0]) - 1
                return [keys[state.cursor]]
            continue
        chosen.symmetric_difference_update({keys[int(p) - 1] for p in parts} - automatic)
