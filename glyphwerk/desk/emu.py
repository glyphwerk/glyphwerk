"""The built-in emulator: libmgba in process, driven from one thread.

All core calls happen on the emulator thread or under ``self.lock``; the HTTP threads only take a frame copy,
set keys, or queue work. Originals are never written: a save is loaded as a temporary save (writes stay in
memory until the user exports them to a new file), ROM patches go into the emulator's copy of the cartridge.
"""

from __future__ import annotations

import os
import struct
import sys
import threading
import time
import zlib
from dataclasses import dataclass
from pathlib import Path

FPS = 16777216 / 280896  # GBA: 59.7275 frames per second
KEYS = {"A": 0, "B": 1, "SELECT": 2, "START": 3, "RIGHT": 4, "LEFT": 5, "UP": 6, "DOWN": 7, "R": 8, "L": 9}
REGIONS = {"bios": 0x0, "wram": 0x2, "iwram": 0x3, "io": 0x4, "palette": 0x5, "vram": 0x6, "oam": 0x7, "rom": 0x8, "sram": 0xE}
BASES = {"wram": 0x02000000, "iwram": 0x03000000, "io": 0x04000000, "palette": 0x05000000, "vram": 0x06000000,
         "oam": 0x07000000, "rom": 0x08000000, "sram": 0x0E000000}


class EmuError(RuntimeError):
    pass


def _mgba_paths() -> list[Path]:
    """Where the libmgba binding and cffi may live: GLYPHWERK_MGBA / MGBA_PY_PATH (several folders separated by
    os.pathsep), then ~/.glyphwerk/mgba."""
    out = []
    for env in ("GLYPHWERK_MGBA", "MGBA_PY_PATH"):
        for part in os.environ.get(env, "").split(os.pathsep):
            if part.strip():
                out.append(Path(part.strip()))
    out += [Path.home() / ".glyphwerk/mgba", Path.home() / "mgba/python"]
    return out


def load_mgba():
    """Import the binding (once). Raises EmuError with a readable reason when it is missing."""
    if "mgba.core" in sys.modules:
        import mgba.core
        return mgba
    for p in _mgba_paths():
        if p.exists() and str(p) not in sys.path:
            sys.path.insert(0, str(p))
            if sys.platform == "win32" and (p / "mgba").exists():
                os.add_dll_directory(str(p / "mgba"))
    try:
        import mgba.core
        import mgba.image
        import mgba.log
        import mgba.vfs
    except Exception as exc:  # the binding brings native DLLs; any failure means "no emulator"
        raise EmuError(f"libmgba Python binding not found ({exc}); set GLYPHWERK_MGBA to its folder") from exc
    mgba.log.silence()
    return mgba


@dataclass
class Snapshot:
    id: int
    name: str
    frame: int
    created: float
    state: bytes
    thumb: bytes  # RGBX 240x160
    auto: bool = False


@dataclass
class Patch:
    """A live ROM patch: original bytes kept so it can be taken back."""
    offset: int
    new: bytes
    old: bytes


@dataclass
class Session:
    rom_path: Path | None = None
    save_path: Path | None = None
    title: str = ""
    code: str = ""
    crc32: int = 0


