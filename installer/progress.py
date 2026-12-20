"""How a run looks while it applies: one line per step, everything else in a log.

Each step shows a spinner or a bar (a plain line when the output isn't a
terminal); every command's output goes to $XDG_STATE_HOME/dotfiles/logs.
"""
from collections import deque
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
import os
import re
import shutil
import subprocess
import sys
import termios
import threading
import time


def glyphs(term=None):
    """Drawing characters. The Linux text console's fonts lack box drawing and braille
    (every missing glyph shows as the same block, so a bar looks full), so it gets ASCII."""
    term = os.environ.get("TERM", "") if term is None else term
    if term == "linux":
        return {"spin": "|/-\\", "done": "+", "fail": "x", "part": "~", "full": "#", "empty": "-", "rest": ".",
                "closed": ">", "open": "v"}
    return {"spin": "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏", "done": "✓", "fail": "✗", "part": "◐", "full": "━", "empty": "╌", "rest": "·",
            "closed": "▸", "open": "▾"}


GLYPHS = glyphs()
TAIL = 20
KEEP_LOGS = 20


class StepFailed(ValueError):
    """A command inside a step failed; the message names the step and the log."""


class Reporter:
    def __init__(self, log=None, stream=None, capture=True):
        # capture=False only for the unconfigured default: commands outside an apply run print as usual.
        self.capture = capture
        self.stream = stream or sys.stdout
        self.live = self.stream.isatty()
        self.log_path = log
        self.log = None
        self.notes = []
        self.step = None
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None

    # -- messages ---------------------------------------------------------
    def say(self, text):
        """Something the person should see once, printed after the steps."""
        self._write_log(text)
        if self.capture:
            self.notes.append(text)
        else:
            print(text, file=self.stream, flush=True)

    def finish(self, error=None):
        self._write_log(f"Result: failed: {error}" if error else "Result: ok")
        for text in self.notes:
            print(text, file=self.stream)
        self.notes.clear()
        if self.log:
            self.log.close()
            self.log = None
            if error:
                print(f"Full log: {self.log_path}", file=self.stream)

    def _write_log(self, text):
        if self.log_path is None:
            return
        if self.log is None:
            self.log_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            self.log = self.log_path.open("a")
        self.log.write(text.rstrip("\n") + "\n")
        self.log.flush()

    # -- steps ------------------------------------------------------------
    @contextmanager
    def stage(self, title):
        step = Step(self, title)
        self.step = step
        self._write_log(f"==> {title}")
        self._stop.clear()
        self._thread = threading.Thread(target=self._spin, daemon=True) if self.live else None
        if self._thread:
            self._thread.start()
        try:
            yield step
        except BaseException:
            self._end(step, ok=False)
            raise
        self._end(step, ok=True)

    def _end(self, step, ok):
        self._stop.set()
        if self._thread:
            self._thread.join()
        self.step = None
        mark = GLYPHS["done"] if ok else GLYPHS["fail"]
        line = f" {mark} {step.title:<16} {step.summary()}".rstrip()
        clear = "\r\x1b[2K" if self.live else ""
        # The screen gets one total at the end; each step's time goes to the log.
        self._write_log(f"<== {step.title}: {'ok' if ok else 'failed'} after {elapsed(time.monotonic() - step.started)}")
        with self._lock:
            print(f"{clear}{line}", file=self.stream, flush=True)

    def _spin(self):
        frame = 0
        while not self._stop.wait(0.1):
            step = self.step
            if step is None:
                continue
            width = shutil.get_terminal_size((80, 24)).columns
            spin = GLYPHS["spin"]
            line = f" {spin[frame % len(spin)]} {step.title:<16} {step.render()}"
            frame += 1
            with self._lock:
                self.stream.write("\r\x1b[2K" + line[:width - 1])
                self.stream.flush()

    # -- commands ---------------------------------------------------------
    def run(self, args, parse=None, **kwargs):
        if not self.capture:
            subprocess.run(args, check=True, **kwargs)
            return
        self._write_log("$ " + " ".join(map(str, args)))
        tail = deque(maxlen=TAIL)
        env = dict(kwargs.pop("env", None) or os.environ, DEBIAN_FRONTEND="noninteractive")
        with subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, text=True, errors="replace",
                              env=env, **kwargs) as proc:
            for line in proc.stdout:
                line = line.rstrip("\n")
                self._write_log(line)
                tail.append(line)
                if parse and self.step:
                    parse(self.step, line)
        self._write_log(f"exit {proc.returncode}")
        if proc.returncode:
            with self._lock:
                self.stream.write("\r\x1b[2K" if self.live else "")
                for line in tail:
                    print(f"   │ {line}", file=self.stream)
                self.stream.flush()
            title = self.step.title if self.step else "Command"
            raise StepFailed(f"{title} failed: {Path(str(args[0])).name}"
                             f"{' ' + str(args[1]) if len(args) > 1 else ''} exited {proc.returncode}."
                             f" Full log: {self.log_path}")


class Step:
    def __init__(self, reporter, title):
        self.reporter = reporter
        self.title = title
        self.started = time.monotonic()
        self.done = 0
        self.total = None
        self.fraction = None
        self.detail = ""

    def count(self, done, total=None):
        self.done = done
        if total is not None:
            self.total = total

    def advance(self, n=1):
        self.done += n

    def render(self):
        parts = []
        fraction = self.fraction
        if fraction is None and self.total:
            fraction = min(self.done / self.total, 1)
        if self.total:
            parts.append(f"{self.done}/{self.total}".rjust(2 * len(str(self.total)) + 1))
        if fraction is not None:
            filled = round(fraction * 20)
            parts.append(GLYPHS["full"] * filled + GLYPHS["empty"] * (20 - filled))
        if self.detail:
            parts.append(self.detail)
        return "  ".join(parts)

    def summary(self):
        if self.total:
            return f"{self.total}/{self.total}" if self.done >= self.total else f"{self.done}/{self.total}"
        return self.detail if self.detail and not self.detail.endswith("…") else ""


