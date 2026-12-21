"""Guest-only scenario entry point. Refuse accidental execution on a workstation."""
import importlib
from pathlib import Path
import subprocess
import sys


def main():
    if Path.home() != Path("/home/tester") or Path.cwd() != Path.home() / "dotfiles":
        sys.exit("This test needs a disposable lab guest")
    subprocess.run(["sudo", "-n", "grep", "-qx", "dotfiles-test-lab",
                    "/sys/class/dmi/id/product_serial"], check=True)
    name, phase = sys.argv[1:]
    scenario = importlib.import_module("scenarios." + name)
    getattr(scenario, phase)()


if __name__ == "__main__":
    main()
