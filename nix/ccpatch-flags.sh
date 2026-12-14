#!@bash@
# ccpatch-flags: refresh or show the frozen flag snapshot of Claude Code.
set -euo pipefail
# shellcheck source=frozen-flags.sh
source @launcher@
# The package installs the real binary next to this script.
claude_binary="${CCPATCH_FLAGS_CLAUDE:-$(@dirname@ "$(@realpath@ "$0")")/../libexec/claude-code/claude}"

usage() {
  cat <<'EOF'
Usage: ccpatch-flags <command>

Commands:
  refresh  Fetch the current remote flags, then merge CCPATCH_FROZEN_FLAGS_FILE.
           The fetch runs without DISABLE_TELEMETRY, DO_NOT_TRACK,
           CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC and the flag kill switches.
  status   Show the snapshot age and each override with its cached value.
  check    Check again that this Claude Code release reads the flag cache.

The config file is $CLAUDE_CONFIG_DIR/.claude.json, or ~/.claude.json.
EOF
}

refresh() {
  config=$(ccpatch_frozen_flags_config_file)
  backup=""
  if [ -f "$config" ]; then
    # The client does not save a fetch that equals the cache. Remove the
    # cache, so that the fetch is saved with a new time.
    backup=$(@mktemp@ "$config.ccpatch-backup.XXXXXX")
    @cp@ -p "$config" "$backup"
    tmp=$(@mktemp@ "$config.ccpatch.XXXXXX")
    @jq@ 'del(.cachedGrowthBookFeatures, .cachedGrowthBookFeaturesAt, .cachedFeatureFlags,
      .cachedFeatureFlagsAt, .cachedFeatureFlagsWithoutPlanAt)' \
      "$backup" >"$tmp"
    @chmod@ --reference="$backup" "$tmp"
    @mv@ -f "$tmp" "$config"
  fi
  ccpatch_frozen_flags_fetch "$claude_binary"
  if [ ! -f "$config" ] || [ -z "$(ccpatch_frozen_flags_snapshot_at "$config")" ]; then
    printf '%s\n' "ccpatch-flags: the fetch did not write a snapshot to $config" >&2
    if [ -n "$backup" ]; then
      @mv@ -f "$backup" "$config"
      printf '%s\n' "ccpatch-flags: restored the previous file" >&2
    fi
    exit 1
  fi
  if [ -n "$backup" ]; then
    @rm@ -f "$backup"
  fi
  printf '%s\n' "Snapshot: $(ccpatch_frozen_flags_snapshot_size "$config") flags in $config."
  file="${CCPATCH_FROZEN_FLAGS_FILE:-}"
  if [ -n "$file" ]; then
    if ! ccpatch_frozen_flags_overrides_valid "$file"; then
      printf '%s\n' "ccpatch-flags: $file is not a JSON object" >&2
      exit 1
    fi
    ccpatch_frozen_flags_merge "$file" "$config"
    @mkdir@ -p "$(ccpatch_frozen_flags_state_dir)"
    : >"$(ccpatch_frozen_flags_merged_file "$config")"
    printf '%s\n' "Merged the overrides from $file."
  fi
}

check() {
  results="$(ccpatch_frozen_flags_state_dir)/probes"
  binary=$(@realpath@ "$claude_binary")
  if [ -f "$results" ]; then
    @awk@ -v b="$binary" '{ l = $0; $1 = ""; sub(/^ /, ""); if ($0 != b) print l }' \
      "$results" >"$results.new"
    @mv@ -f "$results.new" "$results"
  fi
  result=$(ccpatch_frozen_flags_binary_status "$claude_binary")
  printf '%s\n' "Check: $result ($binary)"
  [ "$result" = ok ]
}

status() {
  config=$(ccpatch_frozen_flags_config_file)
  file="${CCPATCH_FROZEN_FLAGS_FILE:-}"
  printf 'Config file: %s\n' "$config"
  if [ -z "$file" ]; then
    printf 'Overrides:   off (CCPATCH_FROZEN_FLAGS_FILE is not set)\n'
  else
    printf 'Overrides:   %s\n' "$file"
  fi
  printf 'Release:     %s\n' "$(ccpatch_frozen_flags_binary_status "$claude_binary")"
  if [ ! -f "$config" ]; then
    printf 'Snapshot:    none\n'
    return 0
  fi
  at=$(ccpatch_frozen_flags_snapshot_at "$config")
  if [ -n "$at" ]; then
    printf 'Snapshot:    %s flags, fetched %s\n' \
      "$(ccpatch_frozen_flags_snapshot_size "$config")" \
      "$(@date@ -d "@$((at / 1000))" '+%F %T')"
  else
    printf 'Snapshot:    %s flags, no fetch time\n' "$(ccpatch_frozen_flags_snapshot_size "$config")"
  fi
  if [ -n "$file" ] && ccpatch_frozen_flags_overrides_valid "$file"; then
    @jq@ -r --slurpfile c "$config" '
      to_entries[]
      | "  \(.key): override \(.value | tojson), cached \(($c[0].cachedGrowthBookFeatures // {})[.key] | tojson)"
    ' "$file"
  fi
}

case "${1:-}" in
refresh) refresh ;;
status) status ;;
check) check ;;
-h | --help | help) usage ;;
*)
  usage >&2
  exit 2
  ;;
esac