def elapsed(seconds):
    seconds = int(seconds)
    return f"{seconds // 60}m{seconds % 60:02d}s" if seconds >= 60 else f"{seconds}s"


# -- package-manager output parsers ----------------------------------------
PACMAN_TOTAL = re.compile(r"^Packages? \((\d+)\)")
PACMAN_FETCH = re.compile(r"^ \S+ downloading\.\.\.$")
PACMAN_APPLY = re.compile(r"^(installing|upgrading|reinstalling|downgrading) \S+\.\.\.$")
APT_STATUS = re.compile(r"(dlstatus|pmstatus):[^:]*:([\d.]+):")


def parse_pacman(step, line):
    if match := PACMAN_TOTAL.match(line):
        step.count(0, int(match[1]))
        step.detail = "downloading"
    elif PACMAN_FETCH.match(line) and step.detail == "downloading":
        step.advance()
    elif PACMAN_APPLY.match(line):
        if step.detail != "installing":
            step.detail, step.done = "installing", 0
        step.advance()


def parse_apt(step, line):
    if match := APT_STATUS.search(line):
        step.detail = "downloading" if match[1] == "dlstatus" else "installing"
        step.fraction = min(float(match[2]) / 100, 1)
        if step.total and step.detail == "installing":
            step.done = int(step.fraction * step.total)


DNF_COUNTER = re.compile(r"^\[\s*(\d+)/(\d+)\]\s*(\w+)")


def parse_dnf(step, line):
    """dnf5 numbers both its download and its transaction lines: [ 12/208] Installing …"""
    if match := DNF_COUNTER.match(line):
        step.count(int(match[1]), int(match[2]))
        step.fraction = None
        verb = match[3].lower()
        # Download lines start with the package name instead of a verb.
        step.detail = verb if verb.endswith("ing") else "downloading"


def parse_lines(step, line):
    """No machine-readable progress (dnf, yay, makepkg): just show we're alive."""
    step.detail = line.strip()[:40] + "…" if line.strip() else step.detail


# -- the process-wide reporter ---------------------------------------------
current = Reporter(capture=False)


def configure(state=None, plan=()):
    """Set up this run's reporter and its log under <state>/logs (latest.log points at it).

    The log starts with the command and the full plan, so a person or an agent
    can read what was asked, what ran and how it ended without the terminal.
    """
    global current
    log = None
    if state is not None:
        logs = Path(state) / "logs"
        stamp = datetime.now().strftime("%Y%m%dT%H%M%S%f")
        log = logs / f"install-{stamp}.log"
        if logs.is_dir():
            for old in sorted(logs.glob("install-*.log"))[:-KEEP_LOGS + 1]:
                old.unlink()
    current = Reporter(log)
    if log is not None:
        current._write_log(f"# {datetime.now().isoformat(timespec='seconds')} {' '.join(sys.argv)}")
        for line in plan:
            current._write_log(line)
        latest = log.parent / "latest.log"
        latest.unlink(missing_ok=True)
        latest.symlink_to(log.name)
    return current


_sudo_warm = False


def sudo_keepalive():
    """Ask for the sudo password once, at the start, and keep it warm. Later calls do nothing."""
    global _sudo_warm
    if _sudo_warm:
        return
    subprocess.run(["sudo", "-v"], check=True)
    _sudo_warm = True

    def refresh():
        while True:
            time.sleep(60)
            subprocess.run(["sudo", "-n", "-v"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    threading.Thread(target=refresh, daemon=True).start()


def on_text_console(fd=1):
    """Whether output goes to a Linux console (screen or serial line), which the kernel also prints to."""
    try:
        name = os.ttyname(fd)
    except OSError:
        return False
    return re.fullmatch(r"/dev/(tty\d+|ttyS\d+|console)", name) is not None


@contextmanager
def quiet_console(printk=Path("/proc/sys/kernel/printk"), run=subprocess.run):
    """Keep kernel messages off the text console while the steps run, then restore the level.
    Package scripts load modules and restart services, and the kernel writes those lines straight
    onto the screen, past any redirect. They still reach the kernel log (journalctl -k)."""
    try:
        level = printk.read_text().split()[0]
    except (OSError, IndexError):
        level = None
    quiet = None
    if level and int(level) > 1 and on_text_console():
        quiet = run(["sudo", "-n", "dmesg", "-n", "1"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        yield
    finally:
        if quiet is not None and quiet.returncode == 0:
            run(["sudo", "-n", "dmesg", "-n", level], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


@contextmanager
def hold_keys(fd=0):
    """While the steps run, keys you press don't echo (Enter would push the progress line down)
    and are thrown away at the end instead of landing in the shell. Ctrl+C still works."""
    try:
        old = termios.tcgetattr(fd)
    except (termios.error, OSError, ValueError):
        yield
        return
    new = termios.tcgetattr(fd)
    new[3] &= ~(termios.ECHO | termios.ICANON)
    termios.tcsetattr(fd, termios.TCSANOW, new)
    try:
        yield
    finally:
        termios.tcflush(fd, termios.TCIFLUSH)
        termios.tcsetattr(fd, termios.TCSADRAIN, old)

