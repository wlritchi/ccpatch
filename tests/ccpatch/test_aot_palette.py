"""Execute the actual map initializer, stubbing only the runtime calls."""

import os
import struct
from pathlib import Path

import pytest

from ccpatch.aot_palette import _KEYS, _locate, _Map, recolour
from ccpatch.patches import _CATPPUCCIN_MACCHIATO


def test_keys_are_a_permutation() -> None:
    assert len(set(_KEYS)) == len(_KEYS) == 24
    assert set(_KEYS) == set(_CATPPUCCIN_MACCHIATO)


def test_missing_image_is_not_modified() -> None:
    data = bytearray(b"\x7fELF\x02\x01" + bytes(12) + b"\xb7\0")
    before = bytes(data)
    with pytest.raises(ValueError, match="one aligned Bun image"):
        recolour(data)
    assert data == before


def _execute(plan: _Map, start: int) -> dict[str, tuple[int, ...]]:
    uc = pytest.importorskip("unicorn", reason="run with uv run --with unicorn==2.1.4")
    arm = plan.image.arm
    if arm:
        reg = pytest.importorskip("unicorn.arm64_const")
        cpu = uc.Uc(uc.UC_ARCH_ARM64, uc.UC_MODE_ARM)
        key, value, mapping = (
            reg.UC_ARM64_REG_X0,
            reg.UC_ARM64_REG_X1,
            reg.UC_ARM64_REG_X8,
        )
        cpu.reg_write(reg.UC_ARM64_REG_X27, 0xFFFE000000000000)
        cpu.reg_write(reg.UC_ARM64_REG_X26, 0x10000)
        cpu.reg_write(key, 0xABCD)
        ret = bytes.fromhex("c0 03 5f d6")
    else:
        reg = pytest.importorskip("unicorn.x86_const")
        cpu = uc.Uc(uc.UC_ARCH_X86, uc.UC_MODE_64)
        key, value, mapping = reg.UC_X86_REG_RDI, reg.UC_X86_REG_RSI, reg.UC_X86_REG_R8
        cpu.reg_write(reg.UC_X86_REG_RSP, 0x14000)
        cpu.reg_write(reg.UC_X86_REG_RBP, 0x15000)
        cpu.reg_write(reg.UC_X86_REG_RAX, 0xABCD)
        ret = b"\xc3"

    cpu.mem_map(0x10000, 0x10000)
    cpu.mem_write(0x15000 - 24, struct.pack("<Q", 0xABCD))
    image = plan.image
    # The unchanged x64 loads still address the original read-only pool.
    if not arm:
        cpu.mem_map(image.stop, image.end - image.stop)
        cpu.mem_write(image.stop, bytes(image.data[image.stop : image.end]))
    pages = set()

    def write(address: int, code: bytes) -> None:
        for page in range(address & ~4095, address + len(code), 4096):
            if page not in pages:
                cpu.mem_map(page, 4096)
                pages.add(page)
        cpu.mem_write(address, code)

    write(start, bytes(image.data[start : plan.at]))
    # Defer string resolution until insertion, leaving each cell number in
    # the key register. Use a real return for every call to check the ABI.
    for target in plan.targets.values():
        write(target, ret)

    result = {}
    allocated = 0

    def stub(_cpu: object, address: int, _size: int, _data: object) -> None:
        nonlocal allocated
        if address == plan.targets["allocate"]:
            cpu.reg_write(key if arm else value, 0x18000 + allocated * 64)
            allocated += 1
        elif address == plan.targets["insert"]:
            assert cpu.reg_read(mapping) == 0xABCD
            name = image.name(cpu.reg_read(key))
            assert name not in result
            fields = cpu.mem_read(cpu.reg_read(value) + 24, 32)
            result[name] = struct.unpack("<4Q", fields)

    cpu.hook_add(uc.UC_HOOK_CODE, stub)
    cpu.emu_start(start, plan.at, count=1000)
    assert allocated == 19
    return result


def test_native_scope_map() -> None:
    binary = os.environ.get("CCPATCH_PALETTE_INPUT")
    if not binary:
        pytest.skip("set CCPATCH_PALETTE_INPUT to an original package/claude")
    data = bytearray(Path(binary).read_bytes())
    plan = _locate(data)
    start = plan.at
    plan.plan()
    end = plan.at
    before = bytes(data)
    recolour(data)
    assert len(data) == len(before)
    assert memoryview(data)[:start] == memoryview(before)[:start]
    assert memoryview(data)[end:] == memoryview(before)[end:]
    assert _execute(plan, start) == {
        name: tuple(0xFFFE000000000000 | c for c in (*rgb, 255))
        for name, rgb in _CATPPUCCIN_MACCHIATO.items()
    }
    # Even a mismatch at the final key must leave every earlier slot alone.
    data[start:end] = before[start:end]
    at = plan.keys["subst"][0]
    data[at] ^= 0x20
    changed = data[start:end]
    with pytest.raises(ValueError, match="key"):
        recolour(data)
    assert data[start:end] == changed

    # A 25th insertion or a second copy requires review.
    data[start:end] = before[start:end]
    data[end : end + 8] = data[start : start + 8]
    with pytest.raises(ValueError, match="store"):
        recolour(data)
    data[end : end + 128] = data[start - 4 : start + 124]
    with pytest.raises(ValueError, match="2 map starts"):
        recolour(data)
