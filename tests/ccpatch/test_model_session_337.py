"""Keep /model picks session-only with the 2.1.337 picker props."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from ccpatch.patches import MODEL_SESSION_ONLY

_SOURCE = (
    "let le=(oe,ve)=>{let Fe=!gt();se(null);let it=!1;let Ue=()=>{"
    "let Ie=switchModel(k,oe,()=>r.getState(),O,Fe,\"command\",ve,h,"
    "(Le)=>{it=Le?.kind===\"failed\"});return Ie};"
    "let Jt=Fe?saveDefault(oe):void 0;return Ue()};"
    "let We={initial:\"old\",sessionModel:k,showFastModeNotice:!1},"
    "ct=e(picker,{...Re&&Le!==null?Le:We,options:J,undoesAppliedMix:!0,"
    "onSelect:(s,M)=>{if(Re)return;Ie(it?null:We),Ge(Y(s),M)},"
    "onSetDefault:(s)=>{if(Re||$o(Y(s))!==null)return;X.current=!0},"
    "onCancel:Jt,isStandaloneCommand:!0});"
)


def _node(tmp_path: Path, source: str) -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is unavailable")
    script = tmp_path / "model-session-337.mjs"
    script.write_text('import assert from "node:assert/strict";\n' + source)
    result = subprocess.run(  # noqa: S603 - Run local regression code.
        [node, str(script)], capture_output=True, text=True, timeout=30
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_model_session_only_337_inline_select_and_spread(tmp_path: Path) -> None:
    patched = MODEL_SESSION_ONLY.apply(_SOURCE)
    _node(
        tmp_path,
        'let state={mainLoopModel:"old"},props;'
        "const k={},h={},O=(v)=>{state=v},r={getState:()=>state},X={current:false};"
        "const se=()=>{},Ie=()=>{},Ge=()=>{},Y=(s)=>s,J=[],Re=false,Le=null,Jt=()=>{};"
        'const gt=()=>{throw Error("must not consult persistence flag")};'
        'const saveDefault=()=>{throw Error("session-only pick must not save")};'
        "const switchModel=(s,model,get,set,save)=>{assert.equal(save,false);"
        "set({...get(),mainLoopModel:model});return model};"
        "const $o=()=>null,picker={},e=(_,p)=>{props=p;return p};"
        + patched
        + """
assert.equal(le("openai:gpt-6.1-sol"),"openai:gpt-6.1-sol");
assert.equal(state.mainLoopModel,"openai:gpt-6.1-sol");
assert.equal(props.onSetDefault,undefined);
assert.equal(props.isStandaloneCommand,true);
assert.equal(typeof props.onSelect,"function");
assert.match(props.headerText,/this session only/);
""",
    )


def test_native_model_session_only_337() -> None:
    path = os.environ.get("CCPATCH_337_SOURCE")
    if not path:
        pytest.skip("set CCPATCH_337_SOURCE to pristine 2.1.337 source")
    source = Path(path).read_text()
    assert 'VERSION:"2.1.337"' in source
    patched = MODEL_SESSION_ONLY.apply(source)
    assert "let Fe=!1;se(null);" in patched
    assert "onSetDefault:(s)=>{if(Re||$o(Y(s))!==null)return;X.current=!0}" not in (
        patched
    )
    assert (
        'Ge(Y(s),M??W.current?.effort)},headerText:"Switch between Claude models. '
        "Your pick applies to this session only."
    ) in patched
