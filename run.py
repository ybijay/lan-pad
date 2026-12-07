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


PIP_INDEX = "https://pypi.org/pypi/pip/json"


def has_pip() -> bool:
    return subprocess.call(
        [str(venv_python()), "-c", "import pip"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    ) == 0


def bootstrap_pip() -> None:
    """Install pip into the environment from its wheel on PyPI (pip can run from its own wheel)."""
    import json
    import urllib.request

    with urllib.request.urlopen(PIP_INDEX, timeout=60) as resp:
        files = json.load(resp)["urls"]
    wheel = next(f for f in files if f["filename"].endswith(".whl"))
    path = VENV / wheel["filename"]
    with urllib.request.urlopen(wheel["url"], timeout=120) as resp:
        data = resp.read()
    if hashlib.sha256(data).hexdigest() != wheel["digests"]["sha256"]:
        raise RuntimeError("downloaded pip did not match its checksum")
    path.write_bytes(data)
    try:
        cmd = [str(venv_python()), str(path / "pip"), "install", "-q", "--disable-pip-version-check", str(path)]
        if subprocess.call(cmd) != 0:
            raise RuntimeError("installing pip failed")
    finally:
        path.unlink(missing_ok=True)


def make_venv() -> None:
    import shutil
    import venv

    say(f"First run: setting up a private environment in {VENV.name}/ ...")
    try:
        venv.create(VENV, with_pip=True, clear=VENV.exists())
        return
    except Exception as exc:
        first_error = exc
    # Debian and Ubuntu ship Python without `ensurepip` unless python3-venv is
    # installed (which needs sudo). Make the environment without pip, then
    # fetch pip from PyPI, so no system package or password is needed.
    say("This Python has no built-in pip installer; fetching pip from PyPI instead ...")
    try:
        venv.create(VENV, with_pip=False, clear=True)
        bootstrap_pip()
    except Exception as exc:
        shutil.rmtree(VENV, ignore_errors=True)  # start clean next time
        hint = ""
        if sys.platform.startswith("linux"):
            ver = f"{sys.version_info.major}.{sys.version_info.minor}"
            hint = f"\n  On Ubuntu/Debian you can instead run: sudo apt install python{ver}-venv"
        sys.exit(f"[lanpad] Couldn't create the environment: {first_error}; then: {exc}{hint}")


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
    if not venv_python().exists() or not has_pip():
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
