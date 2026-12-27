"""Apply thinking-expanded to the AOT executable without changing its size."""

import argparse
import struct
from pathlib import Path


def _unique(image: bytearray, name: str, checks: dict[int, bytes]) -> int:
    """Locate one instruction by its operands and neighbours in the code section."""
    matches = []
    pos = image.find(checks[0])
    while pos >= 0:
        if all(
            pos + d >= 0 and image.startswith(op, pos + d) for d, op in checks.items()
        ):
            matches.append(pos)
        pos = image.find(checks[0], pos + 1)
    if len(matches) != 1:
        raise ValueError(
            f"thinking-expanded: expected one {name}, found {len(matches)}"
        )
    return matches[0]


def _word(n: int) -> bytes:
    return struct.pack("<I", n)


def _literal(reg: int, text: bytes) -> bytes:
    """arm64 movz followed by three movk instructions."""
    return b"".join(
        _word(op | (part << 5) | reg)
        for op, part in zip(
            (0xD2800000, 0xF2A00000, 0xF2C00000, 0xF2E00000),
            struct.unpack("<4H", text),
            strict=True,
        )
    )


def _arm64(code: bytearray) -> None:
    # After classifying a tool, skip just the inline thinking extractor.
    # Take its existing 'undefined' edge even for a non-tool row. The next
    # null test still runs the neighbouring memory-save extractor.
    group = _unique(
        code,
        "summary extractor",
        {
            -4: _word(0xF100081F),  # cmp x0, #2 (null)
            0: _word(0x54001581),  # b.ne +0x2b0
            0x4C: _literal(5, b"assistan"),
            0x68: _word(0x7101D07F),  # cmp w3, #'t'
            0x120: _literal(9, b"thinking"),
            0x2B0: _word(0xD2800140),  # mov x0, #10 (undefined)
            0x2BC: _word(0xF100083F),  # cmp x1, #2
        },
    )

    # The ordinary thinking case follows the separate narration case.
    # Two truth tests branch over return null to a four-input memo. Check
    # slots 56..59 and the exact stack loads and stores for the two flags.
    transcript = _word(0xF84783E7)  # ldur x7, [sp, #120]
    verbose = _word(0xF84483E5)  # ldur x5, [sp, #72]
    render = _unique(
        code,
        "thinking renderer",
        {
            -20: transcript,
            -12: _word(0x54000161),
            -8: verbose,
            0: _word(0x54000121),  # b.ne +36
            4: _word(0xB27F03E0),  # mov x0, #2
            36: _word(0xF84A83E0),
            40: _word(0xB27D0BE1),
            **{64 + 24 * i: _word(0xD2800001 | ((57 + i) << 5)) for i in range(3)},
            180: transcript + _word(0xF8028007),
            200: verbose + _word(0xF8030005),
        },
    )
    if (group | render) & 3:
        raise ValueError("thinking-expanded: unaligned arm64 instruction")
    struct.pack_into("<I", code, group, 0x140000AC)  # b +0x2b0
    struct.pack_into("<I", code, render, 0x14000009)  # b +36
    # JS true is 7. Only change the props passed to this child.
    struct.pack_into("<I", code, render + 180, 0xD28000E7)
    struct.pack_into("<I", code, render + 200, 0xD28000E5)


def _x64(code: bytearray) -> None:
    group = _unique(
        code,
        "summary extractor",
        {
            -4: bytes.fromhex("48 83 f8 02"),  # cmp rax, 2
            0: bytes.fromhex("0f 85 dc 02 00 00"),  # jne +0x2e2
            0x48: bytes.fromhex("48 3b 3d"),  # cmp rdi, [rip+disp32]
            0x55: bytes.fromhex("80 7e 08 74"),  # last 't' of assistant
            0x139: bytes.fromhex("48 3b 15"),  # cmp rdx, [rip+disp32]
            0x2E2: bytes.fromhex("41 8d 46 0a"),  # undefined
            0x2EF: bytes.fromhex("48 83 f9 02"),  # cmp rcx, 2
        },
    )
    for offset, text in ((0x48, b"assistan"), (0x139, b"thinking")):
        cmp_at = group + offset
        address = cmp_at + 7 + struct.unpack_from("<i", code, cmp_at + 3)[0]
        if address < 0 or not code.startswith(text, address):
            raise ValueError("thinking-expanded: unexpected extractor literal")

    transcript = bytes.fromhex("4c 8b a4 24 10 01 00 00")  # r12 from rsp+272
    verbose = bytes.fromhex("48 8b 8c 24 c0 00 00 00")  # rcx from rsp+192
    render = _unique(
        code,
        "thinking renderer",
        {
            -28: transcript,
            -15: bytes.fromhex("75 1e"),
            -13: bytes.fromhex("48 8b b4 24 c0 00 00 00"),
            0: bytes.fromhex("75 17 41 8d 46 02"),  # jne over return null
            **{33 + 32 * i: bytes((0x41, 0x8D, 0x76, 56 + i)) for i in range(4)},
            198: transcript + bytes.fromhex("4c 89 60 28"),
            217: verbose + bytes.fromhex("48 89 48 30"),
        },
    )
    # nop + jmp rel32 keeps the displacement. jmp rel8 replaces short jne.
    code[group : group + 2] = b"\x90\xe9"
    code[render] = 0xEB
    # mov r12/rcx, 7 followed by a nop, the size of each stack load.
    code[render + 198 : render + 206] = bytes.fromhex("49 c7 c4 07 00 00 00 90")
    code[render + 217 : render + 225] = bytes.fromhex("48 c7 c1 07 00 00 00 90")


def patch(image: bytearray, arch: str) -> None:
    magic = b"BUNAOT01"
    starts = [i for i in range(0, len(image), 4096) if image.startswith(magic, i)]
    if len(starts) != 1 or len(image) - starts[0] < 0x50:
        raise ValueError("thinking-expanded: expected one Bun AOT image")
    base = starts[0]
    size, offset, length = struct.unpack_from("<QQQ", image, base + 32)
    version = struct.unpack_from("<I", image, base + 72)[0]
    if version != 6 or not 0 < offset < offset + length <= size <= len(image) - base:
        raise ValueError("thinking-expanded: unknown AOT layout")
    start = base + offset
    code = image[start : start + length]
    {"arm64": _arm64, "x64": _x64}[arch](code)
    if len(code) != length:
        raise ValueError("thinking-expanded: code size changed")
    image[start : start + length] = code


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("arch", choices=["arm64", "x64"])
    parser.add_argument("binary", type=Path)
    args = parser.parse_args()
    data = bytearray(args.binary.read_bytes())
    try:
        patch(data, args.arch)
    except ValueError as error:
        parser.error(str(error))
    args.binary.write_bytes(data)
