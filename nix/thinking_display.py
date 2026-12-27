"""Restore the print-mode thinking defaults in the stock Bun AOT image."""

import hashlib
import struct
import sys
from pathlib import Path
from typing import NamedTuple


class Sites(NamedTuple):
    gate: int
    fallback: int
    agent: int
    digest: str


# 2.1.358 file offsets. Check the code around all three edits, including
# branch destinations, before writing anything. Other stock patches may
# already have changed unrelated parts of the same image.
SITES = {
    "linux-arm64": Sites(
        0x9226740,
        0x90EE67C,
        0xACB6464,
        "c65d5e4d54cd23985e0fac30dd1c0c8ce35716dc42b265390903be4fd4cc7271",
    ),
    "darwin-arm64": Sites(
        0x7D69320,
        0x7C42684,
        0x9BD69A0,
        "c97e69821df257b1800a190191bbd83a8b30000a575c1b87dd54b2ce453d76a0",
    ),
    "linux-x64": Sites(
        0x993FCFC,
        0x9921444,
        0xB0807C2,
        "997b151e3eb1c04d54efc197a09fab44fffc824e5b677ff2c1fd66369bc2e326",
    ),
    "darwin-x64": Sites(
        0x8601944,
        0x84AE00D,
        0xA16835C,
        "35dae940deb851c373063a1a4ff07117cd2720eac9fe22d1df296f95e7f6941e",
    ),
}


def fingerprint(image: bytearray, sites: Sites) -> str:
    digest = hashlib.sha256()
    for offset in (sites.gate, sites.fallback, sites.agent):
        digest.update(image[offset - 256 : offset + 384])
    return digest.hexdigest()


def patch(image: bytearray, platform: str) -> None:
    sites = SITES[platform]
    if fingerprint(image, sites) != sites.digest:
        raise ValueError(
            f"{platform}: thinking display code changed. Review the display "
            "default, quiet output fallback and synchronous subagent filter."
        )
    gate, fallback, agent, _ = sites
    # The helper checks the explicit flag first. Take its settings path
    # even in print mode. Only an unset/false setting now returns undefined.
    # For that case reuse the caller's existing no-display path, which sets
    # omitted and displayExplicit=false only for text and nonverbose JSON.
    # In the local sync agent filter preserve any defined session display
    # (formerly just omitted). The updates default is still undefined here.
    # Keep call sites, frame sizes and code length fixed.
    if platform.endswith("-arm64"):
        struct.pack_into("<I", image, gate, 0x1400000E)  # b +56
        struct.pack_into("<I", image, fallback, 0x540003E0)  # b.eq +124
        struct.pack_into(
            "<III",
            image,
            agent,
            0xF100281F,  # cmp x0, #10 (JSC undefined)
            0x54000601,  # b.ne to return original thinking
            0x14000004,  # b to build the omitted copy
        )
    else:
        image[gate] = 0xEB  # short je -> jmp, same displacement
        # Replace a truth test and short branch with a near branch. Keep
        # the spill, pass the result directly in rsi and reuse the caller's
        # two loads of the destination and write cache (platform-specific).
        loads = image[fallback + 7 : fallback + 18]
        image[fallback : fallback + 25] = (
            bytes.fromhex("48 83 f8 0a 0f 84")  # cmp rax,10 / je
            + struct.pack("<i", 181 - 10)
            + bytes.fromhex("48 89 c6")  # mov rsi,rax
            + loads
            + b"\x90"
        )
        image[agent : agent + 21] = (
            bytes.fromhex("48 83 f8 0a 0f 85")  # cmp rax,10 / jne
            + struct.pack("<i", 171 - 10)
            + b"\x90" * 11
        )


if __name__ == "__main__":
    platform, source, output = sys.argv[1:]
    image = bytearray(Path(source).read_bytes())
    patch(image, platform)
    with Path(output).open("xb") as dest:
        dest.write(image)
