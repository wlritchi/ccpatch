"""Build the opt-in background memory guard from a Bun AOT executable.

Replace only the inline cache's fast path. On Linux, keep the original
callable in the unused threshold slot across getenv. If the private variable
is missing (e.g. a direct re-exec), use the original generic flag call.
Both libc calls use the host ABI and cannot call JS or trigger JS GC. No
JS call, stack adjustment, frame map or exception site moves.
"""

import argparse
import mmap
import re
import shutil
import struct
import subprocess
import tempfile
from pathlib import Path

_FLAG = b"tengu_bg_low_mem_mb"

# The existing frame has saved LR and d8 on arm64, or pushed one word on
# x64. The stack is 16-byte aligned. Only the input to the first multiply
# changes. Rejoin with the unboxed MB in d0 / xmm0 on the override path.
_ARM = """
    str x0, [sp]
    adr x0, key
    movz w16, #:abs_g0_nc:envslot
    movk w16, #:abs_g1:envslot
    ldr x16, [x16]
    blr x16
    cbz x0, fallback
    mov x1, #0
    mov x2, #16
    movz w16, #:abs_g0_nc:parseslot
    movk w16, #:abs_g1:parseslot
    ldr x16, [x16]
    blr x16
    fmov d0, x0
    b scale
fallback:
    ldr x0, [sp]
    b slow
"""
_X64 = """
    mov %rax, (%rsp)
    lea key(%rip), %rdi
    call *envslot
    test %rax, %rax
    je fallback
    mov %rax, %rdi
    xor %esi, %esi
    mov $16, %edx
    call *parseslot
    movq %rax, %xmm0
    jmp scale
fallback:
    mov (%rsp), %rax
    jmp slow
"""


def _require(ok: bool, what: str) -> None:
    if not ok:
        raise ValueError(f"unexpected AOT low-memory layout: {what}")


def _unique(data: mmap.mmap, key: bytes, start: int, end: int) -> int:
    pos = data.find(key, start, end)
    _require(pos >= 0 and data.find(key, pos + 1, end) == -1, f"expected one {key!r}")
    return pos


def _cell(data: mmap.mmap, image: int) -> int:
    # Format 6 stores (text offset << 7 | length) for placed constants.
    _require(struct.unpack_from("<I", data, image + 0x48)[0] == 6, "image format")
    text, size = struct.unpack_from("<II", data, image + 0xD8)
    table, length = struct.unpack_from("<II", data, image + 0xE8)
    text += image
    table += image
    name = _unique(data, _FLAG, text, text + size)
    word = struct.pack("<I", (name - text) << 7 | len(_FLAG))
    offset = _unique(data, word, table, table + length) - table
    _require(offset % 4 == 0, "unaligned flag cell")
    return offset // 4


def _arm_sites(
    data: mmap.mmap, code: int, end: int, cell: int
) -> tuple[int, int, int, int]:
    """Return edit bounds, first multiply setup and generic flag path."""
    # movz/movk x1, cell. Both branches load the same key.
    load = struct.pack(
        "<II", 0xD2800001 | (cell & 65535) << 5, 0xF2A00001 | (cell >> 16) << 5
    )
    fast = data.find(load, code, end)
    _require(fast >= 0 and fast % 4 == 0, "arm64 key")
    slow = _unique(data, load, fast + 1, end)
    start, join, scale = fast - 36, fast + 40, fast + 52

    def word(pos: int) -> int:
        return struct.unpack_from("<I", data, pos)[0]

    _require(
        slow == fast + 460
        and word(start - 24) == 0xD10083FF  # sub sp, sp, #32
        and word(start - 8) == 0xFC0183E8
        and word(start - 4) >> 26 == 0b100101,  # BL
        "arm64 frame",
    )
    _require(
        word(start) == 0xEA1C001F
        and word(start + 4) == 0x54000F61
        and word(fast - 4) == 0x37000E81,
        "arm64 slow branches",
    )
    _require(
        word(fast + 12) == 0x91100362
        and word(slow + 28) == 0x91100361
        and word(slow + 56) == 0x17FFFF89,
        "arm64 defaults and rejoin",
    )
    _require(word(join) == 0xEB1B001F and word(scale - 4) == 0x1E620000, "arm64 unbox")
    _require(
        struct.unpack_from("<7I", data, scale)
        == (
            0xD2E81210,
            0x9E670201,
            0x1E610800,
            0xD2E81210,
            0x9E670201,
            0x1E610808,
            0x1E602108,
        ),
        "arm64 scale and zero comparison",
    )
    _require(
        struct.unpack_from("<3I", data, fast + 164)
        == (0xD28C2DA9, 0xF2ADEC69, 0xF2C00E69)
        and word(scale + 28) == 0x540001C8  # b.hi to platform check
        and word(fast + 180) == 0x54000400  # b.eq to pressure reader
        and word(fast + 312) == 0xF100281F  # level !== undefined
        and word(fast + 352) == 0x6B01001F,  # compare against critical
        "arm64 pressure path",
    )
    return start, join, scale, slow


