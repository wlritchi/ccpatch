"""Regression coverage for the 2.1.337 compact_session and syntax theme anchors."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from ccpatch.patches import (
    _CATPPUCCIN_MACCHIATO,
    _SYNTAX_DARK_MAP,
    CATPPUCCIN_SYNTAX,
    COMPACT_SESSION,
    PatchSet,
)


def _node(tmp_path: Path, source: str) -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is unavailable")
    script = tmp_path / "upstream-337.mjs"
    script.write_text('import assert from "node:assert/strict";\n' + source)
    result = subprocess.run(  # noqa: S603 - Run local regression code.
        [node, str(script)], capture_output=True, text=True, timeout=30
    )
    assert result.returncode == 0, result.stdout + result.stderr


def _dark_map_337() -> str:
    # 2.1.337 uses one constant for the scopes that share the foreground color.
    shared = {"variable", "variable.language", "property", "punctuation", "subst"}
    entries = ",".join(
        f'["{scope}",_]' if scope in shared else f'["{scope}",u({r},{g},{b})]'
        for scope, r, g, b in _SYNTAX_DARK_MAP
    )
    return f"new Map([{entries}])"


def test_syntax_map_with_shared_constants(tmp_path: Path) -> None:
    source = (
        "const u=(r,g,b)=>[r,g,b];var _=u(248,248,242),q="
        + _dark_map_337()
        + ',Re=new Map([...q,["keyword","ansi218"]]);'
    )
    patched = CATPPUCCIN_SYNTAX.apply(source)
    expected = {scope: list(rgb) for scope, rgb in _CATPPUCCIN_MACCHIATO.items()}
    _node(
        tmp_path,
        patched
        + f"""
assert.deepEqual(Object.fromEntries(q),{expected!r});
assert.equal(Re.get("keyword"),"ansi218");
assert.deepEqual(Re.get("string"),q.get("string"));
""",
    )


def test_compact_tool_with_registry_id(tmp_path: Path) -> None:
    define, register = COMPACT_SESSION.patches[:2]
    patch_set = PatchSet("compact-337", (define, register))
    source = (
        "const build=(e)=>({...e,built:!0}),u=(o)=>o,f=(g)=>g,von=()=>({describe:()=>0}),"
        "hook={};const load=()=>null,repl=()=>null;"
        "let seen;const register=(a,b)=>{seen=[a,b]};"
        'var ua=f(()=>u({oldTodos:von().describe("The todo list before the update"),'
        'newTodos:von().describe("The todo list after the update")})),'
        'Pr=build({registryToolId:"138b38a9",name:"TodoWrite",'
        "create(e){return{async call(){return{data:{}}}}}});"
        "function JT(){hook.loadWriters=load,hook.load=repl;let e=load(),o=repl();"
        "return[Pr,...e?[e]:[],...o?[o]:[]]}"
        "function all(){return[...JT(),Pr]}register(JT,all);"
    )
    patched = patch_set.apply(source)
    _node(
        tmp_path,
        patched
        + """
const names=JT().map((t)=>t.name);
assert.deepEqual(names,["compact_session","TodoWrite"]);
assert.deepEqual(all().map((t)=>t.name),["compact_session","TodoWrite","TodoWrite"]);
assert.equal(Pr.name,"TodoWrite");
const tool=globalThis.__ccCompactTool;
assert.equal(tool.built,true);
assert.equal(await tool.prompt(),await tool.description());
const result=await tool.create().call({},{});
assert.match(result.data.message,/Compaction scheduled/);
assert.equal(globalThis.__ccPendingCompact,true);
""",
    )


def test_native_compact_and_syntax_337() -> None:
    path = os.environ.get("CCPATCH_337_SOURCE")
    if not path:
        pytest.skip("set CCPATCH_337_SOURCE to pristine 2.1.337 source")
    source = Path(path).read_text()
    assert 'VERSION:"2.1.337"' in source
    patched = COMPACT_SESSION.apply(CATPPUCCIN_SYNTAX.apply(source))
    # Follow the native bindings through the edits, including the collector
    # spread by the all-tools list. The minifier renames them across builds.
    ((rgb, ansi_map),) = re.findall(
        r'\["regexp",([\w$]+)\(230,219,116\)\],\["subst",[\w$]+\]'
        r'(\]\),[\w$]+=new Map\(\[\.\.\.[\w$]+,)',
        source,
    )
    assert f'["subst",{rgb}(202,211,245)]{ansi_map}' in patched
    ((todo, builder),) = re.findall(
        r'The todo list after the update"\)\}\)\),([\w$]+)=([\w$]+)\(\{registryToolId:',
        source,
    )
    assert (
        f'{todo}=globalThis.__ccCompactTool={builder}({{name:"compact_session"'
        in patched
    )

    ((prefix, collector, tools),) = re.findall(
        r"(function ([\w$]+)\(\)\{[\w$]+\.loadWriters=[^;]+;let [^;]+;return\[)"
        r"([\w$]+,.{1,3000}?\]\}function [\w$]+\(\)\{return\[\.\.\.\2\(\),)",
        source,
    )
    assert (
        prefix
        + "...(globalThis.__ccCompactTool?[globalThis.__ccCompactTool]:[]),"
        + tools
        in patched
    ), collector
    ((safety, threshold),) = re.findall(
        r"(if\(![\w$]+\(\)\)return!1;)"
        r"(if\([\w$]+\(\)&&![\w$]+\([\w$]+,[\w$]+\)&&![\w$]+\)return!1)",
        source,
    )
    assert (
        safety + "if(globalThis.__ccPendingCompact)return "
        "globalThis.__ccPendingCompact=!1,!0;" + threshold in patched
    )
