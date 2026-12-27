"""Stock wrapper and private-daemon checks for CC_BG_LOW_MEM_MB."""

import json
import mmap
import os
import platform
import re
import shutil
import struct
import subprocess
import sys
import time
from pathlib import Path

import pytest

from ccpatch.aot_low_memory import locate
from ccpatch.patches import BG_LOW_MEM_ENV

_NORMALIZE = Path(__file__).parents[2] / "src/ccpatch/bg_low_memory.cjs"


@pytest.mark.parametrize(
    "raw, expected",
    [
        (None, None),
        ("", None),
        (" \t", None),
        ("abc", None),
        ("12MB", None),
        ("NaN", None),
        ("Infinity", None),
        ("1e309", None),
        ("0", 0),
        ("-0", -0.0),
        ("-0.5", -0.5),
        (" 2048 ", 2048),
        ("1e3", 1000),
        ("0x400", 1024),
        ("0o10", 8),
        ("0b11", 3),
        ("5e-324", 5e-324),
    ],
)
@pytest.mark.parametrize("target", ["linux", "darwin"])
def test_threshold_bits(raw: str | None, expected: float | None, target: str) -> None:
    node = shutil.which("node")
    if not node:
        pytest.skip("node is unavailable")
    result = subprocess.run(  # noqa: S603 - wrapper helper, no user code
        [node, _NORMALIZE, target],
        env={} if raw is None else {BG_LOW_MEM_ENV: raw},
        check=True,
        text=True,
        capture_output=True,
    )
    if expected is None:
        assert result.stdout == ""
    elif target == "darwin":
        assert result.stdout == ("pressure" if expected > 0 else "disabled")
    else:
        assert result.stdout == struct.pack(">d", expected).hex()


@pytest.fixture
def launcher() -> Path:
    wrapper = os.environ.get("CCPATCH_STOCK_CLAUDE")
    if not wrapper:
        pytest.skip("set CCPATCH_STOCK_CLAUDE to the stock wrapper")
    return Path(wrapper).resolve()


def test_guard_rejects_drift(launcher: Path) -> None:
    # Copy-on-write. No change reaches the installed executable.
    original = launcher.parents[1] / "libexec/claude-code/claude"
    arm = platform.machine() in {"arm64", "aarch64"}
    with (
        original.open("rb") as f,
        mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_COPY) as image,
    ):
        start, _, scale, slow = locate(image, arm)
        for target in (start, scale, slow, scale + 28):
            image[target] ^= 1
            with pytest.raises(ValueError, match="AOT low-memory layout"):
                locate(image, arm)
            image[target] ^= 1


# Never exhaust memory. The fixture's private flag and a valid override
# deliberately disagree. macOS ignores the magnitude while pressure is normal.
@pytest.mark.parametrize(
    "raw, flag, variant, low, print_patch",
    [
        (None, 10**9, "claude-code", True, True),
        ("12MB", 10**9, "claude-code", True, True),
        ("0", 10**9, "disabled", False, True),
        ("-0.5", 10**9, "disabled", False, True),
        ("1", 10**9, "pressure", False, True),
        ("0", 10**9, "disabled", False, False),
        (" 1e9 ", 0, "pressure", True, True),
    ],
)
def test_private_daemon_threshold(
    raw: str | None,
    flag: int,
    variant: str,
    low: bool,
    print_patch: bool,
    launcher: Path,
    tmp_path: Path,
    recording_server: tuple[str, list[dict[str, object]]],
) -> None:
    url, bodies = recording_server
    config, work, runtime = (tmp_path / d for d in ("config", "work", "run"))
    for directory in (config, work, runtime):
        directory.mkdir(mode=0o700)
    flags = {"tengu_bg_low_mem_mb": flag, "ccpatch_fixture": True}
    settings = config / ".claude.json"
    settings.write_text(
        json.dumps(
            {
                "hasCompletedOnboarding": True,
                "theme": "dark",
                "customApiKeyResponses": {"approved": ["local-test-key"]},
                "projects": {str(work): {"hasTrustDialogAccepted": True}},
                "cachedGrowthBookFeatures": flags,
                "cachedGrowthBookFeaturesAt": 1,
            }
        )
    )
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(tmp_path),
        "TMPDIR": str(tmp_path),
        "XDG_RUNTIME_DIR": str(runtime),
        "CLAUDE_CONFIG_DIR": str(config),
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
        "CLAUDE_CODE_DISABLE_OFFICIAL_MARKETPLACE_AUTOINSTALL": "1",
        "DISABLE_TELEMETRY": "1",
        "CLAUDE_CODE_GB_DISK_CACHE_WHEN_TELEMETRY_OFF": "1",
        "ANTHROPIC_API_KEY": "local-test-key",
        "ANTHROPIC_BASE_URL": url,
        "TERM": "xterm-256color",
    }
    if raw is not None:
        env[BG_LOW_MEM_ENV] = raw

    # Exercise the combined memory and print-mode override in a real worker.
    if not print_patch:
        env["CCPATCH_THINKING_SUMMARIES"] = "0"

    def claude(*args: str) -> str:
        result = subprocess.run(  # noqa: S603 - isolated home, daemon and loopback mock
            [launcher, *args],
            env=env,
            cwd=work,
            stdin=subprocess.DEVNULL,
            timeout=45,
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        return result.stdout

    def dispatch(marker: str) -> str:
        output = claude("--bg", marker)
        match = re.search(r"backgrounded · ([\w-]+)", output)
        assert match, output
        deadline = time.monotonic() + 30
        state = config / "jobs" / match[1] / "state.json"
        sid = json.loads(state.read_text())["sessionId"]
        while not any(
            "mock reply" in path.read_text()
            for path in config.glob(f"projects/*/{sid}.jsonl")
        ):
            assert time.monotonic() < deadline, f"no completed mock turn for {marker}"
            time.sleep(0.1)
        assert any(marker in json.dumps(body.get("messages")) for body in bodies)
        return match[1]

    lock = config / "daemon.lock"
    try:
        dispatch("first-marker")
        daemon = json.loads(lock.read_text())
        assert daemon["spawnedBy"]["cwd"] == str(work)
        binary = variant
        if variant != "claude-code" and sys.platform != "darwin":
            binary = "override"
        if not print_patch:
            binary += "/no-print-patch"
        assert Path(daemon["launchTarget"]).samefile(
            launcher.parents[1] / "libexec" / binary / "claude"
        )
        # The second spawn checks memory. Change the client environment to
        # the opposite extreme and ensure the existing daemon keeps its own.
        env[BG_LOW_MEM_ENV] = "0" if low else "1e9"
        job = dispatch("second-marker")
        assert json.loads(lock.read_text())["pid"] == daemon["pid"]
        log = (config / "daemon.log").read_text()
        if low and sys.platform != "darwin":
            assert "bg: low memory" in log and f"before spawning {job}" in log, log
        else:
            assert "bg: low memory" not in log and "bg spare spawned" in log, log
        assert json.loads(settings.read_text())["cachedGrowthBookFeatures"] == flags
    finally:
        if lock.exists() and json.loads(lock.read_text())["spawnedBy"]["cwd"] == str(
            work
        ):
            claude("daemon", "stop", "--any")