def _x64_sites(
    data: mmap.mmap, code: int, end: int, cell: int
) -> tuple[int, int, int, int]:
    # A cell-sized immediate can occur in unrelated code. Require a call
    # to the matching string stub (r13 + esi/edi * 4 + string cells).
    def target(after: int) -> int:
        return after + struct.unpack_from("<i", data, after - 4)[0]

    sites = []
    for match in re.compile(
        b"[\xbe\xbf]" + re.escape(struct.pack("<I", cell)) + b"\xe8"
    ).finditer(data, code, end):
        pos = match.start()
        stub = target(pos + 10)
        index = 0xB5 if data[pos] == 0xBE else 0xBD
        if (
            data[stub : stub + 8]
            == b"\x45\x8b\x9c" + bytes([index]) + b"\x00\x00\x06\x00"
        ):
            sites.append(pos)
    _require(len(sites) == 2, "x64 string loads")
    fast, slow = sites
    start, join, scale = fast - 33, fast + 43, fast + 60
    _require(
        slow == fast + 119
        and data[start - 16 : start - 9] == bytes.fromhex("55 49 3b 65 28 0f 82")
        and data[start - 5] == 0xE8,
        "x64 frame",
    )
    _require(
        data[start : start + 6] == bytes.fromhex("49 85 45 68 0f 85")
        and target(start + 10) == slow
        and data[fast - 2 : fast] == b"\x75\x77",
        "x64 slow branches",
    )
    _require(
        data[slow + 46 : slow + 48] == b"\xeb\x84"
        and data[join : join + 4] == b"\x49\x3b\x45\x60",
        "x64 rejoin",
    )
    for pos in [fast + 24, slow + 25]:
        _require(
            struct.unpack_from("<Q", data, target(pos))[0] == 0xFFFE000000000400,
            "x64 default",
        )
    for pos in [scale, scale + 8]:
        _require(
            data[pos : pos + 4] == b"\xf2\x0f\x59\x05"
            and struct.unpack_from("<d", data, target(pos + 8))[0] == 1024,
            "x64 scale",
        )
    _require(
        data[scale + 16 : scale + 28]
        == bytes.fromhex("f2 0f 11 04 24 0f 57 c9 66 0f 2e c8"),
        "x64 zero comparison",
    )
    _require(
        data[target(fast + 245) : target(fast + 245) + 8] == b"macos\0\0\0"
        and data[scale + 28 : scale + 30] == b"\x72\x78"
        and data[fast + 250 : fast + 252] == b"\x74\x7d"
        and data[fast + 382 : fast + 386] == b"\x48\x83\xf8\x0a"
        and data[fast + 419 : fast + 421] == b"\x39\xf0",
        "x64 pressure path",
    )
    return start, join, scale, slow


def _run(*args: str, source: str | None = None) -> str:
    return subprocess.run(  # noqa: S603 - build tools from Nix
        args, input=source, text=True, stdout=subprocess.PIPE, check=True
    ).stdout


