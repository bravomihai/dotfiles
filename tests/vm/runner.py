"""Select independent scenarios and manage one disposable baseline per distribution."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time

from . import guest, images

SCENARIOS = ("install", "sync", "recovery", "desktop", "boot")
DISTROS = tuple(images.IMAGES)


def arguments(argv=None):
    cli = argparse.ArgumentParser(description="Test this working tree in disposable KVM guests. Defaults to all scenarios and distributions.",
                                  allow_abbrev=False)
    cli.add_argument("scenario", choices=SCENARIOS, nargs="?")
    cli.add_argument("-d", "--distro", choices=DISTROS)
    cli.add_argument("--debug", action="store_true", help="open an SSH shell with a private VNC console before cleanup")
    args = cli.parse_args(argv)
    if args.debug and not args.distro:
        cli.error("--debug requires --distro")
    return args


def parallelism(count):
    mem = next(int(line.split()[1]) for line in Path("/proc/meminfo").read_text().splitlines()
               if line.startswith("MemAvailable:"))
    return max(1, min(count, len(os.sched_getaffinity(0)) // 2, (mem // 1024 - 1536) // 4608))


def sources():
    names = subprocess.check_output(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                                    cwd=guest.ROOT).split(b"\0")
    return b"".join(n + b"\0" for n in names if n and os.path.lexists(guest.ROOT / os.fsdecode(n)))


class Results:
    def __init__(self, path, distros, scenarios):
        self.path = path
        self.lock = threading.Lock()
        self.start = time.monotonic()
        self.rows = {s: {d: {"status": "WAIT"} for d in distros} for s in ("provision", *scenarios)}
        self.meta = {"schema_version": 1, "commit": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=guest.ROOT, text=True).strip(),
            "dirty": bool(subprocess.check_output(["git", "status", "--porcelain"], cwd=guest.ROOT)),
            "images": {d: images.IMAGES[d][2] for d in distros}, "results": self.rows}

    def update(self, distro, stage, status, seconds=0, detail=""):
        with self.lock:
            self.rows[stage][distro] = dict(status=status, seconds=round(seconds, 2), detail=detail)
            self.meta["elapsed"] = round(time.monotonic() - self.start, 2)
            tmp = self.path / "result.tmp"
            tmp.write_text(json.dumps(self.meta, indent=2) + "\n")
            tmp.replace(self.path / "result.json")
            print(f"{distro:9} {stage:11} {status:5} {detail}", flush=True)

    def summary(self):
        print("\n" + " " * 13 + "".join(f"{d:10}" for d in self.rows["provision"]))
        for stage, row in self.rows.items():
            print(f"{stage:13}" + "".join(f"{c['status']:10}" for c in row.values()))
        print(f"\n{time.monotonic() - self.start:.0f}s · {self.path / 'result.json'}")
        return int(any(c["status"] in ("FAIL", "WAIT", "RUN") for row in self.rows.values() for c in row.values()))


def probe(vm, scenario, phase):
    command = f"cd dotfiles && python3 -B -u tests/vm/probe.py {scenario} {phase}"
    code = vm.remote(command, check=False, timeout=1800)
    if code not in (0, 77):
        raise RuntimeError(f"{scenario} {phase} failed. Inspect {vm.out / 'run.log'}")
    return code


def exercise(vm, scenario):
    code = probe(vm, scenario, "run")
    if not code and scenario in ("install", "desktop"):
        vm.reboot()
        code = probe(vm, scenario, "after_reboot")
    if not code and scenario == "boot":
        for name in ("kernel", "test.img"):
            with (vm.work / name).open("wb") as stream:
                vm.remote(f"sudo -n cat /tmp/{name}", output=stream, timeout=120)
        guest.run([guest.ROOT / "tests/boot-openrgb.sh", vm.work / "kernel", vm.work / "test.img"],
                  log=vm.log, timeout=150)
    if scenario == "desktop" and not code:
        with (vm.out / "desktop.png").open("wb") as stream:
            vm.remote("cat ~/desktop.png", output=stream)
    notes = [line[5:] for line in vm.log.read_text(errors="replace").splitlines() if line.startswith("LAB: ")]
    return ("SKIP" if code else "PASS"), " ".join(notes)


def scenario_run(work, base, out, scenario, debug):
    disk = work / "scenario.qcow2"
    try:
        guest.overlay(base, disk, out / "run.log")
        with guest.Guest(work, disk, out, debug) as vm:
            try:
                return exercise(vm, scenario)
            finally:
                if not guest.STOP.is_set():
                    try:
                        vm.collect()
                    finally:
                        if debug:
                            vm.inspect()
    finally:
        disk.unlink(missing_ok=True)


def worker(distro, scenarios, debug, results, files):
    stage = "provision"
    root = results.path / distro
    start = time.monotonic()
    results.update(distro, stage, "RUN")
    try:
        out = root / stage
        out.mkdir(parents=True)
        base_image = images.fetch(distro)
        with tempfile.TemporaryDirectory(prefix=f"lab-{distro}-", dir=images.CACHE) as tmp:
            work = Path(tmp)
            base = work / "baseline.qcow2"
            guest.seed(work, out / "run.log")
            guest.overlay(base_image, base, out / "run.log")
            with guest.Guest(work, base, out) as vm:
                vm.provision(distro, files)
            results.update(distro, stage, "PASS", time.monotonic() - start)
            for stage in scenarios:
                if guest.STOP.is_set():
                    break
                out = root / stage
                out.mkdir()
                start = time.monotonic()
                results.update(distro, stage, "RUN")
                try:
                    status, detail = scenario_run(work, base, out, stage, debug)
                except Exception as exc:
                    status, detail = "FAIL", str(exc)
                results.update(distro, stage, status, time.monotonic() - start, detail)
    except Exception as exc:
        results.update(distro, stage, "FAIL", time.monotonic() - start, str(exc))
        for name in scenarios:
            if results.rows[name][distro]["status"] == "WAIT":
                results.update(distro, name, "SKIP", detail="Provisioning failed")


def main(argv=None):
    args = arguments(argv)
    distros = [args.distro] if args.distro else DISTROS
    scenarios = [args.scenario] if args.scenario else SCENARIOS
    required = ["git", "ssh", "ssh-keygen", "curl", "rsync", "cloud-localds", "qemu-system-x86_64", "qemu-img"]
    if "boot" in scenarios:
        required.append("cpio")
    missing = [exe for exe in required if not shutil.which(exe)]
    if not os.access("/dev/kvm", os.R_OK | os.W_OK):
        missing.append("access to /dev/kvm")
    if missing:
        sys.exit("Missing " + ", ".join(missing))
    if args.debug and not sys.stdin.isatty():
        sys.exit("--debug needs a terminal for the guest shell")
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: guest.STOP.set())
    root = images.CACHE / "reports"
    root.mkdir(exist_ok=True, parents=True)
    path = Path(tempfile.mkdtemp(prefix=time.strftime("%Y%m%d-%H%M%S-"), dir=root))
    results = Results(path, distros, scenarios)
    files = sources()
    print(f"Reports in {path}", flush=True)
    with ThreadPoolExecutor(max_workers=parallelism(len(distros))) as pool:
        jobs = [pool.submit(worker, d, scenarios, args.debug, results, files) for d in distros]
        for job in jobs:
            job.result()
    status = results.summary()
    return 130 if guest.STOP.is_set() else status
