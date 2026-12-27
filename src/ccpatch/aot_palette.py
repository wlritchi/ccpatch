"""Recolour just the AOT dark syntax map, in place in the instruction stream."""

import argparse
import os
import re
import struct
from pathlib import Path

from .patches import _CATPPUCCIN_MACCHIATO, _SYNTAX_DARK_MAP

# The compiler shares five values with the default foreground. Keep that
# object intact. Give its register two successive values from the 19 fresh
# allocations: gold for the next three aliases, then text for the last two.
_SHARED = {"variable", "variable.language", "property", "punctuation", "subst"}
_SAVE = {"attribute", "operator"}
_KEYS = """
keyword _storage built_in operator literal number string title title.function
variable.language punctuation params comment meta attr attribute type title.class
title.class.inherited variable property symbol regexp subst
""".split()
# AOT changed these four colours by 2.1.354. Validate all fresh colours
# against the current map. For shared entries we check the register instead.
_STOCK = {name: (r, g, b) for name, r, g, b in _SYNTAX_DARK_MAP}
_STOCK.update(
    keyword=(250, 70, 135),
    operator=(250, 70, 135),
    comment=(153, 149, 128),
    meta=(153, 149, 128),
)


def _require(ok: bool, what: str) -> None:
    if not ok:
        raise ValueError(f"unexpected AOT syntax map: {what}")


def _words(*values: int) -> bytes:
    return struct.pack(f"<{len(values)}I", *values)


def _arm_add(reg: int, value: int) -> int:
    """ADD xN, x27 (JSC integer tag), #component."""
    return 0x91000360 | value << 10 | reg


class _Image:
    """Only the v6 fields needed for the code and non-placed ASCII keys."""

    def __init__(self, data: bytearray) -> None:
        self.data = data
        self.mac = data.startswith(b"\xcf\xfa\xed\xfe")
        if self.mac:
            cpu = self.u32(4)
            _require(cpu in (0x100000C, 0x1000007), "Mach-O CPU")
            self.arm = cpu == 0x100000C
        else:
            _require(data.startswith(b"\x7fELF\x02\x01"), "expected ELF64 or Mach-O")
            cpu = int.from_bytes(data[18:20], "little")
            _require(cpu in (183, 62), "ELF CPU")
            self.arm = cpu == 183

        bases = [
            m.start() for m in re.finditer(b"BUNAOT01", data) if m.start() % 4096 == 0
        ]
        _require(len(bases) == 1, "expected one aligned Bun image")
        base = bases[0]
        _require(self.u32(base + 0x48) == 6, "image format")
        size, code, _, link, length = struct.unpack_from("<5Q", data, base + 0x20)
        self.start, self.stop = base + code, base + code + length
        self.end = base + size
        self.slide = base - link
        _require(base < self.start < self.stop <= self.end <= len(data), "code bounds")

        def section(field: int) -> tuple[int, int]:
            offset, size = struct.unpack_from("<II", data, base + field)
            _require(0 < offset < offset + size <= code, "section bounds")
            return base + offset, base + offset + size

        self.text, self.text_end = section(0xD8)
        self.cells, self.cells_end = section(0xE8)
        self.headers, self.headers_end = section(0xF8)

    def u32(self, at: int) -> int:
        return struct.unpack_from("<I", self.data, at)[0]

    def name(self, index: int) -> str:
        cell = self.cells + 4 * index
        _require(cell + 4 <= self.cells_end, "key cell")
        word = self.u32(cell)
        _require(word >> 24 in (0x12, 0x16), "key kind")
        stride = 8 if self.mac else 24
        header = self.headers + stride * (word & 0xFFFFFF)
        _require(header + stride <= self.headers_end, "string header")
        if self.mac:
            packed = self.u32(header)
            at, length = self.text + (packed >> 8), packed & 255
        else:
            length, address = struct.unpack_from("<IQ", self.data, header + 4)
            at = address + self.slide
        _require(self.text <= at < at + length <= self.text_end, "string bounds")
        return self.data[at : at + length].decode("ascii")


