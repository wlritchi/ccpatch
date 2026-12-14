"""Regression coverage for the Claude Code 2.1.337 agents view handoff."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from ccpatch.agents_handoff import agents_view_handoff
from ccpatch.patches import PatchError


def _native_handoff_337() -> str:
    return (
        'function forward(ctx){return serialize({...parse(argv()).config,'
        'addDir:dirs(ctx),settingSources:sources()})}'
        'let defaults=make(session),extra=forward(context);'
        'if(flag("tengu_bg_leftarrow_inprocess",!0)){let saved=mode(),gen=epoch();'
        'clear(void 0);try{return await mount(job,load,'
        '{dispatchDefaults:defaults,dispatchExtraArgs:extra,storageV5:storage})}'
        'catch(error){if(epoch()===gen)clear(saved);log(error)}}'
        'let result=await spawn({args:["agents",...extra,...args(defaults)]});'
    )


def test_native_handoff_with_guarded_block_is_verified() -> None:
    patch = agents_view_handoff((2, 1, 337))
    source = _native_handoff_337()
    assert patch.apply(source) == source
    for changed in [
        source.replace('dispatchExtraArgs:extra', 'dispatchExtraArgs:other'),
        source.replace('...extra,', ''),
        source.replace('settingSources:sources()', 'settingSources:[]'),
        source + source,
    ]:
        with pytest.raises(PatchError):
            patch.apply(changed)


def test_native_agents_handoff_337() -> None:
    path = os.environ.get('CCPATCH_337_SOURCE')
    if not path:
        pytest.skip('set CCPATCH_337_SOURCE to pristine 2.1.337 source')
    source = Path(path).read_text()
    assert 'VERSION:"2.1.337"' in source
    assert agents_view_handoff((2, 1, 337)).apply(source) == source
