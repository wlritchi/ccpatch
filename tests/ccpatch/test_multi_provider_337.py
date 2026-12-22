"""Regression coverage for the multi-provider anchors changed in 2.1.337."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from ccpatch.module_runtime import source_modules
from ccpatch.patches import (
    _MULTI_PROVIDER_AGENT_MODEL,
    _MULTI_PROVIDER_CATALOG,
    _MULTI_PROVIDER_HELPER,
    MULTI_PROVIDER_SDK,
    PatchSet,
    _recognize_provider_window,
)

# Excerpts from the 2.1.337 bundle. Identifiers are as minified upstream.
_COUNT_TOKENS = (
    "async function _In(e,o,s,g){if(K())return null;if(Qur(s))return null;"
    "e=oRn(amt(e));let h=rRn(o);return tmt(e,h,async()=>{try{await r4(void 0);"
    'let y=jge(s),E=nRn(e),R=Gd(s);if(R==="bedrock")return $pe(R),IFr({model:zy(s),'
    "configuredModel:s,messages:e,tools:h,betas:y.filter((_e)=>GVn.has(_e)),"
    'containsThinking:E});let U=await _1({maxRetries:1,model:s,source:"count_tokens",'
    "toolNames:Ras(h,e),agentContext:vm(),credentials:g?.credentials}),"
    "z=y.filter((_e)=>GVn.has(_e));$pe(R);let Z={model:zy(s),...zxt({messages:"
    'e.length>0?e:[{role:"user",content:"foo"}],tools:h}),...Nyt(z),'
    "...E&&{thinking:rmt(s)}},te=await iRn(Z,(_e,le)=>U.beta.messages.countTokens(Z,"
    '{signal:_e,timeout:Math.min(U.timeout,le)}));if(typeof te.input_tokens!=="number")'
    "return null;return te.input_tokens}catch(y){if(t(`countTokens API call failed: "
    '${y instanceof Error?y.message:String(y)}`,{level:"error"}),Dri(y),cs()&&'
    "y instanceof Rt&&y.status===501)return MFr(e,o,g?.credentials).catch((E)=>"
    '(t(`gateway sample count failed: ${String(E)}`,{level:"error"}),null));'
    "return null}})}"
)
_MAX_OUTPUT = (
    "function kv(e){let o,s,g=!1,h=yt(e),y=Tg(e,h),E=pu(h)?.max_output_tokens;"
    "if(y!==void 0)s=y,o=Math.min(E?.default??y,y);else if(E)o=E.default,s=E.upper;"
    'else if(h==="claude-3-opus"||h==="claude-3-haiku")o=4096,s=4096;'
    'else if(h==="claude-3-sonnet")o=8192,s=8192;else o=rxi,s=oxi,g=!0;'
    "let R=hu(e,h)??vv(e,h);if(R!==null)o=Math.min(R,s),g=!1;let I=gv(e);"
    "if(I?.max_tokens&&I.max_tokens>=4096)s=I.max_tokens,o=Math.min(g?oxi:o,s),g=!1;"
    "let D=yZ()?void 0:$bt().get(Do(e));if(D!==void 0)s=Math.min(s,D),o=Math.min(o,s);"
    "return{default:o,upperLimit:s,isAssumed:g}}"
)
_CONTEXT_WINDOW = (
    "function VU(e,o,s){let g=Ev();if(g!==void 0)return g;if(vws(e,o,s)){"
    "let E=lr(yt(Kt(e)));return Math.max(yv(e,s),E?.maximum_window??E?.window??0,_f)}"
    "let h=f7d(e,s);if(h!==null)return h;let y=yv(e,s);"
    "return NKn(e,s)===null?Math.min(y,yf(e)):y}"
)
_RESUME = (
    "function X(e){for(let m=e.length-1;m>=0;m--){let u=e[m];"
    'let c=typeof u.inPlaceOfModel==="string"?u.inPlaceOfModel:typeof '
    'u.requestedModel==="string"&&e0(u.requestedModel)&&uzn(u.requestedModel,'
    "u.message.model)?u.requestedModel:u.message.model,S=cX(c),h=yt(c),"
    "P=o.has(h)||S!==void 0&&Yhn(S)||vL(h)||Do(c)===d,y=MVr(e)?.modelId,"
    "f=P||y===void 0?c:Do(y),b=cX(f),T=P||y!==void 0&&!(b!==void 0&&yur(b)),"
    '_=eu(),A=typeof _==="string"?Kt(_):_;if($3(A)&&Le(A,yt(f)))'
    'return{kind:"mode_dependent_setting"};let E=!T?"unknown_family":'
    '!U3(f)&&!cr(f)?"not_allowed":cB(f)?"retired":void 0;'
    'if(E)return{kind:"declined",model:f,reason:E};return{kind:"ok",model:f}}'
    'return{kind:"none"}}'
)
_PICKER = (
    "function Xn(e,n){let i=qn(e,n),o=i??sn(e),s=new Map,d=i!==null&&Rvo(),"
    "l=r.ANTHROPIC_CUSTOM_MODEL_OPTION,u=l?o.findIndex((_)=>_.value===l):-1,"
    "w=u!==-1&&d&&o[u]?.disabled===!0&&!Cs();if(l&&(u===-1||w))o.push({value:l});"
    "return o}"
)
_TOOL_SCHEMAS = (
    "async function*WUi(e,o,s,g,le){let Bo=le.mint,Yo=Bo??le.model,"
    "Vo=Bo===void 0?1:2;let Ya=[...g],Pu=await Promise.all(Ya.map((no)=>{"
    "let Mr=Eu(no);return u3(no,{getToolPermissionContext:le.getToolPermissionContext,"
    "tools:g,agents:le.agents,allowedAgentTypes:le.allowedAgentTypes,"
    "primitiveToolGrant:le.primitiveToolGrant,modelFacts:Vo,deferLoading:Mr,"
    "isToolSearchExcepted:!1})}));yield[Ya,g,Pu]}"
)
_STREAMING = (
    "let Fg=(sg)=>gjo(qp,rE,()=>Py.beta.messages.create(rE,{signal:sg,"
    "...PT!==void 0&&{path:PT},...qp===void 0?Object.keys(Xk).length>0&&"
    '{headers:Xk}:{body:qp,headers:{...Xk,"content-type":"application/json"}}})'
    ".withResponse());"
)
_NONSTREAMING = (
    "let Wt=te.beta.messages.create({...st,stream:!1},{signal:AbortSignal.any("
    "[o.signal,bt.signal]),timeout:E,...kt!==void 0&&{path:kt},"
    "...Object.keys(tt).length>0&&{headers:tt}}),rn=Wt;"
)
_SIDE_QUERY = (
    "function nd(ed,jd,un,Pt,te,Z,wi,oa,Qi,En){let Pu={signal:te,...Z!==void 0&&"
    "{timeout:Z},...wi!==null&&{maxRetries:0},...Object.keys(oa).length>0&&"
    "{headers:oa}};if(Pt)return STo(ed,jd,Pu);return Qi.open(En,ed.beta.messages"
    ".create(un?{...jd,stream:!0}:jd,Pu)).catch((ju)=>{throw ju})}"
)
_WINDOW = (
    "function Hso(e){let{contextWindow:s}=e,g=Gp();"
    "if(g&&!r.CLAUDE_CODE_DISABLE_UNKNOWN_MODEL_WINDOW_ENFORCEMENT&&TUs(e))"
    'return{window:s,configured:s,source:"unknown-model"};'
    'return{window:s,configured:s,source:"auto"}}'
    "function TUs(e){return!Qoo(e)&&!iDt(e.model)&&(e.servedWindow===void 0||"
    "e.servedWindow.believed!==e.servedWindow.declared)&&!e.recognized}"
)
# Stub that records the route and returns a client that echoes its arguments.
_ROUTE_STUB = (
    "let routed;function _ccMultiProviderRoute(c,r,o){routed=[c,r,o];"
    "return[{beta:{messages:{create:(r2,o2)=>Promise.resolve([r2,o2])}}},"
    '{...r,model:"wire"},{signal:o.signal}]}'
)


def _patch(name: str) -> PatchSet:
    patches = tuple(p for p in MULTI_PROVIDER_SDK.patches if p.name == name)
    assert len(patches) == 1
    return PatchSet("test", patches)


def _node() -> str:
    runtime = shutil.which("node") or shutil.which("bun")
    if runtime is None:
        pytest.skip("node/bun is required to evaluate patched JavaScript")
    return runtime


def _run(script: str) -> None:
    result = subprocess.run(  # noqa: S603
        [
            _node(),
            "-e",
            'const assert=require("node:assert/strict");(async()=>{'
            + script
            + "})().catch(e=>{console.error(e);process.exit(1)});",
        ],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_count_tokens_routes_the_deadline_call() -> None:
    source = _patch("route-count-tokens").apply(_COUNT_TOKENS)
    source = _patch("surface-count-tokens-provider-errors").apply(source)
    assert "async()=>{let _ccEffectiveModel=s;try{" in source
    assert (
        "_ccMultiProviderRoute(U,Z,{signal:_e,timeout:Math.min(U.timeout,le)},!0)"
        in source
    )
    _run(
        "const K=()=>false,Qur=()=>false,oRn=x=>x,amt=x=>x,rRn=x=>x,"
        "tmt=(e,h,f)=>f(),r4=async()=>{},jge=()=>[],nRn=()=>false,"
        'Gd=()=>"firstParty",$pe=()=>{},GVn=new Set,Ras=()=>[],vm=()=>({}),'
        'zy=m=>"wire:"+m,zxt=x=>x,Nyt=()=>({}),rmt=()=>({}),t=()=>{},Dri=()=>{},'
        "cs=()=>false,Rt=class{},iRn=(req,fn)=>fn(\"SIG\",7);const calls=[];"
        "const native={timeout:100,beta:{messages:{countTokens:async()=>{"
        'throw Error("native failed")}}}};'
        "const _1=async(o)=>{calls.push([\"factory\",o.model]);return native};"
        "const provider={beta:{messages:{countTokens:async(req,opts)=>{"
        'calls.push(["count",req.model,opts.signal,opts.timeout]);'
        "return{input_tokens:5}}}}};"
        'function _ccMultiProviderPreflight(m){calls.push(["preflight",m])}'
        'function _ccMultiProviderModelInfo(m){return m.startsWith("openai:")?{}:null}'
        "function _ccMultiProviderRoute(c,r,o,countOnly){assert.equal(countOnly,!0);"
        "return _ccMultiProviderModelInfo(r.model.slice(5))?"
        '[provider,{...r,model:"gpt"},o]:[c,r,o]}'
        "function _ccMultiProviderInputTokens(m,r){return r.input_tokens}"
        + source
        + 'assert.equal(await _In([],[],"openai:gpt-6"),5);'
        'assert.deepEqual(calls,[["preflight","openai:gpt-6"],'
        '["factory","openai:gpt-6"],["count","gpt","SIG",7]]);'
        'assert.equal(await _In([],[],"claude-opus-5-5"),null);'
        "provider.beta.messages.countTokens=async()=>{"
        'throw Error("provider down")};'
        'await assert.rejects(_In([],[],"openai:gpt-6"),/provider down/);'
    )


def test_max_output_uses_catalog_limit_before_learned_cap() -> None:
    source = _patch("resolve-provider-max-output").apply(_MAX_OUTPUT)
    assert (
        "s=_ccProviderModel.maxOutputTokens,o=Math.min(o,s),g=!1;let D=yZ()" in source
    )
    _run(
        "const yt=x=>x,Tg=()=>undefined,pu=()=>undefined,rxi=32000,oxi=64000,"
        "hu=()=>null,vv=()=>null,gv=()=>undefined,yZ=()=>false,learned=new Map,"
        "$bt=()=>learned,Do=x=>x;function _ccMultiProviderCatalogInfo(m){"
        'return m==="openai:gpt"?{maxOutputTokens:128000}:null}'
        + source
        + 'assert.deepEqual(kv("openai:gpt"),'
        "{default:32000,upperLimit:128000,isAssumed:false});"
        'learned.set("openai:gpt",50000);'
        'assert.deepEqual(kv("openai:gpt"),'
        "{default:32000,upperLimit:50000,isAssumed:false});"
        'assert.deepEqual(kv("claude-future"),'
        "{default:32000,upperLimit:64000,isAssumed:true});"
    )


def test_context_window_uses_catalog_after_override() -> None:
    source = _patch("resolve-provider-context-window").apply(_CONTEXT_WINDOW)
    _run(
        "let override;const Ev=()=>override,vws=()=>false,f7d=()=>null,"
        "yv=()=>200000,NKn=()=>null,yf=()=>200000;"
        "function _ccMultiProviderCatalogInfo(m){"
        'return m==="openai:gpt"?{contextWindow:400000}:null}'
        + source
        + 'assert.equal(VU("openai:gpt",void 0,[]),400000);'
        'assert.equal(VU("claude-opus-5-5",void 0,[]),200000);'
        'override=1000;assert.equal(VU("openai:gpt",void 0,[]),1000);'
    )


def test_resume_restores_provider_model_from_requested_model() -> None:
    source = _patch("restore-provider-qualified-session-model").apply(_RESUME)
    assert 'A=typeof _==="string"?Kt(_):_;if(_ccMultiProviderAnthropicAccount(c))' in (
        source
    )
    _run(
        _MULTI_PROVIDER_HELPER
        + "const o=new Set,d=void 0,e0=()=>true,uzn=()=>true,cX=()=>undefined,"
        "yt=x=>x,Yhn=()=>false,vL=()=>false,Do=x=>x,MVr=()=>undefined,"
        "yur=()=>false,eu=()=>undefined,Kt=x=>x,$3=()=>false,Le=()=>false,"
        "U3=()=>true,cr=()=>false,cB=()=>false;"
        + source
        + 'const turn=(m,r)=>[{message:{model:m},requestedModel:r}];'
        'assert.deepEqual(X(turn("gpt-6-astra")),'
        '{kind:"ok",model:"openai:gpt-6-astra"});'
        'assert.deepEqual(X(turn("wire-id","openai:gpt-6-astra")),'
        '{kind:"ok",model:"openai:gpt-6-astra"});'
        'assert.deepEqual(X(turn("claude-fable-5")),'
        '{kind:"declined",model:"claude-fable-5",reason:"unknown_family"});'
    )


def test_picker_appends_provider_rows_after_the_declarations() -> None:
    source = _patch("add-model-picker-entries").apply(_PICKER)
    assert "&&!Cs();o.push(..._ccMultiProviderPickerCatalog());if(l&&" in source
    _run(
        "let served=null;const r={ANTHROPIC_CUSTOM_MODEL_OPTION:\"custom\"},"
        "qn=()=>served,sn=()=>[{value:\"sonnet\"}],Rvo=()=>true,Cs=()=>false,"
        '_ccMultiProviderPickerCatalog=()=>[{value:"openai:gpt"}];'
        + source
        + 'const values=()=>Xn().map(row=>row.value);'
        'assert.deepEqual(values(),["sonnet","openai:gpt","custom"]);'
        'served=[{value:"claude-fable-5"}];'
        'assert.deepEqual(values(),["claude-fable-5","openai:gpt","custom"]);'
    )


def test_tool_schemas_filter_pool_with_the_request_model() -> None:
    source = _patch("allow-web-search-only-for-anthropic-models").apply(_TOOL_SCHEMAS)
    assert (
        "(g=g.filter((no)=>_ccMultiProviderToolAllowed(Yo,no)),Ya=Ya.filter(" in source
    )
    _run(
        "const Eu=()=>false,u3=async(t)=>t.name;"
        "function _ccMultiProviderToolAllowed(m,t){"
        'return t.name!=="WebSearch"||!m.startsWith("openai:")}'
        + source
        + 'const tools=()=>[{name:"WebSearch"},{name:"Bash"}];'
        'let [[kept,pool,schemas]]=await Array.fromAsync(WUi(0,0,0,tools(),'
        '{model:"openai:gpt"}));'
        'assert.deepEqual(schemas,["Bash"]);assert.equal(kept.length,1);'
        "assert.equal(pool.length,1);"
        '[[kept,pool,schemas]]=await Array.fromAsync(WUi(0,0,0,tools(),'
        '{model:"openai:gpt",mint:"claude-opus-5-5"}));'
        'assert.deepEqual(schemas,["WebSearch","Bash"]);'
    )


def test_streaming_routes_before_the_serialized_body_option() -> None:
    source = _patch("route-main-streaming").apply(_STREAMING)
    assert "_ccMultiProviderRoute(Py,rE,{signal:sg," in source
    _run(
        _ROUTE_STUB + "const gjo=(qp,rE,f)=>f(),Py=\"NATIVE\",PT=\"/thread\",Xk={a:1};"
        "let qp=void 0,rE={model:\"openai:x\"};"
        "Promise.prototype.withResponse=function(){return this};"
        + source
        + 'assert.deepEqual(await Fg("SIG"),[{model:"wire"},{signal:"SIG"}]);'
        'assert.equal(routed[0],"NATIVE");'
        'assert.deepEqual(routed[2],{signal:"SIG",path:"/thread",headers:{a:1}});'
    )


def test_nonstreaming_routes_without_await() -> None:
    source = _patch("route-nonstreaming-fallback").apply(_NONSTREAMING)
    assert (
        "let Wt=_ccClient.beta.messages.create(_ccOutbound,_ccOutboundOptions),rn=Wt;"
        in source
    )
    _run(
        _ROUTE_STUB + "const te=\"NATIVE\",st={model:\"openai:x\"},o={signal:"
        "new AbortController().signal},bt=new AbortController(),E=5,kt=void 0,"
        "tt={};"
        + source
        + 'assert.deepEqual((await rn)[0],{model:"wire",stream:false});'
        "assert.equal(routed[2].timeout,5);"
        'assert.equal("path" in routed[2],false);'
    )


def test_side_query_routes_create_but_not_safeguard_evaluation() -> None:
    source = _patch("route-side-query").apply(_SIDE_QUERY)
    assert "if(Pt)return STo(ed,jd,Pu);return Qi.open(En,(([_ccClient," in source
    _run(
        _ROUTE_STUB
        + 'const STo=(c,r)=>["safeguards",c,r.model],Qi={open:(En,p)=>p};'
        + source
        + 'const jd={model:"openai:x"};'
        'assert.deepEqual(await nd("NATIVE",jd,true,false,"SIG",void 0,null,{},Qi,"m"),'
        '[{model:"wire",stream:true},{signal:"SIG"}]);'
        'assert.deepEqual(routed[1],{model:"openai:x",stream:true});'
        'assert.deepEqual(nd("NATIVE",jd,false,true,"SIG",void 0,null,{},Qi,"m"),'
        '["safeguards","NATIVE","openai:x"]);'
    )


def test_agent_model_schema_accepts_named_alias_list() -> None:
    source = (
        "model:B(pXa).optional().describe(`Optional model override for this agent. "
        "Takes precedence`)"
    )
    assert _MULTI_PROVIDER_AGENT_MODEL.search(source) is not None


def test_unknown_window_helper_recognizes_catalog() -> None:
    source = _recognize_provider_window(_WINDOW)
    assert "function TUs(e){return _ccMultiProviderCatalogInfo(e.model)===null&&" in (
        source
    )
    _run(
        _MULTI_PROVIDER_HELPER
        + "const r={},Gp=()=>true,Qoo=()=>false,iDt=()=>false;"
        + source
        + f"for(const row of {_MULTI_PROVIDER_CATALOG}){{"
        "const info={model:row.value,contextWindow:row.contextWindow};"
        'assert.equal(Hso(info).source,"auto");}'
        'assert.equal(Hso({model:"openai:future",contextWindow:200000}).source,'
        '"unknown-model");'
    )


def test_native_multi_provider_337() -> None:
    path = os.environ.get("CCPATCH_337_SOURCE")
    if not path:
        pytest.skip("set CCPATCH_337_SOURCE to pristine 2.1.337 source")
    source = Path(path).read_text()
    assert 'VERSION:"2.1.337"' in source
    patched = MULTI_PROVIDER_SDK.apply(source)
    # Compare each route with the client, request and options at the original
    # SDK call. Matching arbitrary identifiers in the output would miss swaps.
    ((count_client, count_args),) = re.findall(
        r"=>([\w$]+)\.beta\.messages\.countTokens\("
        r"([\w$]+,\{signal:[\w$]+,timeout:Math\.min\(\1\.timeout,[\w$]+\)\})\)",
        source,
    )
    ((stream_client, stream_args),) = re.findall(
        r"=>([\w$]+)\.beta\.messages\.create\(([\w$]+,\{signal:[\w$]+,)\.\.\.",
        source,
    )
    (fallback,) = re.findall(
        r"try\{let ([\w$]+)=[\w$]+\.beta\.messages\.create\(\{\.\.\.[\w$]+,stream:!1\}",
        source,
    )
    (safeguard,) = re.findall(
        r"(if\([\w$]+\)return [\w$]+\([\w$]+,[\w$]+,[\w$]+\);return [\w$]+\.open\([\w$]+,)"
        r"[\w$]+\.beta\.messages\.create\(",
        source,
    )
    (picker_guard,) = re.findall(r"\.disabled===!0(&&![\w$]+\(\);)if\(", source)
    ((allowed, custom),) = re.findall(
        r'"unknown_family":!([\w$]+)\(f\)&&!([\w$]+)\(f\)\?"not_allowed":', source
    )
    # The Git prompt reads both a flag and the attribution. Only the latter
    # should fall back to the native getter when there is no snapshot.
    (git_flag,) = re.findall(r'let [\w$]+=await [\w$]+\(\),[\w$]+=[\w$]+\?"":', source)
    (attribution,) = re.findall(
        r'let [\w$]+=await ([\w$]+\(\)),[\w$]+=[\w$]+===null\?`- End git commit messages',
        source,
    )
    for expected in (
        "async()=>{let _ccEffectiveModel=s;try{",
        f"_ccMultiProviderRoute({count_client},{count_args},!0)",
        f"_ccMultiProviderRoute({stream_client},{stream_args}",
        f"let {fallback}=_ccClient.beta.messages.create(_ccOutbound,_ccOutboundOptions)",
        safeguard + "(([_ccClient,",
        "_ccMultiProviderToolAllowed(Yo,no)",
        picker_guard
        + "o.push(...globalThis.__ccpatchRuntime.sdk._ccMultiProviderPickerCatalog());",
        "s=_ccProviderModel.maxOutputTokens,o=Math.min(o,s),g=!1;let D=yZ()",
        "_ccMultiProviderAnthropicAccount(c)){let _ccRestored=c;"
        f"return {allowed}(_ccRestored)||{custom}(_ccRestored)?",
        git_flag,
        f"_ccAttributionScope.getStore().snapshot:{attribution})",
    ):
        assert expected in patched, expected
    node = shutil.which("node")
    if node is None:
        return
    before = {module.name: module.source for module in source_modules(source)}
    changed = [
        module
        for module in source_modules(patched)
        if before.get(module.name) != module.source
    ]
    assert changed
    for module in changed:
        result = subprocess.run(  # noqa: S603
            [node, "--check", "--input-type=module"],
            input=module.source,
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, module.name + result.stderr