class Emulator:
    def __init__(self):
        self.lock = threading.RLock()
        self.core = None
        self.image = None
        self.session = Session()
        self.keys = 0
        self.held_by_cheat = 0
        self.speed = 1.0          # 0 = as fast as possible
        self.paused = True
        self.frame = bytes(240 * 160 * 4)
        self.frame_no = 0
        self.frame_event = threading.Condition()
        self.snapshots: list[Snapshot] = []
        self.rewind: list[Snapshot] = []
        self.rewind_every = 60
        self.rewind_keep = 120
        self._next_id = 1
        self.patches: dict[str, list[Patch]] = {}
        self.frame_hooks: dict[str, object] = {}   # name -> callable(emu), run after each frame (cheats)
        self.fps_measured = 0.0
        self.error = ""
        self._thread = None
        self._stop = threading.Event()
        self._ffi = None

    # ---------- loading ----------
    def load(self, rom_path: str | Path, save_path: str | Path | None = None) -> dict:
        mgba = load_mgba()
        from mgba._pylib import ffi
        self._ffi = ffi
        rom_path = Path(rom_path)
        if not rom_path.is_file():
            raise EmuError(f"ROM not found: {rom_path}")
        self.stop()
        with self.lock:
            core = mgba.core.load_path(str(rom_path))
            if core is None:
                raise EmuError(f"libmgba cannot load {rom_path.name}")
            image = mgba.image.Image(*core.desired_video_dimensions())
            core.set_video_buffer(image)
            core.reset()
            if save_path:
                self._load_save(core, Path(save_path))
            self.core, self.image = core, image
            self.session = Session(rom_path, Path(save_path) if save_path else None, core.game_title, core.game_code, core.crc32)
            self.patches.clear()
            self.rewind.clear()
            self.frame_no = 0
            self.error = ""
        self.paused = False
        self._start()
        return self.status()

    def _load_save(self, core, save_path: Path) -> None:
        import mgba.vfs
        data = save_path.read_bytes()
        vf = mgba.vfs.VFile.fromEmpty()
        vf.write(data, len(data))
        vf.seek(0, os.SEEK_SET)
        # temporary: the game may write its save, the file on disk stays as it was
        core.load_temporary_save(vf)
        core._keep_save_vf = vf  # keep the buffer alive as long as the core

    def hop_save(self, save_path: str | Path) -> dict:
        """Restart the game with another save (save hopping). ROM patches stay on."""
        if not self.session.rom_path:
            raise EmuError("no ROM loaded")
        keep = {k: [Patch(p.offset, p.new, p.old) for p in v] for k, v in self.patches.items()}
        st = self.load(self.session.rom_path, save_path)
        for name, ps in keep.items():
            for p in ps:
                self.patch_rom(name, p.offset, p.new, expect=p.old)
        return st

    def reset(self) -> None:
        with self.lock:
            self._need().reset()

    # ---------- thread ----------
    def _start(self) -> None:
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="glyphwerk-emu", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread and self._thread.is_alive() and self._thread is not threading.current_thread():
            self._thread.join(timeout=2)
        self._thread = None

    def _loop(self) -> None:
        ffi = self._ffi
        next_t = time.perf_counter()
        count, t0 = 0, time.perf_counter()
        while not self._stop.is_set():
            if self.paused:
                time.sleep(0.02)
                next_t = time.perf_counter()
                continue
            try:
                with self.lock:
                    core = self.core
                    # raw=: the binding reads positional arguments as key *indices* (set_keys(0) would hold A)
                    core.set_keys(raw=self.keys | self.held_by_cheat)
                    core.run_frame()
                    for name, hook in list(self.frame_hooks.items()):
                        try:
                            hook(self)
                        except Exception as exc:  # a broken cheat switches itself off, the game goes on
                            self.frame_hooks.pop(name, None)
                            self.error = f"cheat {name} stopped: {exc}"
                    self.frame_no += 1
                    if self.frame_no % self.rewind_every == 0:
                        self._rewind_point()
                    frame = bytes(ffi.buffer(self.image.buffer))
                with self.frame_event:
                    self.frame = frame
                    self.frame_event.notify_all()
            except Exception as exc:
                self.error = f"emulator stopped: {exc}"
                self.paused = True
                continue
            count += 1
            now = time.perf_counter()
            if now - t0 >= 1.0:
                self.fps_measured, count, t0 = count / (now - t0), 0, now
            if self.speed > 0:
                next_t += 1.0 / (FPS * self.speed)
                wait = next_t - time.perf_counter()
                if wait > 0:
                    time.sleep(wait)
                elif wait < -0.25:  # far behind (window hidden, slow machine): do not try to catch up
                    next_t = time.perf_counter()

    def wait_frame(self, after: int, timeout: float = 1.0) -> tuple[int, bytes]:
        with self.frame_event:
            if self.frame_no <= after:
                self.frame_event.wait(timeout)
            return self.frame_no, self.frame

    # ---------- input and speed ----------
    def set_keys(self, names: list[str]) -> None:
        mask = 0
        for n in names:
            if n.upper() in KEYS:
                mask |= 1 << KEYS[n.upper()]
        self.keys = mask

    def set_speed(self, speed: float) -> None:
        self.speed = max(0.0, min(float(speed), 16.0))

    # ---------- states (RAM hopping) ----------
    def _need(self):
        if self.core is None:
            raise EmuError("no ROM loaded")
        return self.core

    def _snap(self, name: str, auto: bool) -> Snapshot:
        core = self._need()
        s = Snapshot(self._next_id, name, self.frame_no, time.time(), bytes(core.save_raw_state()), self.frame, auto)
        self._next_id += 1
        return s

    def _rewind_point(self) -> None:
        self.rewind.append(self._snap("rewind", True))
        del self.rewind[:-self.rewind_keep]

    def snapshot(self, name: str = "") -> Snapshot:
        with self.lock:
            s = self._snap(name or f"Zustand {len(self.snapshots) + 1}", False)
            self.snapshots.append(s)
            return s

    def restore(self, sid: int) -> Snapshot:
        with self.lock:
            for s in self.snapshots + self.rewind:
                if s.id == sid:
                    self._need().load_raw_state(s.state)
                    self._reapply_patches()
                    return s
        raise EmuError(f"no state {sid}")

    def rewind_seconds(self, seconds: float) -> Snapshot:
        with self.lock:
            back = max(1, int(seconds * FPS / self.rewind_every))
            if not self.rewind:
                raise EmuError("nothing to rewind yet")
            s = self.rewind[max(0, len(self.rewind) - back)]
            self._need().load_raw_state(s.state)
            del self.rewind[self.rewind.index(s) + 1:]
            self._reapply_patches()
            return s

    def rewind_to_frame(self, frame: int) -> Snapshot:
        """Go back to the newest rewind point taken before ``frame`` (to replay a scene)."""
        with self.lock:
            older = [s for s in self.rewind if s.frame < frame]
            if not older:
                raise EmuError("so weit reicht das Zurückspulen nicht")
            s = older[-1]
            self._need().load_raw_state(s.state)
            del self.rewind[self.rewind.index(s) + 1:]
            self._reapply_patches()
            return s

    def export_state(self, sid: int) -> bytes:
        for s in self.snapshots:
            if s.id == sid:
                return s.state
        raise EmuError(f"no state {sid}")

    def import_state(self, data: bytes, name: str) -> Snapshot:
        with self.lock:
            core = self._need()
            before = bytes(core.save_raw_state())
            try:
                core.load_raw_state(data)
            except Exception as exc:
                core.load_raw_state(before)
                raise EmuError(f"state does not load: {exc}") from exc
            self._reapply_patches()
            s = self._snap(name, False)
            self.snapshots.append(s)
            return s

    # ---------- memory ----------
    def block(self, region: str):
        """(ffi buffer, base address) of one memory region; direct, no copy."""
        core = self._need()
        ffi = self._ffi
        size = ffi.new("size_t *")
        ptr = core._core.getMemoryBlock(core._core, REGIONS[region], size)
        if ptr == ffi.NULL:
            raise EmuError(f"no memory block {region}")
        return ffi.buffer(ptr, size[0]), BASES.get(region, 0)

    @staticmethod
    def region_of(addr: int) -> str:
        for name, base in BASES.items():
            if base <= addr < base + (0x02000000 if name == "rom" else 0x01000000):
                return name
        raise EmuError(f"address {addr:#x} is in no known region")

    def read(self, addr: int, length: int) -> bytes:
        with self.lock:
            region = self.region_of(addr)
            buf, base = self.block(region)
            off = addr - base
            if off < 0 or off + length > len(buf):
                raise EmuError(f"{addr:#x}+{length} is outside {region}")
            return bytes(buf[off:off + length])

    def write(self, addr: int, data: bytes) -> None:
        with self.lock:
            region = self.region_of(addr)
            if region == "rom":
                raise EmuError("ROM is changed with patch_rom, so it can be taken back")
            buf, base = self.block(region)
            off = addr - base
            if off < 0 or off + len(data) > len(buf):
                raise EmuError(f"{addr:#x}+{len(data)} is outside {region}")
            buf[off:off + len(data)] = data

    def rom_bytes(self) -> bytes:
        with self.lock:
            buf, _ = self.block("rom")
            return bytes(buf)

    # ---------- live ROM patches ----------
    def patch_rom(self, name: str, offset: int, new: bytes, expect: bytes | None = None) -> None:
        with self.lock:
            buf, _ = self.block("rom")
            if offset < 0 or offset + len(new) > len(buf):
                raise EmuError(f"patch {name} at {offset:#x} is outside the ROM")
            old = bytes(buf[offset:offset + len(new)])
            if expect is not None and old != expect and old != new:
                raise EmuError(f"patch {name}: expected {expect.hex()} at {offset:#x}, found {old.hex()}")
            if old == new and expect is not None:
                old = expect
            buf[offset:offset + len(new)] = new
            self.patches.setdefault(name, []).append(Patch(offset, new, old))

    def unpatch_rom(self, name: str) -> int:
        with self.lock:
            ps = self.patches.pop(name, [])
            if ps:
                buf, _ = self.block("rom")
                for p in reversed(ps):
                    buf[p.offset:p.offset + len(p.old)] = p.old
            return len(ps)

    def _reapply_patches(self) -> None:
        # a state holds RAM, not the cartridge, so patches survive a load; this keeps them in step anyway
        buf, _ = self.block("rom")
        for ps in self.patches.values():
            for p in ps:
                buf[p.offset:p.offset + len(p.new)] = p.new

    # ---------- save export ----------
    def save_data(self) -> bytes:
        """The game's save memory as it is now (flash/SRAM), ready to be written to a new .sav file."""
        with self.lock:
            buf, _ = self.block("sram")
            return bytes(buf)

    # ---------- pictures ----------
    def screenshot_png(self, frame: bytes | None = None) -> bytes:
        return rgbx_to_png(frame or self.frame, 240, 160)

    def status(self) -> dict:
        s = self.session
        return {"loaded": self.core is not None, "rom": s.rom_path.name if s.rom_path else None,
                "save": s.save_path.name if s.save_path else None, "title": s.title, "code": s.code,
                "crc32": f"{s.crc32:08x}" if s.crc32 else None, "paused": self.paused, "speed": self.speed,
                "frame": self.frame_no, "fps": round(self.fps_measured, 1), "snapshots": len(self.snapshots),
                "rewind_seconds": round(len(self.rewind) * self.rewind_every / FPS, 1),
                "patches": sorted(self.patches), "hooks": sorted(self.frame_hooks), "error": self.error}


def rgbx_to_png(rgbx: bytes, w: int, h: int) -> bytes:
    rows = bytearray()
    for y in range(h):
        rows.append(0)
        line = rgbx[y * w * 4:(y + 1) * w * 4]
        for x in range(w):
            rows += line[x * 4:x * 4 + 3]

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes(rows), 6)) + chunk(b"IEND", b""))
