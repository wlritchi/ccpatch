"""Patch selection for Claude Code 2.1.337."""

from __future__ import annotations

import pytest

from ccpatch.patches import Version, default_patch_sets


def _applied(version: Version) -> set[str]:
    return {
        patch_set.name
        for patch_set in default_patch_sets(version)
        if patch_set.applies_to(version)
    }


@pytest.mark.parametrize("version", [(2, 1, 301), (2, 1, 336)])
def test_background_provider_environment_applied_before_337(
    version: Version,
) -> None:
    assert "background-provider-environment" in _applied(version)


@pytest.mark.parametrize("version", [(2, 1, 337), (2, 1, 999)])
def test_background_provider_environment_not_applied_from_337(
    version: Version,
) -> None:
    applied = _applied(version)
    assert "background-provider-environment" not in applied
    assert "multi-provider-sdk" in applied
