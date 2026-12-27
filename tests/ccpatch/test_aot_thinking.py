"""Drift checks for the completed-thinking AOT edits."""

import os
import struct
from pathlib import Path

import pytest

from ccpatch.aot_thinking import _unique, patch


def test_reject_unknown_layout() -> None:
    with pytest.raises(ValueError, match="Bun AOT image"):
        patch(bytearray(80), "arm64")
    image = bytearray(b"BUNAOT01") + bytearray(120)
    struct.pack_into("<QQQ", image, 32, 128, 80, 48)
    with pytest.raises(ValueError, match="unknown AOT layout"):
        patch(image, "arm64")
    struct.pack_into("<I", image, 72, 6)
    with pytest.raises(ValueError, match="summary extractor"):
        patch(image, "arm64")
    with pytest.raises(ValueError, match="unknown AOT layout"):
        patch(image[:-1], "arm64")


def test_require_one_complete_match() -> None:
    checks = {-1: b"a", 0: b"b", 2: b"d"}
    assert _unique(bytearray(b"bbcdabcd"), "site", checks) == 5
    for data in (b"abce", b"abcdabcd"):
        with pytest.raises(ValueError, match="expected one site"):
            _unique(bytearray(data), "site", checks)


@pytest.mark.parametrize(
    "platform", ["linux-arm64", "linux-x64", "darwin-arm64", "darwin-x64"]
)
def test_native_thinking_edits(platform: str) -> None:
    path = os.environ.get("CCPATCH_THINKING_INPUTS")
    if not path:
        pytest.skip("set CCPATCH_THINKING_INPUTS to a directory of unpacked binaries")
    source = Path(path, platform).read_bytes()
    image = bytearray(source)
    arch = platform.split("-")[1]
    patch(image, arch)
    assert len(image) == len(source)
    # Only the branch in each function and two loads of JS true may change.
    # Compare pages first to avoid scanning the entire executable in Python.
    changes = [
        i
        for page in range(0, len(image), 4096)
        if image[page : page + 4096] != source[page : page + 4096]
        for i in range(page, min(page + 4096, len(image)))
        if image[i] != source[i]
    ]
    group = changes[0]
    render = next(i for i in changes if i > group + 4)
    if arch == "arm64":
        edits = {
            group: "ac000014",
            render: "09000014",
            render + 180: "e70080d2",
            render + 200: "e50080d2",
        }
    else:
        edits = {
            group: "90e9dc020000",
            render: "eb17",
            render + 198: "49c7c40700000090",
            render + 217: "48c7c10700000090",
        }
    for pos, expected in edits.items():
        op = bytes.fromhex(expected)
        assert image[pos : pos + len(op)] == op
        image[pos : pos + len(op)] = source[pos : pos + len(op)]
    assert image == source

    # Drift at the renderer must stop even the earlier grouping edit.
    image[render] ^= 1
    with pytest.raises(ValueError, match="thinking renderer"):
        patch(image, arch)
    image[render] ^= 1
    assert image == source
