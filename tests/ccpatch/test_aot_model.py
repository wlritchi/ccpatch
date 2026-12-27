"""Structural checks and opt-in real terminal tests for the AOT model patch."""

import json
import os
import shutil
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

import pytest

from ccpatch.aot_model import _Image, patch


def test_reject_wrong_image() -> None:
    with pytest.raises(ValueError, match="image"):
        patch(b"not an image")
    with pytest.raises(ValueError, match="version"):
        patch(b"BUNAOT01" + bytes(1024))


def test_model_patch_drift() -> None:
    path = os.environ.get("CCPATCH_AOT_MODEL_INPUT")
    if not path:
        pytest.skip("set CCPATCH_AOT_MODEL_INPUT to the pristine executable")
    data = Path(path).read_bytes()
    image = _Image(data)
    result = patch(data)
    assert len(result) == len(data)
    assert result[: image.start] == data[: image.start]
    assert result[image.end :] == data[image.end :]
    with pytest.raises(ValueError, match="picker"):
        patch(result)
    for anchor in (
        b"tengu_model_command_inline",
        b"tengu_config_model_changed",
        b"This session only",
    ):
        with pytest.raises(ValueError):
            patch(data.replace(anchor, b"?" * len(anchor)))


class Terminal:
    def __init__(self, home: Path, url: str) -> None:
        wrapper = os.environ.get("CCPATCH_STOCK_CLAUDE")
        if not wrapper:
            pytest.skip("set CCPATCH_STOCK_CLAUDE to the AOT wrapper")
        self.wrapper = str(Path(wrapper).resolve())
        self.socket = f"model-{uuid4().hex}"
        tmux = shutil.which("tmux")
        assert tmux, "install tmux to test the real picker"
        self.tmux = tmux
        self.config = home / "config"
        self.work = home / "work"
        runtime = home / "run"
        for directory in (self.config, self.work, runtime):
            directory.mkdir(mode=0o700)
        self.settings = self.config / "settings.json"
        (self.config / ".claude.json").write_text(
            json.dumps(
                {
                    "hasCompletedOnboarding": True,
                    "theme": "dark",
                    "customApiKeyResponses": {"approved": ["local-test-key"]},
                    "projects": {str(self.work): {"hasTrustDialogAccepted": True}},
                }
            )
        )
        self.env = {
            "HOME": str(home),
            "PATH": os.environ["PATH"],
            "TMPDIR": str(home),
            "XDG_RUNTIME_DIR": str(runtime),
            "CLAUDE_CONFIG_DIR": str(self.config),
            "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
            "CLAUDE_CODE_DISABLE_OFFICIAL_MARKETPLACE_AUTOINSTALL": "1",
            "ANTHROPIC_API_KEY": "local-test-key",
            "ANTHROPIC_BASE_URL": url,
            "TERM": "xterm-256color",
        }

    def run(self, *args: str, check: bool = True) -> str:
        return subprocess.run(  # noqa: S603 - private server and isolated home
            [self.tmux, "-L", self.socket, "-f", "/dev/null", *args],
            cwd=self.work,
            env=self.env,
            capture_output=True,
            text=True,
            check=check,
            timeout=10,
        ).stdout

    def start(self, name: str, ready: str = "API Usage Billing") -> None:
        self.run("new-session", "-d", "-s", name, "-x", "124", "-y", "44", self.wrapper)
        self.wait(name, ready)

    def wait(self, name: str, expected: str) -> str:
        deadline = time.monotonic() + 30
        while True:
            screen = self.run("capture-pane", "-p", "-t", name)
            if expected in screen:
                return screen
            assert time.monotonic() < deadline, screen
            time.sleep(0.1)

    def send(self, name: str, *keys: str) -> None:
        for key in keys:
            self.run("send-keys", "-t", name, key)
            time.sleep(0.15)


@pytest.fixture
def terminal(
    tmp_path: Path, recording_server: tuple[str, list[dict[str, object]]]
) -> Iterator[Terminal]:
    term = Terminal(tmp_path, recording_server[0])
    try:
        yield term
    finally:
        term.run("kill-server", check=False)


def _snapshot(path: Path) -> tuple[bytes, int, int]:
    stat = path.stat()
    # A save followed by a restore changes ctime even for identical content.
    return path.read_bytes(), stat.st_ino, stat.st_ctime_ns


