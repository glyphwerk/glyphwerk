"""Building a decomp project with ``make``, only when the user presses the button.

Nothing here runs on its own: :class:`BuildJob` starts exactly one ``make`` in the project folder after an explicit
call, keeps the last lines of its output, can be stopped, and afterwards names the ``.gba`` files the build wrote.
The command is ``make`` plus an optional target and ``-j``; both are checked, nothing else is passed to the shell
(there is no shell).

``make`` is taken from ``GLYPHWERK_MAKE`` (path to the executable), then from ``PATH``, then from the usual MSYS2
place on Windows.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import threading
import time
from collections import deque
from pathlib import Path

TARGET = re.compile(r"[A-Za-z0-9_.-]{1,40}")
MSYS2 = (Path("C:/msys64/usr/bin/make.exe"), Path("C:/devkitPro/msys2/usr/bin/make.exe"))


def find_make() -> str | None:
    env = os.environ.get("GLYPHWERK_MAKE", "").strip()
    if env:
        return env if Path(env).is_file() else None
    found = shutil.which("make")
    if found:
        return found
    for p in MSYS2:
        if p.is_file():
            return str(p)
    return None


def command(make: str, target: str = "", jobs: int = 0) -> list[str]:
    cmd = [make]
    if target:
        if not TARGET.fullmatch(target) or target.startswith("-"):
            raise ValueError("Ziel nur aus Buchstaben, Ziffern, Punkt, Strich und Unterstrich")
        cmd.append(target)
    jobs = int(jobs or 0)
    if jobs:
        if not 1 <= jobs <= 64:
            raise ValueError("-j zwischen 1 und 64")
        cmd.append(f"-j{jobs}")
    return cmd


class BuildJob:
    """One ``make`` run in ``root``."""

    def __init__(self, root: Path, cmd: list[str]):
        self.root, self.cmd = Path(root), list(cmd)
        self.log: deque[str] = deque(maxlen=4000)
        self.proc: subprocess.Popen | None = None
        self.started = 0.0
        self.ended = 0.0
        self.returncode: int | None = None
        self.stopped = False
        self._roms_before: dict[str, float] = {}

    def _roms(self) -> dict[str, float]:
        return {p.name: p.stat().st_mtime for p in self.root.glob("*.gba")}

    def start(self, popen=subprocess.Popen) -> None:
        self._roms_before = self._roms()
        self.started = time.time()
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self.proc = popen(self.cmd, cwd=str(self.root), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          stdin=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace", bufsize=1,
                          creationflags=flags)
        threading.Thread(target=self._read, name="decomp-make", daemon=True).start()

    def _read(self) -> None:
        assert self.proc is not None
        for line in self.proc.stdout:
            self.log.append(line.rstrip("\n"))
        self.returncode = self.proc.wait()
        self.ended = time.time()

    @property
    def running(self) -> bool:
        return self.proc is not None and self.returncode is None

    def stop(self) -> None:
        if self.running:
            self.stopped = True
            self.proc.terminate()

    def new_roms(self) -> list[str]:
        """ROM files the build wrote (new or newer than before), newest first."""
        now = self._roms()
        out = [n for n, t in now.items() if n not in self._roms_before or t > self._roms_before[n]]
        return [str(self.root / n) for n in sorted(out, key=lambda n: -now[n])]

    def status(self, tail: int = 200) -> dict:
        lines = list(self.log)[-tail:]
        return {"befehl": " ".join(self.cmd), "laeuft": self.running, "rueckgabe": self.returncode,
                "gestoppt": self.stopped, "sekunden": round((self.ended or time.time()) - self.started, 1),
                "zeilen": len(self.log), "log": lines,
                "roms": self.new_roms() if self.returncode == 0 else []}
