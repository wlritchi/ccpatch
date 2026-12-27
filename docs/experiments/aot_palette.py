"""Reproduce the Linux arm64 syntax palette experiment in aot-native-logic.md."""

import argparse
import hashlib
import os
import struct
from pathlib import Path

from ccpatch.patches import _CATPPUCCIN_MACCHIATO, _SYNTAX_DARK_MAP

# Each measured specimen pins the first scope-name load and the SHA-256 of
# the host-tested result. The offsets are only for replaying these two runs.
SPECIMENS = {
    # 2.1.346
    "da5e5a2b886c5d1322ceaeb7f187007f7fb43bed5420e570d8de7f136d2f9efb": (
        0x9C0A204,
        "fcb84e992d60a369e2991af25667ef4efe04f32546277f1a279330083b5f5bf2",
    ),
    # 2.1.354
    "55193c39ec51dd1c4629b69717761f1ce4ff2fa1f119f8d9d99e5a23c27546ef": (
        0xA23164C,
        "97351d22954b442b93b094ce58ca33b0333ac0ecf3d59272b2b512193e395551",
    ),
}

# Byte distances from the first key, in stock map order. Each key load is
# MOVZ/MOVK into x1 for a fresh colour or x0 for a shared colour.
KEY_OFFSETS = (
    0,
    0x54,
    0xA8,
    0xFC,
    0x148,
    0x194,
    0x1E8,
    0x23C,
    0x290,
    0x2E4,
    0x338,
    0x38C,
    0x3E0,
    0x434,
    0x488,
    0x4DC,
    0x4FC,
    0x514,
    0x52C,
    0x578,
    0x598,
    0x5DC,
    0x630,
    0x650,
)

# Reassign keys to the existing allocations. The three slots after attribute
# reuse its gold. Punctuation's and subst's slots reuse the new variable colour.
NEW_KEYS = """
keyword _storage built_in operator literal number string title title.function
variable.language punctuation params comment meta attr attribute type title.class
title.class.inherited variable property symbol regexp subst
""".split()


def add_channel(register: int, value: int) -> int:
    """ADD xN, x27, #value. x27 holds the JSC integer tag."""
    return 0x91000360 | (value << 10) | register


def recolour(image: bytearray) -> None:
    specimen = SPECIMENS.get(hashlib.sha256(image).hexdigest())
    if specimen is None:
        raise ValueError("expected an original Linux arm64 palette specimen")
    base, expected = specimen
    slots = {
        scope: base + offset
        for (scope, *_), offset in zip(_SYNTAX_DARK_MAP, KEY_OFFSETS, strict=True)
    }
    # Read every key before moving any. The register is in the bottom five
    # bits of each instruction and must stay with the destination slot.
    keys = {name: struct.unpack_from("<II", image, at) for name, at in slots.items()}
    for old, new in zip(slots, NEW_KEYS, strict=True):
        at = slots[old]
        reg = keys[old][0] & 31
        lo, hi = keys[new]
        struct.pack_into("<II", image, at, lo & ~31 | reg, hi & ~31 | reg)
        if reg == 0:
            continue  # The existing map insertion reads the colour from x21.

        if old in {"attribute", "operator"}:
            # Keep the colour in x21 across the following insertions. Replace
            # the two moves through x16 in the existing argument shuffle.
            struct.pack_into("<I", image, at + 16, 0xAA0003F5)  # mov x21, x0
            struct.pack_into("<I", image, at + 24, 0xAA1503E1)  # mov x1, x21

        rgb = _CATPPUCCIN_MACCHIATO[new]
        if old in {"literal", "number", "symbol"}:
            # Stock stores one 255 twice for blue and alpha. Two paired
            # stores give the channels independent values in the same space.
            struct.pack_into(
                "<6I",
                image,
                at - 32,
                add_channel(1, rgb[0]),
                add_channel(2, rgb[1]),
                0xA9018801,  # stp x1, x2, [x0, #24]
                add_channel(1, rgb[2]),
                add_channel(2, 255),
                0xA9028801,  # stp x1, x2, [x0, #40]
            )
        else:
            for index, value in enumerate(rgb):
                pos = at - 40 + 8 * index
                struct.pack_into("<I", image, pos, add_channel(image[pos] & 31, value))

    if hashlib.sha256(image).hexdigest() != expected:
        raise ValueError("result differs from the host-tested palette experiment")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stock", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        image = bytearray(args.stock.read_bytes())
        recolour(image)
        with args.output.open("xb") as output:
            output.write(image)
            os.fchmod(output.fileno(), 0o700)
    except (ValueError, OSError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
