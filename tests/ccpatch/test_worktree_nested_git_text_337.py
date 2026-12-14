"""Carry the nested-git-text policy to the 2.1.337 worktree guard."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from test_worktree_nested_git_text import _ALLOWED, _REFUSED

from ccpatch.patches import (
    WORKTREE_NESTED_GIT_TEXT,
    WORKTREE_NESTED_GIT_TEXT_337,
    PatchError,
    default_patch_sets,
)

_UPSTREAM = r"/\bgit(?:\.exe|\.real|-[a-z][\w-]*)?(?=[\s;&|<>()]|$)/i"


def _fixture(name: str = "Se") -> str:
    """The 2.1.337 shape: the refusal uses the regex before the module defines it."""
    return (
        "var s=(d)=>d;"
        "function check(o,t){if(o.some((b)=>{return b.argv.some((A,W)=>{"
        "let I=b.argv.slice(W+1),H=I.findIndex((N)=>N===\"-c\");"
        f"return(H!==-1?I.slice(H):[]).some((N)=>{name}.test(N))"
        f"||W===0&&H===-1&&{name}.test(t)}})}}))"
        'return s("hands text naming git to a shell",`Run the plain command.`);'
        "return null}"
        f"var Ht=/git/i,{name}={_UPSTREAM};function after(){{}}"
    )


def _node(tmp_path: Path, source: str) -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is unavailable")
    script = tmp_path / "worktree-nested-git-text-337.mjs"
    script.write_text('import assert from "node:assert/strict";\n' + source)
    result = subprocess.run(  # noqa: S603 - Run local regression code.
        [node, str(script)], capture_output=True, text=True, timeout=30
    )
    assert result.returncode == 0, result.stdout + result.stderr


def _check_cases(tmp_path: Path, refuses: str) -> None:
    _node(
        tmp_path,
        f"""
const refuses={refuses};
for(const text of {json.dumps(_REFUSED)})assert.equal(refuses(text),true,text);
for(const text of {json.dumps(_ALLOWED)})assert.equal(refuses(text),false,text);
""",
    )


@pytest.mark.parametrize("name", ["Se", "$e", "Renamed$1"])
def test_policy_holds_against_337_guard(name: str, tmp_path: Path) -> None:
    patched = WORKTREE_NESTED_GIT_TEXT_337.apply(_fixture(name))
    assert _UPSTREAM not in patched
    _check_cases(
        tmp_path,
        f"(text)=>{{{patched}"
        'const r=check([{argv:["bash","-c",text]}],"bash -c ...");'
        "if(r===null)return false;"
        'assert.equal(r,"hands text naming git to a shell");return true}',
    )


def test_stock_337_guard_is_looser_than_the_policy(tmp_path: Path) -> None:
    _node(
        tmp_path,
        f"const se={_UPSTREAM};"
        'for(const text of ["git.sh status","ssh git.example.com true",'
        '"x=git.a.b; ${x%.a.b} status"])assert.equal(se.test(text),false,text);',
    )


def test_337_variant_version_and_anchor_checks() -> None:
    for version in [(2, 1, 301), (2, 1, 336)]:
        sets = default_patch_sets(version)
        assert WORKTREE_NESTED_GIT_TEXT in sets
        assert WORKTREE_NESTED_GIT_TEXT_337 not in sets
    for version in [(2, 1, 337), (2, 1, 999)]:
        sets = default_patch_sets(version)
        assert WORKTREE_NESTED_GIT_TEXT not in sets
        assert WORKTREE_NESTED_GIT_TEXT_337 in sets
    assert WORKTREE_NESTED_GIT_TEXT_337 not in default_patch_sets(None)
    for source in [
        "unknown upstream",
        # The regex is not the one the refusal uses.
        _fixture().replace(f"Ht=/git/i,Se={_UPSTREAM}", f"Se=/git/i,Ht={_UPSTREAM}"),
        # The upstream regex changed.
        _fixture().replace(r"\.real", r"\.bin"),
        # The refusal changed.
        _fixture().replace("text naming git", "text naming hg"),
        # Two guards.
        _fixture() + _fixture(),
    ]:
        with pytest.raises(PatchError):
            WORKTREE_NESTED_GIT_TEXT_337.apply(source)
    with pytest.raises(PatchError):
        WORKTREE_NESTED_GIT_TEXT_337.apply(
            WORKTREE_NESTED_GIT_TEXT_337.apply(_fixture())
        )


def test_native_nested_git_text_337(tmp_path: Path) -> None:
    path = os.environ.get("CCPATCH_337_SOURCE")
    if not path:
        pytest.skip("set CCPATCH_337_SOURCE to pristine 2.1.337 source")
    source = Path(path).read_text()
    assert 'VERSION:"2.1.337"' in source
    patched = WORKTREE_NESTED_GIT_TEXT_337.apply(source)
    (name,) = re.findall(
        r"([\w$]+)\.test\([\w$]+\)\}\)\}\)\)return [\w$]+\(\"hands text naming git",
        patched,
    )
    (regex,) = re.findall(rf"(?<![\w$]){re.escape(name)}=(/\(\?<!.+?/i)[;,]", patched)
    _check_cases(tmp_path, f"(text)=>{regex}.test(text)")