def test_sessions(
    terminal: Terminal, recording_server: tuple[str, list[dict[str, object]]]
) -> None:
    t = terminal
    bodies = recording_server[1]
    target = t.config / "defaults.json"
    target.write_text(
        json.dumps(
            {
                "model": "sonnet",
                "effortLevel": "medium",
                "language": "English",
                "modelSettings": {"claude-opus-5-6": {"effortLevel": "high"}},
            }
        )
    )
    t.settings.symlink_to(target.name)
    original = _snapshot(target)

    def unchanged() -> None:
        assert t.settings.is_symlink() and t.settings.samefile(target)
        assert _snapshot(target) == original

    def turn(name: str, marker: str, model: str, effort: str) -> None:
        t.send(name, marker, "Enter")
        deadline = time.monotonic() + 30
        while True:
            for body in bodies:
                if body.get("tools") and marker in json.dumps(body.get("messages")):
                    assert str(body.get("model")).startswith("claude-" + model)
                    output = body.get("output_config")
                    assert (
                        isinstance(output, dict) and output.get("effort") == effort
                    ), output
                    t.wait(name, "mock reply")
                    return
            assert time.monotonic() < deadline, t.run("capture-pane", "-p", "-t", name)
            time.sleep(0.1)

    t.start("one")
    t.start("two")
    t.send("one", "/model haiku", "Enter")
    assert "for this session only" in t.wait("one", "Set model to Haiku")
    unchanged()
    turn("two", "concurrent-default", "sonnet", "medium")
    t.send("one", "/model", "Enter")
    screen = t.wait("one", "Select model")
    assert "This session only" in screen and "enter to confirm" in screen
    assert "default for new sessions" not in screen and "enter to save" not in screen
    t.send("one", "Up", "Left", "Enter")
    assert "for this session only with low effort" in t.wait(
        "one", "Set model to Sonnet"
    )
    unchanged()
    turn("one", "picker-choice", "sonnet", "low")

    t.send("two", "/config model=haiku", "Enter")
    t.wait("two", "Set Model to haiku")
    unchanged()
    t.send("two", "/config", "Enter")
    t.wait("two", "Search settings")
    t.send("two", "model", "Down", "Enter")
    t.wait("two", "This session only")
    t.send("two", "Up", "Right", "Enter")
    t.wait("two", "sonnet \u203a")
    t.send("two", "Escape")
    t.wait("two", "Set model to sonnet")
    unchanged()
    turn("two", "config-choice", "sonnet", "high")

    t.send("one", "/model default", "Enter")
    t.wait("one", "Switch model?")
    t.send("one", "Escape")
    t.wait("one", "Kept model")
    unchanged()
    t.send("one", "/model default", "Enter")
    t.wait("one", "Switch model?")
    t.send("one", "Enter")
    screen = t.wait("one", "(default) for this session only")
    assert "saved as your default" not in screen
    unchanged()
    t.start("fresh")
    turn("fresh", "fresh-default", "sonnet", "medium")
    unchanged()

    # A separate /effort is deliberately persistent.
    t.send("fresh", "/effort low", "Enter")
    t.wait("fresh", "saved as your default")
    saved = json.loads(t.settings.read_bytes())
    assert saved["model"] == "sonnet" and saved["language"] == "English"
    assert saved["modelSettings"]["claude-opus-5-6"]["effortLevel"] == "high"
    assert any(
        key.startswith("claude-sonnet-") and entry["effortLevel"] == "low"
        for key, entry in saved["modelSettings"].items()
    )


def test_invalid_settings(terminal: Terminal) -> None:
    t = terminal
    t.settings.write_text("{broken")
    original = _snapshot(t.settings)
    t.start("invalid", "Continue without these settings")
    t.send("invalid", "Down", "Down", "Enter")
    t.wait("invalid", "API Usage Billing")
    t.send("invalid", "/model haiku", "Enter")
    assert "for this session only" in t.wait("invalid", "Set model to Haiku")
    assert _snapshot(t.settings) == original


def test_hotkey_without_settings(
    terminal: Terminal, recording_server: tuple[str, list[dict[str, object]]]
) -> None:
    t = terminal
    t.start("hotkey")
    t.send("hotkey", "/model sonnet", "Enter")
    t.wait("hotkey", "Set model to Sonnet")
    t.send("hotkey", "M-p")
    t.wait("hotkey", "This session only")
    t.send("hotkey", "Down", "Enter")
    screen = t.wait("hotkey", "Model set to haiku")
    assert "for this session only" in screen.split("Model set to haiku")[-1]
    t.send("hotkey", "hotkey-choice", "Enter")
    t.wait("hotkey", "mock reply")
    assert any(
        str(body.get("model")).startswith("claude-haiku-")
        and "hotkey-choice" in json.dumps(body.get("messages"))
        for body in recording_server[1]
    )
    assert not t.settings.exists()

    # An explicit edit while a session is running becomes the next default.
    t.settings.write_text('{"model":"sonnet","language":"French"}')
    baseline = _snapshot(t.settings)
    t.start("edited")
    t.wait("edited", "Sonnet")
    t.send("edited", "/model haiku", "Enter")
    t.wait("edited", "Set model to Haiku")
    assert _snapshot(t.settings) == baseline