class _Map:
    """Walk consecutive insertions. Record edits only after matching each instruction."""

    def __init__(self, image: _Image, at: int) -> None:
        self.image = image
        self.at = at
        self.targets: dict[str, int] = {}
        self.keys: dict[str, tuple[int, int]] = {}
        self.shape: int | None = None
        self.edits: dict[int, bytes] = {}

    def take(self, size: int) -> bytes:
        self.at += size
        _require(self.at <= self.image.stop, "truncated code")
        return bytes(self.image.data[self.at - size : self.at])

    def expect(self, code: bytes) -> None:
        _require(
            self.take(len(code)) == code, f"instructions at {self.at - len(code):#x}"
        )

    def call(self, kind: str, stub: bytes = b"") -> None:
        if self.image.arm:
            instruction = int.from_bytes(self.take(4), "little")
            _require(instruction >> 26 == 0b100101, "expected BL")
            offset = (instruction & 0x3FFFFFF) << 2
            target = self.at - 4 + (offset ^ 0x8000000) - 0x8000000
        else:
            self.expect(b"\xe8")
            offset = int.from_bytes(self.take(4), "little", signed=True)
            target = self.at + offset
        _require(self.image.start <= target < self.image.stop, kind)
        if kind not in self.targets:
            _require(target not in self.targets.values(), f"aliased {kind} call")
        _require(self.targets.setdefault(kind, target) == target, kind)
        _require(self.image.data.startswith(stub, target), f"{kind} stub")

    def check_shape(self, shape: int) -> None:
        if self.shape is None:
            self.shape = shape
        _require(shape == self.shape, "colour structure")

    def arm_number(self, reg: int) -> int:
        # MOVZ/MOVK into the same register, high half shifted by 16.
        lo, hi = struct.unpack("<II", self.take(8))
        _require(
            lo & 0xFFE0001F == 0xD2800000 | reg and hi & 0xFFE0001F == 0xF2A00000 | reg,
            f"number load into x{reg}",
        )
        return (lo >> 5 & 65535) | (hi >> 5 & 65535) << 16

    def arm_entry(self, slot: str, rgba: tuple[int, ...]) -> None:
        fresh = slot not in _SHARED
        if fresh:
            self.check_shape(self.arm_number(9))
            if slot == "keyword":
                self.expect(_words(0xAA0003E8))  # mov x8, x0 (map)
            self.call("allocate")
            self.arm_colour(slot, rgba)

        reg = int(fresh)
        self.key(slot, self.at, self.arm_number(reg))
        # add x17, x26, #cells; ldr w16, [x17, xN, lsl #2]
        self.call(
            f"string x{reg}",
            _words(
                0x91418351 if self.image.mac else 0x9141B351, 0xB8607A30 | reg << 16
            ),
        )
        if fresh:
            if slot != "keyword":
                self.expect(_words(0xAA1603E8))  # restore map
            at = self.at
            self.expect(_words(0xAA0003F0, 0xAA0103E0, 0xAA1003E1))
            if slot in _SAVE:
                # Swap key and colour through x21 instead of x16.
                self.edits[at] = _words(0xAA0003F5, 0xAA0103E0, 0xAA1503E1)
            if slot == "keyword":
                self.expect(_words(0xAA0803F6))  # save map
        else:
            self.expect(_words(0xAA1503E1, 0xAA1603E8))  # x1 = x21, x8 = x22

    def arm_colour(self, slot: str, rgba: tuple[int, ...]) -> None:
        # The compiler alternates ADD and STUR, sometimes reusing x1.
        at = self.at
        stock = (*_STOCK[slot], 255)
        paired = stock[2] == 255
        count = 3 if paired else 4
        single = self.image.u32(at + 8) & 31 == 1
        for i in range(count):
            reg = 1 if single else i + 1
            store = 0xF8018000 + (i << 15) + reg
            if paired and i == 2:
                store = 0xA9028000 | reg << 10 | reg
            self.expect(_words(_arm_add(reg, stock[i]), store))
            if not paired:
                self.edits[at + 8 * i] = _words(_arm_add(reg, rgba[i]))
        if paired:
            # Blue and alpha were both 255. Two STP instructions fit four
            # independent channels in the same six words.
            self.edits[at] = _words(
                _arm_add(1, rgba[0]),
                _arm_add(2, rgba[1]),
                0xA9018801,
                _arm_add(1, rgba[2]),
                _arm_add(2, 255),
                0xA9028801,
            )
        guard = 2 if single else count + 1
        self.expect(_words(0x3843C340 | guard))
        branch = int.from_bytes(self.take(4), "little")
        _require(branch & 0xFF00001F == 0x35000000 | guard, "allocation guard")

    def x64_entry(self, slot: str, rgba: tuple[int, ...]) -> None:
        if slot not in _SHARED:
            self.expect(b"\xbf")  # mov edi, structure id
            self.check_shape(int.from_bytes(self.take(4), "little"))
            self.call("allocate")
            self.x64_colour(slot, rgba)

        # MOV r32, cell; call string stub; move result to rdi.
        if slot == "keyword":
            prefix, stub, move = "41 b9", "47 8b 9c 8d", "4c 89 cf 49 89 c0"
        elif self.image.data.startswith(b"\x41\xb8", self.at):
            prefix, stub, move = "41 b8", "47 8b 9c 85", "4c 89 c7"
        else:
            prefix, stub, move = "bf", "45 8b 9c bd", ""
        self.expect(bytes.fromhex(prefix))
        self.key(slot, self.at, int.from_bytes(self.take(4), "little"))
        self.call(f"string {prefix}", bytes.fromhex(stub + " 00 00 06 00"))
        self.expect(bytes.fromhex(move))
        if slot in _SHARED:
            self.expect(bytes.fromhex("4c 89 fe"))  # mov rsi, r15
        if slot != "keyword":
            self.expect(bytes.fromhex("4c 8b 45 e8"))  # reload map from frame

    def x64_colour(self, slot: str, rgba: tuple[int, ...]) -> None:
        at = self.at
        stock = (*_STOCK[slot], 255)
        # Verify each RIP-relative tagged integer and its store to [rsi+field].
        # Keep the first load and change only the low byte (cl on the first
        # insertion, al thereafter). Never edit the shared constant pool.
        first = int(slot == "keyword")
        compact = bytearray()
        for i, value in enumerate(stock):
            if i != 3 or stock[2] != 255:
                rex, op, mod = self.take(3)
                reg = mod >> 3
                _require(
                    rex in (0x48, 0x4C) and op == 0x8B and mod & 0xC7 == 5, "RIP load"
                )
                delta = int.from_bytes(self.take(4), "little", signed=True)
                address = self.at + delta
                _require(
                    self.image.stop <= address <= self.image.end - 8, "integer pool"
                )
                _require(
                    self.image.data.startswith(
                        struct.pack("<Q", 0xFFFE000000000000 | value), address
                    ),
                    "tagged channel",
                )
                if i == 0:
                    _require(rex == 0x48 and reg == first, "scratch register")
            field = 24 + 8 * i
            self.expect(bytes((rex, 0x89, 0x46 | reg << 3, field)))
            compact.extend(
                (0xB0 + first, rgba[i], 0x48, 0x89, 0x46 | first << 3, field)
            )
        if slot in _SAVE:
            compact.extend(bytes.fromhex("49 89 f7"))  # mov r15, rsi
        self.edits[at + 7] = bytes(compact).ljust(self.at - at - 7, b"\x90")

    def key(self, slot: str, at: int, index: int) -> None:
        _require(self.image.name(index) == slot, f"expected key {slot}")
        self.keys[slot] = at, index

    def plan(self) -> dict[int, bytes]:
        _require(
            len(_KEYS) == len(set(_KEYS)) == 24
            and set(_KEYS) == set(_CATPPUCCIN_MACCHIATO),
            "incomplete palette",
        )
        saved = ()
        for slot, name in zip(_STOCK, _KEYS, strict=True):
            rgba = (*_CATPPUCCIN_MACCHIATO[name], 255)
            if slot in _SAVE:
                saved = rgba
            if slot in _SHARED:
                _require(saved == rgba, f"cannot share {name}")
            if self.image.arm:
                self.arm_entry(slot, rgba)
            else:
                self.x64_entry(slot, rgba)
            self.call("insert")
        # The next operation publishes the finished map. Reject new trailing
        # entries, even if the original 24 still form a matching prefix.
        if self.image.arm:
            _require(
                self.image.u32(self.at) & 0xFFC003FF == 0xD1400351
                and self.image.u32(self.at + 4) & 0xFFC003FF == 0xF9000236,
                "expected store of x22",
            )
        else:
            _require(
                self.image.data.startswith(
                    bytes.fromhex("4c 8b 45 e8 4d 89 85"), self.at
                ),
                "expected store of r8",
            )

        for slot, name in zip(_STOCK, _KEYS, strict=True):
            if slot == name:
                continue
            at = self.keys[slot][0]
            index = self.keys[name][1]
            if self.image.arm:
                reg = int(slot not in _SHARED)
                self.edits[at] = _words(
                    0xD2800000 | (index & 65535) << 5 | reg,
                    0xF2A00000 | (index >> 16) << 5 | reg,
                )
            else:
                self.edits[at] = _words(index)
        return self.edits


