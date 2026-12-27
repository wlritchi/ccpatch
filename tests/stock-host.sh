#!/usr/bin/env bash
# Exercise the real workstation executables without installing either one.
set -euo pipefail
cd "$(dirname "$0")/.."
command -v tmux >/dev/null || { echo "Install tmux or run in nix develop" >&2; exit 1; }
if [[ -n ${CCPATCH_SUBSPACE_MOD:-} && ! -f $CCPATCH_SUBSPACE_MOD ]]; then
  echo "CCPATCH_SUBSPACE_MOD should name Subspace's hooks/register.ts" >&2
  exit 1
fi

stock=$(nix build --no-link --print-out-paths .#claude-code-stock)
palette=$(nix build --no-link --print-out-paths .#claude-code-catppuccin)
export CCPATCH_STOCK_CLAUDE="$stock/bin/claude"
export CCPATCH_PALETTE_CLAUDE="$palette/bin/claude"

uv run --locked pytest -q -rs \
  tests/ccpatch/test_{aot_low_memory,aot_model,aot_palette_host,auto_mode_host}.py \
  tests/ccpatch/test_{compact_session,completed_thinking,mods_plugin}.py \
  tests/ccpatch/test_stock_{background,live_thinking,retractions}.py \
  tests/ccpatch/test_{thinking_display,worktree_nested_git_text_aot}.py
