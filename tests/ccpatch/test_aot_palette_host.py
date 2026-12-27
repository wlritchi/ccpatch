"""Opt-in comparison of actual stock and patched Code, diff and Markdown output."""

import fcntl
import json
import os
import pty
import re
import select
import signal
import struct
import subprocess
import termios
import time
from pathlib import Path

import pytest

from ccpatch.patches import _CATPPUCCIN_MACCHIATO


def _capture(binary: Path, root: Path, theme: str, url: str) -> bytes:
    config = root / 'config'
    work = root / 'work'
    plugin = root / 'fixture'
    runtime = root / 'run'
    for d in (config, work, runtime, plugin / '.claude-plugin', plugin / 'hooks'):
        d.mkdir(mode=0o700, parents=True)
    (plugin / '.claude-plugin/plugin.json').write_text(
        '{"name":"fixture","version":"1.0.0"}'
    )
    (plugin / 'hooks/hooks.json').write_text('{"modules":["./register.tsx"]}')
    (plugin / 'hooks/register.tsx').write_text(r'''
export const register = (on) => {
  on("ui.render", {component: "AbovePrompt"}, ($, e, next) => {
    const {Box, Text, Code, Markdown} = $.ui.resolve(e);
    return (
      <Box flexDirection="column">
        <Text>BEGINPROBE</Text>
        <Code path="test.ts" source={'class Foo extends Bar {\n  x = 123;\n} // hello\nfunction show(msg) {\n  return "xyz" + this.x;\n}'} />
        <Code path="test.ts" format="diff" source={'@@ -1,2 +1,2 @@\n // context\n-const before = 1;\n+let after = 2;'} />
        <Markdown text={'```python\ndef plain(): pass\n```'} />
        <Text>ENDPROBE</Text>
      </Box>
    );
  });
};
''')
    (config / '.claude.json').write_text(
        json.dumps(
            {
                'hasCompletedOnboarding': True,
                'theme': theme,
                'customApiKeyResponses': {'approved': ['local-test-key']},
                'projects': {
                    str(work): {
                        'hasTrustDialogAccepted': True,
                        'hasCompletedProjectOnboarding': True,
                    }
                },
            }
        )
    )
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(root),
        "TMPDIR": str(root),
        "XDG_RUNTIME_DIR": str(runtime),
        "CLAUDE_CONFIG_DIR": str(config),
        "CLAUDE_CODE_PLUGIN_DIRS": str(plugin),
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
        "CLAUDE_CODE_DISABLE_OFFICIAL_MARKETPLACE_AUTOINSTALL": "1",
        "ANTHROPIC_API_KEY": "local-test-key",
        "ANTHROPIC_BASE_URL": url,
        "TERM": "xterm-256color",
        "COLORTERM": "truecolor",
        "DISABLE_AUTOUPDATER": "1",
    }
    master, slave = pty.openpty()
    fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 65, 132, 0, 0))
    p = subprocess.Popen(  # noqa: S603 - Explicit fixture executable and local mock.
        [binary, '--model', 'claude-sonnet-4-6', '--tools', ''],
        env=env,
        stdin=slave,
        stdout=slave,
        stderr=slave,
        cwd=work,
        start_new_session=True,
    )
    os.close(slave)
    output = bytearray()
    try:
        end = time.monotonic() + 30
        while time.monotonic() < end and p.poll() is None:
            if select.select([master], [], [], 0.1)[0]:
                try:
                    output.extend(os.read(master, 65536))
                except OSError:
                    break
                if b'ENDPROBE' in output:
                    break
    finally:
        os.close(master)
        if p.poll() is None:
            os.killpg(p.pid, signal.SIGTERM)
            try:
                p.wait(timeout=3)
            except subprocess.TimeoutExpired:
                os.killpg(p.pid, signal.SIGKILL)
                p.wait()
    assert b"BEGINPROBE" in output and b"ENDPROBE" in output, bytes(output[-2500:])
    return bytes(output).split(b"BEGINPROBE", 1)[1].split(b"ENDPROBE", 1)[0]


@pytest.mark.parametrize(
    "theme", ["dark", "light", "light-daltonized", "light-ansi", "dark-ansi"]
)
def test_terminal_colours(
    tmp_path: Path, recording_server: tuple[str, list[dict[str, object]]], theme: str
) -> None:
    stock = os.getenv("CCPATCH_STOCK_CLAUDE")
    patched = os.getenv("CCPATCH_PALETTE_CLAUDE")
    if not stock or not patched:
        pytest.skip("set CCPATCH_STOCK_CLAUDE and CCPATCH_PALETTE_CLAUDE")
    url, _ = recording_server
    before = _capture(Path(stock).resolve(), tmp_path / "stock", theme, url)
    after = _capture(Path(patched).resolve(), tmp_path / "patched", theme, url)
    assert b"// context" in before and b"plain" in before
    if theme != "dark":
        assert after == before
        return

    for token, scope in {
        b"class": "_storage",
        b"Foo": "title.class",
        b"Bar": "title.class.inherited",
        b"123": "number",
        b"// hello": "comment",
        b"show": "title.function",
        b"msg": "params",
        b"return": "keyword",
        b'"xyz"': "string",
        b"this": "variable.language",
        b"x\x1b[39m;": "property",
        b"// context": "comment",
        b"let": "_storage",
    }.items():
        r, g, b = _CATPPUCCIN_MACCHIATO[scope]
        assert f"\x1b[38;2;{r};{g};{b}m".encode() + token in after, token
    assert b"\x1b[38;2;250;70;135mreturn" in before
    assert b"\x1b[38;2;248;248;242m after =" in after
    backgrounds = rb"\x1b\[48;2;[\d;]+m"
    assert re.findall(backgrounds, before) == re.findall(backgrounds, after) != []
    # Everything following the context comment except the added keyword
    # uses the original diff overrides, default foreground and Markdown ANSI.
    assert b"\x1b[94mdef" in after
    assert (
        after.partition(b"// context")[2].replace(
            b"198;160;246mlet", b"102;217;239mlet"
        )
        == before.partition(b"// context")[2]
    )