def _locate(data: bytearray) -> _Map:
    image = _Image(data)
    # Map save, first allocation and first field. Match the complete map
    # before writing anything, even when the prefix is unique.
    if image.arm:
        pattern = (
            re.escape(_words(0xAA0003E8))
            + b"...."
            + re.escape(_words(_arm_add(1, _STOCK["keyword"][0]), 0xF8018001))
        )
    else:
        pattern = rb"\x48\x89\x45\xe8\xbf....\xe8....\x48\x8b\x0d....\x48\x89\x4e\x18"
    hits = list(re.compile(pattern, re.DOTALL).finditer(data, image.start, image.stop))
    _require(len(hits) == 1, f"found {len(hits)} map starts")
    start = hits[0].start() + (-8 if image.arm else 4)
    _require(
        start >= image.start and (not image.arm or start % 4 == 0), "map alignment"
    )
    return _Map(image, start)


def recolour(data: bytearray) -> None:
    edits = _locate(data).plan()
    for at, replacement in edits.items():
        data[at : at + len(replacement)] = replacement


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stock", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        data = bytearray(args.stock.read_bytes())
        recolour(data)
        with args.output.open("xb") as output:
            output.write(data)
            os.fchmod(output.fileno(), 0o755)
    except (ValueError, OSError, struct.error) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
