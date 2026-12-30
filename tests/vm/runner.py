"""Select independent scenarios and manage one disposable baseline per distribution."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import threading
import time

from . import guest, images

SCENARIOS = ("install", "sync", "recovery", "desktop", "boot", "hibernate")
DISTROS = tuple(images.IMAGES)


def arguments(argv=None):
    cli = argparse.ArgumentParser(description="Test this working tree in disposable guests. Defaults to every scenario on the native (KVM) distributions; name debian-arm64 with -d for the emulated arm64 guest.",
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
    # Freeze the working tree once. Later edits must not change slower guests.
    content = io.BytesIO()
    with tarfile.open(fileobj=content, mode="w:gz", compresslevel=3) as archive:
        for entry in sorted(set(names) - {b""}):
            name = os.fsdecode(entry)
            path = guest.ROOT / name
            if path.is_file() or path.is_symlink():
                archive.add(path, arcname=name, recursive=False)
    return content.getvalue()


def checkout():
    """The tested commit and whether the tree differed from it; null for a tree without Git metadata (a tarball)."""
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=guest.ROOT, capture_output=True, text=True)
    if head.returncode:
        return {"commit": None, "dirty": None}
    status = subprocess.run(["git", "status", "--porcelain"], cwd=guest.ROOT, capture_output=True, text=True)
    return {"commit": head.stdout.strip(), "dirty": bool(status.stdout)}


class Results:
    def __init__(self, path, distros, scenarios):
        self.path = path
        self.lock = threading.Lock()
        self.start = time.monotonic()
        self.rows = {s: {d: {"status": "WAIT"} for d in distros} for s in ("provision", *scenarios)}
        self.meta = {"schema_version": 1, **checkout(),
                     "images": {d: images.IMAGES[d][2] for d in distros}, "results": self.rows}

    def update(self, distro, stage, status, seconds=0, detail=""):
        with self.lock:
            self.rows[stage][distro] = dict(status=status, seconds=round(seconds, 2), detail=detail)
            self.meta["elapsed"] = round(time.monotonic() - self.start, 2)
            tmp = self.path / "result.tmp"
            tmp.write_text(json.dumps(self.meta, indent=2) + "\n")
            tmp.replace(self.path / "result.json")
            elapsed = f"{seconds:.1f}s" if seconds else ""
            print(f"{distro:12} {stage:11} {status:5} {elapsed:7} {detail}", flush=True)

    def summary(self):
        print("\n" + " " * 13 + "".join(f"{d:13}" for d in self.rows["provision"]))
        for stage, row in self.rows.items():
            print(f"{stage:13}" + "".join(f"{c['status']:13}" for c in row.values()))
        print(f"\n{time.monotonic() - self.start:.0f}s · {self.path / 'result.json'}")
        return int(any(c["status"] in ("FAIL", "WAIT", "RUN") for row in self.rows.values() for c in row.values()))


def probe(vm, scenario, phase):
    # In-guest timeouts scale with the guest's emulation slowdown, like the host's own.
    command = f"cd dotfiles && LAB_SLOWDOWN={vm.slowdown} python3 -B -u tests/vm/probe.py {scenario} {phase}"
    code = vm.remote(command, check=False, timeout=1800)
    if code not in (0, 77):
        lines = vm.log.read_text(errors="replace").strip().splitlines()
        reason = lines[-1][:240] if lines else f"exit {code}"
        raise RuntimeError(f"{scenario} {phase} failed ({reason}). Inspect {vm.out / 'run.log'}")
    return code


def hibernate_hardware(work, log):
    """UEFI with its own variables, and an empty disk for the swap."""
    pair = images.ovmf()
    if pair is None:
        raise RuntimeError("No x86_64 UEFI firmware found (Arch and Fedora: edk2-ovmf, Debian: ovmf)")
    shutil.copyfile(pair[1], work / "vars.fd")
    swap = work / "swap.qcow2"
    swap.unlink(missing_ok=True)
    guest.run(["qemu-img", "create", "-q", "-f", "qcow2", swap, "10G"], log=log)
    return ["-drive", f"if=pflash,format=raw,readonly=on,file={pair[0]}",
            "-drive", f"if=pflash,format=raw,file={work / 'vars.fd'}",
            "-drive", f"file={swap},if=none,id=swap,format=qcow2", "-device", "virtio-blk-pci,drive=swap,serial=labswap"]


def hibernate(vm):
    def later(command):
        # From a timer, so the SSH session is over before the guest sleeps.
        vm.remote(f"sudo -n systemd-run --on-active=2 {command}")

    before = vm.boot_id()
    later("systemctl suspend-then-hibernate")
    vm.wait(lambda: "suspended" in vm.command("info status"), 60, "suspend")
    # Longer than the lab's 15 s delay: on unencrypted swap it has to stay suspended.
    guest.STOP.wait(30)
    if vm.process.poll() is not None or "suspended" not in vm.command("info status"):
        raise RuntimeError("The guest left suspend on unencrypted swap")
    vm.command("system_wakeup")
    vm.ready()
    if vm.boot_id() != before:
        raise RuntimeError("The guest rebooted instead of waking up")
    probe(vm, "hibernate", "encrypt")
    vm.reboot()
    probe(vm, "hibernate", "ready")
    for command in ("/etc/dotfiles/hibernate", "systemctl suspend-then-hibernate"):
        before = vm.boot_id()
        later(command)
        try:
            vm.powered_off()
        except TimeoutError:
            vm.remote("sudo -n journalctl -b --no-pager -n 80 -u systemd-logind -u 'systemd-*hibernate*' -u 'run-*'; "
                      "sudo -n journalctl -b -k --no-pager -n 40 -g 'PM:|rtc'; cat /proc/driver/rtc", check=False)
            raise
        vm.start()
        if vm.boot_id() != before:
            raise RuntimeError(f"{command}: the session was lost")
    return probe(vm, "hibernate", "done")


def exercise(vm, scenario):
    code = probe(vm, scenario, "run")
    if not code and scenario in ("install", "desktop"):
        vm.reboot()
        code = probe(vm, scenario, "after_reboot")
    if not code and scenario == "hibernate":
        code = hibernate(vm)
    if not code and scenario == "boot":
        for name in ("kernel", "test.img"):
            with (vm.work / name).open("wb") as stream:
                vm.remote(f"sudo -n cat /tmp/{name}", output=stream, timeout=120)
        guest.run([guest.ROOT / "tests/boot-openrgb.sh", vm.work / "kernel", vm.work / "test.img"],
                  log=vm.log, timeout=150)
        with vm.log.open("a") as log:
            print("LAB: Both I2C drivers live before OpenRGB loaded the test profile.", file=log)
    if scenario == "desktop" and not code:
        with (vm.out / "desktop.png").open("wb") as stream:
            vm.remote("cat ~/desktop.png", output=stream)
    notes = [line[5:] for line in vm.log.read_text(errors="replace").splitlines() if line.startswith("LAB: ")]
    return ("SKIP" if code else "PASS"), " ".join(notes)


def scenario_run(work, base, out, scenario, debug, distro):
    disk = work / "scenario.qcow2"
    try:
        guest.overlay(base, disk, out / "run.log")
        # The other distros skip the scenario, so they don't need its hardware.
        extra = hibernate_hardware(work, out / "run.log") if scenario == "hibernate" and distro == "arch" else ()
        with guest.Guest(work, disk, out, debug, images.arch(distro), images.slowdown(distro), extra) as vm:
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
            with guest.Guest(work, base, out, arch=images.arch(distro), slowdown=images.slowdown(distro)) as vm:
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
                    status, detail = scenario_run(work, base, out, stage, debug, distro)
                except Exception as exc:
                    status, detail = "FAIL", str(exc)
                results.update(distro, stage, status, time.monotonic() - start, detail)
    except Exception as exc:
        results.update(distro, stage, "FAIL", time.monotonic() - start, str(exc))
        for name in scenarios:
            if results.rows[name][distro]["status"] == "WAIT":
                results.update(distro, name, "SKIP", detail="Provisioning failed")


def host_packages(arches):
    """The Testing module's packages this run needs that the host lacks, in the host's own names.

    That module is the one list of lab prerequisites; the installer installs it, this only checks it."""
    sys.path.insert(0, str(guest.ROOT / "installer"))
    import bootstrap
    from catalog import catalog
    item = catalog(guest.ROOT)["testing"]
    wanted = list(item["packages"])
    if "aarch64" in arches:
        wanted += item["options"]["arm64"]["packages"]
    backend = bootstrap.detect()
    if backend is None:
        print("Unknown package manager: make sure the equivalents of these are installed: " + ", ".join(wanted),
              file=sys.stderr)
        return []
    return backend.missing([backend.name_for(p, item.get("package_names", {})) for p in wanted])


def main(argv=None):
    args = arguments(argv)
    distros = [args.distro] if args.distro else images.DEFAULT
    scenarios = [args.scenario] if args.scenario else SCENARIOS
    arches = {images.arch(d) for d in distros}
    missing = host_packages(arches)
    if missing:
        sys.exit(f"Missing host packages: {', '.join(missing)}. "
                 "Install them with ./install.sh testing (Development → Testing (VM lab) in the menu).")
    problems = []
    if "x86_64" in arches and not os.access("/dev/kvm", os.R_OK | os.W_OK):
        problems.append("access to /dev/kvm")
    if "aarch64" in arches and images.firmware() is None:
        problems.append("arm64 UEFI firmware in a known place (" + ", ".join(images.FIRMWARE) + ")")
    if problems:
        sys.exit("Missing " + ", ".join(problems))
    if args.debug and not sys.stdin.isatty():
        sys.exit("--debug needs a terminal for the guest shell")
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: guest.STOP.set())
    root = images.CACHE / "reports"
    root.mkdir(exist_ok=True, parents=True)
    path = Path(tempfile.mkdtemp(prefix=time.strftime("%Y%m%d-%H%M%S-"), dir=root))
    results = Results(path, distros, scenarios)
    files = sources()
    results.meta["archive_sha256"] = hashlib.sha256(files).hexdigest()
    print(f"Reports in {path}", flush=True)
    with ThreadPoolExecutor(max_workers=parallelism(len(distros))) as pool:
        jobs = [pool.submit(worker, d, scenarios, args.debug, results, files) for d in distros]
        for job in jobs:
            job.result()
    for stage, row in results.rows.items():
        for distro, cell in row.items():
            if cell["status"] in ("WAIT", "RUN"):
                results.update(distro, stage, "SKIP", detail="Cancelled")
    status = results.summary()
    return 130 if guest.STOP.is_set() else status
