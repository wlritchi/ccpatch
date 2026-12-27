"""Select the existing session-only branches in Bun's AOT model pickers."""

import argparse
import struct
from pathlib import Path

_HEADER = b"Your pick is the default for new sessions. For other models, use --model."


def _require(condition: bool, site: str) -> None:
    if not condition:
        raise ValueError(f"unexpected Claude AOT layout at {site}")


def _word(n: int) -> bytes:
    return struct.pack("<I", n)


def _arm_cell(reg: int, cell: int) -> bytes:
    # Bun always emits the high MOVK, even for a small cell index.
    return _word(0xD2800000 | (cell & 65535) << 5 | reg) + _word(
        0xF2A00000 | (cell >> 16) << 5 | reg
    )


class _Image:
    def __init__(self, data: bytes) -> None:
        self.data = data
        # The runtime itself contains unaligned copies of the magic.
        base = data.rfind(b"BUNAOT01")
        _require(base >= 0 and base % 4096 == 0 and base + 0x250 <= len(data), "image")

        def field(offset: int) -> int:
            return self.read(base + offset)

        _require(field(0x48) == 6, "Bun image version")
        self.start = base + field(0x28)
        self.end = self.start + field(0x30)
        self.text = base + field(0xD8)
        self.strings = base + field(0xE8)
        self.placed_end = self.strings + 4 * field(0x244)
        _require(
            self.text
            < self.strings
            < self.placed_end
            <= self.strings + field(0xEC)
            <= self.start
            < self.end
            <= len(data),
            "sections",
        )

    def read(self, pos: int) -> int:
        return struct.unpack_from("<I", self.data, pos)[0]

    def cell(self, text: bytes) -> int:
        # Placed constants encode a Text-relative offset and a 7-bit length.
        offset = self.data.find(text, self.text, self.strings) - self.text
        _require(0 <= offset < 1 << 25, repr(text))
        word = _word(offset << 7 | len(text))
        pos = self.data.find(word, self.strings, self.placed_end)
        _require(
            pos >= 0
            and (pos - self.strings) % 4 == 0
            and self.data.find(word, pos + 1, self.placed_end) < 0,
            repr(text),
        )
        return (pos - self.strings) // 4

    def unique(self, pattern: bytes, site: str) -> int:
        pos = self.data.find(pattern, self.start, self.end)
        _require(pos >= 0 and self.data.find(pattern, pos + 1, self.end) < 0, site)
        return pos

    def check(self, pos: int, expected: bytes, site: str) -> None:
        _require(
            self.start <= pos < self.end and self.data.startswith(expected, pos), site
        )

    def arm_call(self, pos: int) -> int:
        insn = self.read(pos)
        _require(pos % 4 == 0 and insn >> 26 == 37, "BL")
        return pos + ((insn & 0x3FFFFFF) ^ 0x2000000) * 4 - 0x8000000

    def x86_call(self, pos: int) -> int:
        self.check(pos, b"\xe8", "CALL")
        return pos + 5 + struct.unpack_from("<i", self.data, pos + 1)[0]


def _arm(image: _Image) -> dict[int, bytes]:
    # The picker falls back to this literal only without a caller-supplied
    # header. Drop the onSetDefault prop at destructuring. This routes Enter
    # through onSelect alone and makes the footer use its own "confirm" hint.
    header = (
        image.unique(_word(0x54000081) + _arm_cell(2, image.cell(_HEADER)), "picker")
        + 4
    )
    image.arm_call(header + 8)
    start = image.data.rfind(_word(0xA9BF7BFD), image.start, header)
    prop = start + 0xC0
    _require(
        image.arm_call(prop) == image.arm_call(prop - 0x20), "picker property reads"
    )
    image.check(
        prop + 4, bytes.fromhex("e0f300f9 200001f8"), "onSetDefault spill and capture"
    )

    # Inline /model selects true, "this_computer", or false. Take the last
    # arm before the value is captured for both config.set and the switch.
    inline = image.unique(
        bytes.fromhex("60000034 e30b40b2 07000014 a1000034")
        + _arm_cell(3, image.cell(b"this_computer")),
        "inline command",
    )
    image.check(inline + 32, _word(0xB27F07E3), "inline false")
    image.check(
        inline - 0x5C,
        _arm_cell(1, image.cell(b"tengu_model_command_inline")),
        "inline event",
    )

    # In the interactive confirmation path TBZ skips a direct switch with
    # false on the stack, and builds the save closure instead. Fall through.
    command = image.unique(
        bytes.fromhex("41030036 e10314aa e20315aa e30316aa e40317aa e50318aa"),
        "command",
    )
    image.check(command + 32, bytes.fromhex("f0077fb2 f00300f8"), "command false")
    callee = image.arm_call(command + 40)
    image.check(
        callee + 0xB8, _arm_cell(11, image.cell(b"model-restricted-")), "command switch"
    )

    # /config uses a separate handler. Pass false as the effort persistence
    # argument, keep 'this' undefined, and take the existing no-save exit
    # after updating app state and recording the change for the dialog.
    config = image.unique(
        _arm_cell(1, image.cell(b"tengu_config_model_changed")), "config"
    )
    effort = config + 0x4D8
    image.check(effort, bytes.fromhex("430180d2 e00303aa"), "config effort")
    image.arm_call(effort + 8)
    save = config + 0x6F4
    image.check(save, _word(0x35000360), "config save")
    image.check(save + 0x6C, _word(0xD2800153), "config skip")
    return {
        header: _arm_cell(2, image.cell(b"This session only")),
        prop: _word(0xD2800140),  # mov x0, #10 (JS undefined)
        inline: _word(0x14000008),  # b +32
        command: _word(0xD503201F),  # nop
        effort: _word(0xD28000C3) + _word(0xD2800140),  # x3 = false, x0 = undefined
        save: _word(0x1400001B),  # b +108
    }