def _imports(path: Path) -> tuple[int, int]:
    # Bun remaps the AOT code separately at run time. On Linux the main
    # executable is ET_EXEC, so its libc slots have fixed addresses even
    # though the code making these two calls can run at any address.
    symbols = _run("llvm-objdump", "-R", str(path))
    pattern = r"^([0-9a-f]+) R_\w+_JUMP_SLOT\s+(getenv|strtoull)$"
    slots = {key: int(value, 16) for value, key in re.findall(pattern, symbols, re.M)}
    _require(len(slots) == 2 and max(slots.values()) < 2**31, "libc imports")
    return slots["getenv"], slots["strtoull"]


def _assemble(
    path: Path, arm: bool, pressure: bool | None, scale: int, slow: int
) -> bytes:
    if pressure is None:
        env, parse = _imports(path)
        source = (_ARM if arm else _X64) + 'key: .asciz "_CCPMB"\n'
    else:
        # A PIE cannot use the absolute Linux slots. On macOS only the
        # sign matters. Supply either 1 MB or 0 and keep the native split.
        if arm:
            source = ("fmov d0, #1.0" if pressure else "movi d0, #0") + "\nb scale\n"
        else:
            source = f"mov ${int(pressure)}, %eax\ncvtsi2sd %eax, %xmm0\njmp scale\n"
        env = parse = 0
    # Link relative to the start of the edit. ELF is an intermediate format
    # on both hosts. Only raw .text bytes go into the original image.
    triple = "aarch64-linux" if arm else "x86_64-linux"
    with tempfile.TemporaryDirectory() as tmp:
        obj = tmp + "/guard.o"
        raw = tmp + "/guard.bin"
        _run("llvm-mc", "-triple=" + triple, "-filetype=obj", "-o", obj, source=source)
        _run(
            "ld.lld",
            "--oformat=binary",
            "--image-base=0",
            "-Ttext=0",
            f"--defsym=scale={scale}",
            f"--defsym=slow={slow}",
            f"--defsym=envslot={env:#x}",
            f"--defsym=parseslot={parse:#x}",
            obj,
            "-o",
            raw,
        )
        edit = Path(raw).read_bytes()
    # Verify the linked relative branches, independently of the assembler.
    jumps = (
        [(len(edit) - (4 if arm else 5), scale)]
        if pressure is not None
        else ([(56, scale), (64, slow)] if arm else [(45, scale), (54, slow)])
    )
    for pos, target in jumps:
        if arm:
            _require(
                struct.unpack_from("<I", edit, pos)[0]
                == 0x14000000 | ((target - pos) // 4),
                "arm64 branch",
            )
        else:
            _require(
                edit[pos] == 0xE9
                and struct.unpack_from("<i", edit, pos + 1)[0] == target - pos - 5,
                "x64 branch",
            )
    return edit


def locate(data: mmap.mmap, arm: bool) -> tuple[int, int, int, int]:
    image = data.rfind(b"BUNAOT01")
    _require(image >= 0 and not image % 4096, "image header")
    _, offset, _, _, size = struct.unpack_from("<5Q", data, image + 32)
    code = image + offset
    _require(code + size <= len(data), "code extent")
    sites = _arm_sites if arm else _x64_sites
    return sites(data, code, code + size, _cell(data, image))


def patch(path: Path, output: Path, platform: str) -> None:
    darwin = platform.startswith("darwin-")
    arm = platform.endswith("-arm64")
    with (
        path.open("rb") as f,
        mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as data,
    ):
        if darwin:
            _require(data[:4] == b"\xcf\xfa\xed\xfe", "Mach-O")
        else:
            _require(
                data[:4] == b"\x7fELF" and struct.unpack_from("<H", data, 16)[0] == 2,
                "Linux ET_EXEC",
            )
        start, join, scale, slow = locate(data, arm)
    variants = {"pressure": True, "disabled": False} if darwin else {"override": None}
    for variant, pressure in variants.items():
        edit = _assemble(path, arm, pressure, scale - start, slow - start)
        _require(0 < len(edit) <= join - start, "edit size")
        target = output / variant / "claude"
        target.parent.mkdir(parents=True)
        with path.open("rb") as src, target.open("xb") as dest:
            shutil.copyfileobj(src, dest)
            dest.seek(start)
            dest.write(edit)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("platform")
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    patch(args.input, args.output, args.platform)
