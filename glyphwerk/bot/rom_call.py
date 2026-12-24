"""Ask a ROM routine a question without touching the running game.

``RomCall`` is a small Thumb-1 interpreter. It runs a routine from the ROM image
against live RAM supplied by the caller. Every store goes to a private overlay,
so the emulated game never notices. Typical use: a hack's own "where is the next
objective" routine, which already knows every flag and item check.

It is meant for short, pure lookup routines. ARM code, SWI and memory outside
ROM, EWRAM and IWRAM raise ``RomCallError`` instead of guessing.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

__all__ = ["CallResult", "RomCall", "RomCallError"]

ROM_BASE = 0x08000000
_MASK = 0xFFFFFFFF
_RETURN = 0x0BADF00C
_STACK_TOP = 0x03007E00
_SCRATCH = 0x03007F00


class RomCallError(RuntimeError):
    """The routine left the supported subset."""


def _signed(value: int, bits: int) -> int:
    return value - (1 << bits) if value >> (bits - 1) & 1 else value


@dataclass(frozen=True)
class CallResult:
    """Return value (``r0``) plus everything the routine stored."""

    r0: int
    writes: dict[int, int]
    steps: int

    def read(self, addr: int, size: int) -> int | None:
        """Little-endian value stored at ``addr``, or ``None`` if not fully written."""
        data = [self.writes.get(addr + i) for i in range(size)]
        if any(b is None for b in data):
            return None
        return sum(b << 8 * i for i, b in enumerate(data) if b is not None)


class RomCall:
    """Run Thumb routines of ``rom`` with RAM bytes from ``read_u8(address)``."""

    #: Free addresses in the overlay for output pointers.
    scratch = _SCRATCH

    def __init__(self, rom: bytes, read_u8: Callable[[int], int]) -> None:
        self._rom = rom
        self._read_u8 = read_u8
        self._reset()

    def _reset(self) -> None:
        self._mem: dict[int, int] = {}
        self._r = [0] * 16
        self._n = self._z = self._c = self._v = False

    def call(self, address: int, *args: int, max_steps: int = 20_000) -> CallResult:
        """Call the routine at ``address`` with up to four register arguments."""
        if len(args) > 4:
            raise ValueError("at most four register arguments are supported")
        self._reset()
        r = self._r
        r[: len(args)] = [a & _MASK for a in args]
        r[13], r[14], r[15] = _STACK_TOP, _RETURN | 1, address & ~1
        for step in range(max_steps):
            if r[15] == _RETURN:
                return CallResult(r[0], dict(self._mem), step)
            self._step()
        raise RomCallError(f"no return after {max_steps} steps")

    # -- memory -----------------------------------------------------------
    def _load(self, addr: int, size: int) -> int:
        value = 0
        for i in range(size):
            a = addr + i
            if a in self._mem:
                byte = self._mem[a]
            elif ROM_BASE <= a < ROM_BASE + len(self._rom):
                byte = self._rom[a - ROM_BASE]
            elif 0x02000000 <= a < 0x02040000 or 0x03000000 <= a < 0x03008000:
                byte = self._read_u8(a) & 0xFF
            else:
                raise RomCallError(f"read outside ROM and RAM: 0x{a:08X}")
            value |= byte << 8 * i
        return value

    def _store(self, addr: int, value: int, size: int) -> None:
        for i in range(size):
            self._mem[addr + i & _MASK] = value >> 8 * i & 0xFF

    # -- flags ------------------------------------------------------------
    def _add(self, a: int, b: int, carry: int = 0) -> int:
        total = a + b + carry
        out = total & _MASK
        self._nz(out)
        self._c = total > _MASK
        self._v = bool((~(a ^ b) & (a ^ out)) >> 31 & 1)
        return out

    def _sub(self, a: int, b: int, carry: int = 1) -> int:
        return self._add(a, ~b & _MASK, carry)

    def _nz(self, value: int) -> int:
        value &= _MASK
        self._n, self._z = bool(value >> 31), value == 0
        return value

    def _condition(self, code: int) -> bool:
        same = self._n == self._v
        table = (self._z, self._c, self._n, self._v, self._c and not self._z, same, same and not self._z)
        return table[code >> 1] != bool(code & 1)

    def _branch(self, target: int) -> None:
        if not target & 1:
            raise RomCallError(f"ARM code is not supported: 0x{target:08X}")
        self._r[15] = target & ~1

    # -- decoder ----------------------------------------------------------
    def _step(self) -> None:
        r = self._r
        at = r[15]
        op = self._load(at, 2)
        r[15] = at + 2
        pc = at + 4
        rd, rs, rn = op & 7, op >> 3 & 7, op >> 6 & 7
        top = op >> 11
        if top < 3:  # LSL, LSR, ASR by immediate
            amount, value = op >> 6 & 31, r[rs]
            if top == 0:
                if amount:
                    self._c = bool(value >> (32 - amount) & 1)
                value <<= amount
            else:
                amount = amount or 32
                value = value if top == 1 else _signed(value, 32)
                self._c = bool(value >> (amount - 1) & 1)
                value >>= amount
            r[rd] = self._nz(value)
        elif top == 3:  # ADD, SUB three operands
            value = rn if op >> 10 & 1 else r[rn]
            r[rd] = (self._sub if op >> 9 & 1 else self._add)(r[rs], value)
        elif top < 8:  # MOV, CMP, ADD, SUB with imm8
            reg, imm = op >> 8 & 7, op & 0xFF
            if top == 4:
                r[reg] = self._nz(imm)
            elif top == 5:
                self._sub(r[reg], imm)
            else:
                r[reg] = (self._add if top == 6 else self._sub)(r[reg], imm)
        elif op >> 10 == 0x10:
            self._alu(op >> 6 & 15, rd, rs)
        elif op >> 10 == 0x11:  # high registers, BX, BLX
            self._high(op, at, pc)
        elif top == 9:  # LDR literal
            r[op >> 8 & 7] = self._load((pc & ~3) + (op & 0xFF) * 4, 4)
        elif op >> 12 == 5:  # register offset
            addr, kind = r[rs] + r[rn] & _MASK, op >> 9 & 7
            if kind < 3:
                self._store(addr, r[rd], (4, 2, 1)[kind])
            else:
                size = {3: 1, 4: 4, 5: 2, 6: 1, 7: 2}[kind]
                value = self._load(addr, size)
                r[rd] = _signed(value, 8 * size) & _MASK if kind in (3, 7) else value
        elif 12 <= top < 18:  # immediate offset
            size = {6: 4, 7: 1, 8: 2}[top >> 1]
            addr = r[rs] + (op >> 6 & 31) * size & _MASK
            if top & 1:
                r[rd] = self._load(addr, size)
            else:
                self._store(addr, r[rd], size)
        elif top in (18, 19):  # SP relative
            addr = r[13] + (op & 0xFF) * 4
            if top & 1:
                r[op >> 8 & 7] = self._load(addr, 4)
            else:
                self._store(addr, r[op >> 8 & 7], 4)
        elif top in (20, 21):
            r[op >> 8 & 7] = (r[13] if top & 1 else pc & ~3) + (op & 0xFF) * 4
        elif op >> 8 == 0xB0:
            r[13] += (-4 if op >> 7 & 1 else 4) * (op & 0x7F)
        elif op >> 9 in (0x5A, 0x5E):
            self._push_pop(op)
        elif top in (24, 25):  # STMIA, LDMIA
            base = op >> 8 & 7
            addr = r[base]
            for reg in range(8):
                if op >> reg & 1:
                    if top & 1:
                        r[reg] = self._load(addr, 4)
                    else:
                        self._store(addr, r[reg], 4)
                    addr += 4
            if not (top & 1 and op >> base & 1):
                r[base] = addr & _MASK
        elif op >> 12 == 13 and op >> 8 & 15 < 14:
            if self._condition(op >> 8 & 15):
                r[15] = pc + 2 * _signed(op & 0xFF, 8)
        elif top == 28:
            r[15] = pc + 2 * _signed(op & 0x7FF, 11)
        elif top == 30:  # BL, two halfwords
            low = self._load(at + 2, 2)
            if low >> 11 != 31:
                raise RomCallError(f"unsupported BL suffix 0x{low:04X} at 0x{at:08X}")
            r[14] = at + 5
            r[15] = pc + (_signed(op & 0x7FF, 11) << 12) + 2 * (low & 0x7FF) & _MASK
        else:
            raise RomCallError(f"unsupported opcode 0x{op:04X} at 0x{at:08X}")

    def _high(self, op: int, at: int, pc: int) -> None:
        r = self._r
        kind, dst, src = op >> 8 & 3, op & 7 | op >> 4 & 8, op >> 3 & 15
        value = pc if src == 15 else r[src]
        left = pc if dst == 15 else r[dst]
        if kind == 3:
            if op >> 7 & 1:
                r[14] = at + 3
            self._branch(value)
        elif kind == 1:
            self._sub(left, value)
        else:
            out = value if kind == 2 else left + value & _MASK
            r[dst] = out & ~1 if dst == 15 else out

    def _push_pop(self, op: int) -> None:
        r = self._r
        regs = [i for i in range(8) if op >> i & 1]
        if op >> 11 & 1:
            for reg in regs:
                r[reg] = self._load(r[13], 4)
                r[13] += 4
            if op >> 8 & 1:
                target = self._load(r[13], 4)
                r[13] += 4
                self._branch(target)
        else:
            for reg in ([14] if op >> 8 & 1 else []) + regs[::-1]:
                r[13] -= 4
                self._store(r[13], r[reg], 4)

    def _alu(self, kind: int, rd: int, rs: int) -> None:
        r = self._r
        x, y = r[rd], r[rs]
        if kind in (2, 3, 4, 7):  # shifts by register
            amount = y & 0xFF
            if amount:
                if kind == 2:
                    self._c, x = bool(x << amount >> 32 & 1), x << amount
                elif kind == 7:
                    amount &= 31
                    x = (x >> amount | x << (32 - amount)) & _MASK if amount else x
                    self._c = bool(x >> 31 & 1)
                else:
                    amount = min(amount, 33)
                    wide = x if kind == 3 else _signed(x, 32)
                    self._c, x = bool(wide >> (amount - 1) & 1), wide >> amount
            r[rd] = self._nz(x)
        elif kind == 5:
            r[rd] = self._add(x, y, int(self._c))
        elif kind == 6:
            r[rd] = self._sub(x, y, int(self._c))
        elif kind == 8:
            self._nz(x & y)
        elif kind == 9:
            r[rd] = self._sub(0, y)
        elif kind == 10:
            self._sub(x, y)
        elif kind == 11:
            self._add(x, y)
        else:
            r[rd] = self._nz({0: x & y, 1: x ^ y, 12: x | y, 13: x * y, 14: x & ~y, 15: ~y}[kind])
