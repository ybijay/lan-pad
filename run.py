#!/usr/bin/env python3
"""Start LAN Pad with nothing but Python.

    python run.py            (Windows: py run.py)
    python run.py --pin 1234

The first run creates a private environment in `.venv` next to this file and
installs LAN Pad's few dependencies into it (this needs internet once). Later
runs start straight away. Nothing is installed anywhere else on the system;
delete the folder to remove everything except your cards, which live in the
usual data folder (see README).

Uses only the standard library, and works on Windows, macOS and Linux.
"""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
VENV = HERE / ".venv"
STAMP = VENV / "lanpad-deps.txt"
MIN_PYTHON = (3, 10)


def say(msg: str) -> None:
    print(f"[lanpad] {msg}", flush=True)


def venv_python() -> Path:
    if os.name == "nt":
        return VENV / "Scripts" / "python.exe"
    return VENV / "bin" / "python"


def dependencies() -> list[str]:
    """Read the dependency list from pyproject.toml (no tomllib on Python 3.10)."""
    text = (HERE / "pyproject.toml").read_text(encoding="utf-8")
    block = re.search(r"^dependencies\s*=\s*\[(.*?)^\]", text, re.S | re.M)
    if not block:
        sys.exit("[lanpad] Couldn't read dependencies from pyproject.toml")
    return re.findall(r'"([^"]+)"', block.group(1))


def make_venv() -> None:
    import venv

    say(f"First run: setting up a private environment in {VENV.name}/ ...")
    try:
        venv.create(VENV, with_pip=True, clear=VENV.exists())
    except Exception as exc:  # Debian/Ubuntu ship venv without ensurepip
        hint = ""
        if sys.platform.startswith("linux"):
            ver = f"{sys.version_info.major}.{sys.version_info.minor}"
            hint = f"\n  On Ubuntu/Debian, run: sudo apt install python3-venv  (or python{ver}-venv)"
        sys.exit(f"[lanpad] Couldn't create the environment: {exc}{hint}")


def install(deps: list[str], digest: str) -> None:
    say("Installing LAN Pad's dependencies (needs internet, about a minute) ...")
    cmd = [str(venv_python()), "-m", "pip", "install", "--disable-pip-version-check", "-q", *deps]
    if subprocess.call(cmd) != 0:
        sys.exit("[lanpad] Installing dependencies failed. Check your internet connection and try again.")
    STAMP.write_text(digest, encoding="utf-8")
    say("Ready.")


def main() -> int:
    if sys.version_info < MIN_PYTHON:
        sys.exit(f"[lanpad] Python {MIN_PYTHON[0]}.{MIN_PYTHON[1]} or newer is needed; this is {sys.version.split()[0]}.")

    deps = dependencies()
    digest = hashlib.sha256("\n".join(deps).encode()).hexdigest()
    if not venv_python().exists():
        make_venv()
    if not STAMP.exists() or STAMP.read_text(encoding="utf-8").strip() != digest:
        install(deps, digest)

    # Run straight from the source folder, so updating the folder updates LAN Pad.
    env = dict(os.environ)
    src = str(HERE / "src")
    env["PYTHONPATH"] = src + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    cmd = [str(venv_python()), "-m", "lanpad", *sys.argv[1:]]
    try:
        return subprocess.call(cmd, env=env)
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
