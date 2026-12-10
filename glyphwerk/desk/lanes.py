"""Spielwerk lanes: headless copies of the running game that play on in parallel while you play yourself.

Each lane is its own emulator core, started from a state of the main game (a snapshot), running as fast as the
machine allows at low priority. A lane walks, talks and presses through menus with a simple explorer and records
what the full Spielwerk records: maps visited, texts printed, crashes, and a picture every few seconds. Cheats of
the main game can be copied into a lane (walk through walls, no encounters) so it covers more ground.

This is the in-studio front of the Spielwerk; the full bot (routes, battles, story graph) plugs in through
:meth:`Lane.policy` without changing the studio.
"""

from __future__ import annotations

import random
import struct
import threading
import time

from glyphwerk.desk.emu import KEYS, Emulator

SB1_PTR = 0x03005008      # gSaveBlock1Ptr (FireRed/CFRU): x, y, map group, map number
STRVAR4 = 0x02021D18      # gStringVar4: the text being printed (FireRed)
DIRS = ["UP", "DOWN", "LEFT", "RIGHT"]


class Lane:
    def __init__(self, lid: int, rom_path, state: bytes, seed: int, cheats: list | None = None):
        self.id = lid
        self.emu = Emulator()
        self.state = state
        self.rom_path = rom_path
        self.rng = random.Random(seed)
        self.maps: dict[str, int] = {}
        self.texts: dict[str, int] = {}
        self.frames = 0
        self.running = False
        self.error = ""
        self.started = time.time()
        self.cheats = cheats or []
        self._thread = None
        self._last_text = b""
        self._stuck = 0
        self._last_pos = None

    def start(self) -> None:
        e = self.emu
        from glyphwerk.desk.emu import load_mgba
        mgba = load_mgba()
        core = mgba.core.load_path(str(self.rom_path))
        image = mgba.image.Image(*core.desired_video_dimensions())
        core.set_video_buffer(image)
        core.reset()
        from mgba._pylib import ffi
        e._ffi, e.core, e.image = ffi, core, image
        core.load_raw_state(self.state)
        from glyphwerk.desk.cheats import Runner
        r = Runner(e)
        for c in self.cheats:
            try:
                r.enable(c)
            except Exception as exc:
                self.error = f"Cheat {c.name}: {exc}"
        self.running = True
        self._thread = threading.Thread(target=self._run, name=f"lane-{self.id}", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self.running = False

    def policy(self) -> int:
        """Keys for the next 8 frames: mostly walk, sometimes A (talk/advance), rarely B. Override for real bots."""
        r = self.rng.random()
        if r < 0.25:
            return 1 << KEYS["A"]
        if r < 0.28:
            return 1 << KEYS["B"]
        if self._stuck > 6:
            self._stuck = 0
            self._dir = self.rng.choice(DIRS)
        d = getattr(self, "_dir", None) or self.rng.choice(DIRS)
        if self.rng.random() < 0.15:
            d = self.rng.choice(DIRS)
        self._dir = d
        return 1 << KEYS[d]

    def _observe(self) -> None:
        e = self.emu
        sb = struct.unpack("<I", e.read(SB1_PTR, 4))[0]
        if 0x02000000 <= sb < 0x0203FF00:
            x, y = struct.unpack("<hh", e.read(sb, 4))
            g, n = e.read(sb + 4, 2)
            key = f"{g}.{n}"
            self.maps[key] = self.maps.get(key, 0) + 1
            pos = (x, y, g, n)
            self._stuck = self._stuck + 1 if pos == self._last_pos else 0
            self._last_pos = pos
        raw = e.read(STRVAR4, 160)
        end = raw.find(b"\xff")
        if end > 3:
            t = raw[:end]
            if t != self._last_text:
                self._last_text = t
                from glyphwerk.codec.pcs import decode
                s = decode(t)
                self.texts[s] = self.texts.get(s, 0) + 1

    def _run(self) -> None:
        e = self.emu
        try:
            while self.running:
                keys = self.policy()
                with e.lock:
                    e.core.set_keys(raw=keys)  # a bit mask, not key indices
                    for _ in range(8):
                        e.core.run_frame()
                        for hook in list(e.frame_hooks.values()):
                            hook(e)
                    self.frames += 8
                    if self.frames % 64 == 0:
                        self._observe()
                    if self.frames % 600 == 0:
                        e.frame = bytes(e._ffi.buffer(e.image.buffer))
                time.sleep(0.0005)  # leave the GIL to the game you are playing
        except Exception as exc:
            self.error = f"Absturz bei Bild {self.frames}: {exc}"
            self.running = False

    def summary(self) -> dict:
        secs = max(1e-6, time.time() - self.started)
        return {"id": self.id, "running": self.running, "frames": self.frames, "fps": round(self.frames / secs),
                "maps": len(self.maps), "texts": len(self.texts), "error": self.error,
                "top_maps": sorted(self.maps.items(), key=lambda kv: -kv[1])[:8],
                "recent_texts": list(self.texts)[-12:]}


class LanePool:
    def __init__(self):
        self.lanes: list[Lane] = []

    def start(self, rom_path, state: bytes, n: int, cheats: list | None = None) -> list[dict]:
        n = max(1, min(int(n), 4))
        base = len(self.lanes)
        for k in range(n):
            lane = Lane(base + k + 1, rom_path, state, seed=int(time.time()) + k, cheats=cheats)
            lane.start()
            self.lanes.append(lane)
        return self.summary()

    def stop_all(self) -> None:
        for lane in self.lanes:
            lane.stop()

    def summary(self) -> list[dict]:
        return [lane.summary() for lane in self.lanes]

    def frame(self, lid: int) -> bytes | None:
        for lane in self.lanes:
            if lane.id == lid:
                return lane.emu.frame
        return None