def _x86(image: _Image) -> dict[int, bytes]:
    # Same four paths as arm64. The two JS tags are false = 6, undefined = 10.
    header = (
        image.unique(
            bytes.fromhex("49854dd8 750a b9") + _word(image.cell(_HEADER)), "picker"
        )
        + 7
    )
    image.x86_call(header + 4)
    start = image.data.rfind(bytes.fromhex("554889e5"), image.start, header)
    prop = start + 0x84
    _require(
        image.x86_call(prop) == image.x86_call(prop - 0x1C), "picker property reads"
    )
    image.check(
        prop + 5, bytes.fromhex("4889442470 48894310"), "onSetDefault spill and capture"
    )

    inline = image.unique(
        bytes.fromhex("7406 418d4e07 eb14 85f6 740c b9")
        + _word(image.cell(b"this_computer")),
        "inline command",
    )
    image.check(inline + 24, bytes.fromhex("418d4e06"), "inline false")
    image.check(
        inline - 0x47,
        b"\xbf" + _word(image.cell(b"tengu_model_command_inline")),
        "inline event",
    )

    command = (
        image.unique(bytes.fromhex("f645ac01 7467 4c89f9 4889da 488b45b8"), "command")
        + 4
    )
    image.check(command + 32, bytes.fromhex("458d5e06 4c891c24"), "command false")
    callee = image.x86_call(command + 40)
    image.check(
        callee + 0xB1,
        b"\xb8" + _word(image.cell(b"model-restricted-")),
        "command switch",
    )

    config = (
        image.unique(
            bytes.fromhex("48894e18 48894620 bf")
            + _word(image.cell(b"tengu_config_model_changed")),
            "config",
        )
        + 8
    )
    effort = config + 0x44B
    image.check(effort, bytes.fromhex("418d4e0a 488b75e0 4889cf e8"), "config effort")
    save = config + 0x654
    image.check(save, bytes.fromhex("754b 4c89ff"), "config save")
    image.check(save + 0x4D, bytes.fromhex("458d7e0a"), "config skip")
    return {
        header: _word(image.cell(b"This session only")),
        prop: b"\xb8" + _word(10),  # mov eax, 10
        inline: b"\xeb\x16",  # jmp to false
        command: b"\x90\x90",  # fall through
        effort + 3: b"\x06",  # lea ecx, [r14 + 6]
        effort + 8: bytes.fromhex("8d7904"),  # lea edi, [rcx + 4] (undefined)
        save: b"\xeb",  # jne -> jmp
    }


def patch(data: bytes) -> bytes:
    image = _Image(data)
    if data.startswith(b"\x7fELF"):
        machine = int.from_bytes(data[18:20], "little")
    elif data.startswith(b"\xcf\xfa\xed\xfe"):
        machine = image.read(4)
    else:
        raise ValueError("expected ELF or Mach-O")
    _require(machine in (183, 62, 0x100000C, 0x1000007), "architecture")
    edits = _arm(image) if machine in (183, 0x100000C) else _x86(image)
    result = bytearray(data)
    for pos, replacement in edits.items():
        _require(image.start <= pos < pos + len(replacement) <= image.end, "edit")
        result[pos : pos + len(replacement)] = replacement
    return bytes(result)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    args = parser.parse_args()
    try:
        args.binary.write_bytes(patch(args.binary.read_bytes()))
    except ValueError as error:
        parser.error(str(error))
