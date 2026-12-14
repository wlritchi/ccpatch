# Frozen flag cache for Claude Code. The `claude` wrapper sources this file.
#
# With DISABLE_TELEMETRY and CLAUDE_CODE_GB_DISK_CACHE_WHEN_TELEMETRY_OFF in its
# process environment, Claude Code does not fetch remote feature flags. It reads
# them from cachedGrowthBookFeatures in .claude.json. These functions merge the
# user's overrides into that cache and set the two variables. The behaviour is
# opt-in: it applies only when CCPATCH_FROZEN_FLAGS_FILE names a JSON object.
#
# Nix replaces each tool placeholder with a store path.

ccpatch_frozen_flags_marker=CLAUDE_CODE_GB_DISK_CACHE_WHEN_TELEMETRY_OFF
# The probe flag gates the PushNotification tool. Its compiled default is false.
ccpatch_frozen_flags_probe_flag=tengu_kairos_push_notifications
ccpatch_frozen_flags_probe_tool=PushNotification

ccpatch_frozen_flags_note() {
  printf '%s\n' "claude: frozen flags: $1" >&2
}

ccpatch_frozen_flags_config_file() {
  printf '%s\n' "${CLAUDE_CONFIG_DIR:-$HOME}/.claude.json"
}

ccpatch_frozen_flags_state_dir() {
  printf '%s\n' "${XDG_STATE_HOME:-$HOME/.local/state}/ccpatch/frozen-flags"
}

# The marker file shows that a start merged the overrides into this config
# file. If a later start must merge them again, a process overwrote them.
ccpatch_frozen_flags_merged_file() {
  ccpatch_frozen_flags_hash=$(printf '%s' "$1" | @sha256sum@ | @cut@ -c1-16)
  printf '%s\n' "$(ccpatch_frozen_flags_state_dir)/merged-$ccpatch_frozen_flags_hash"
}

ccpatch_frozen_flags_snapshot_at() {
  @jq@ -r '.cachedGrowthBookFeaturesAt // empty' "$1" 2>/dev/null || true
}

ccpatch_frozen_flags_snapshot_size() {
  @jq@ -r '(.cachedGrowthBookFeatures // {}) | length' "$1" 2>/dev/null || printf '0\n'
}

# Usage: ccpatch_frozen_flags_probe_run BINARY true|false
# Run the binary in frozen mode in a throwaway config dir whose cache sets the
# probe flag. Print "present" or "absent" for the probe tool, or nothing.
ccpatch_frozen_flags_probe_run() {
  ccpatch_frozen_flags_probe_dir=$(@mktemp@ -d "$(ccpatch_frozen_flags_state_dir)/probe.XXXXXX")
  printf '{"hasCompletedOnboarding":true,"cachedGrowthBookFeatures":{"%s":%s},"cachedFeatureFlags":{"%s":%s},"cachedGrowthBookFeaturesAt":1}\n' \
    "$ccpatch_frozen_flags_probe_flag" "$2" "$ccpatch_frozen_flags_probe_flag" "$2" \
    >"$ccpatch_frozen_flags_probe_dir/.claude.json"
  # The model endpoint is a closed port, so the run stops after the init
  # message and sends nothing.
  (
    cd "$ccpatch_frozen_flags_probe_dir" &&
      @env@ -u ANTHROPIC_AUTH_TOKEN -u CLAUDE_CODE_OAUTH_TOKEN -u CLAUDE_CODE_USE_BEDROCK \
        -u CLAUDE_CODE_USE_VERTEX -u CLAUDE_CODE_USE_FOUNDRY -u DISABLE_GROWTHBOOK \
        -u CLAUDE_CODE_DISABLE_FEATURE_FLAGS \
        CLAUDE_CONFIG_DIR="$ccpatch_frozen_flags_probe_dir" \
        ANTHROPIC_BASE_URL=http://127.0.0.1:9 ANTHROPIC_API_KEY=sk-ant-ccpatch-probe \
        CLAUDE_CODE_MAX_RETRIES=0 DISABLE_AUTOUPDATER=1 \
        DISABLE_TELEMETRY=1 "$ccpatch_frozen_flags_marker=1" \
        @timeout@ 60 "$1" -p --output-format stream-json --verbose --strict-mcp-config probe \
        </dev/null 2>/dev/null
  ) | @jq@ -rn --arg tool "$ccpatch_frozen_flags_probe_tool" '
    first(inputs | select(.type? == "system" and .subtype? == "init")
      | if (.tools | index($tool)) then "present" else "absent" end)
  ' 2>/dev/null
  @rm@ -rf "$ccpatch_frozen_flags_probe_dir"
}

# Usage: ccpatch_frozen_flags_probe BINARY
# Print "ok", "broken" or "unknown". The probe runs twice, with the probe flag
# true and false in the cache. Only a client that reads the cache follows both
# values; a client that fetches flags, or that ignores the cache, shows the
# same tools both times.
ccpatch_frozen_flags_probe() {
  ccpatch_frozen_flags_on=$(ccpatch_frozen_flags_probe_run "$1" true)
  ccpatch_frozen_flags_off=$(ccpatch_frozen_flags_probe_run "$1" false)
  if [ "$ccpatch_frozen_flags_on" = present ] && [ "$ccpatch_frozen_flags_off" = absent ]; then
    printf 'ok\n'
  elif [ "$ccpatch_frozen_flags_on" = absent ] && [ "$ccpatch_frozen_flags_off" = absent ]; then
    # A client that ignores the cache shows the compiled default. A release
    # without the probe flag or the tool gives the same result.
    printf 'unknown\n'
  else
    printf 'broken\n'
  fi
}

# Usage: ccpatch_frozen_flags_binary_status BINARY
# Probe each release once, and keep the result for each binary path.
ccpatch_frozen_flags_binary_status() {
  ccpatch_frozen_flags_state=$(ccpatch_frozen_flags_state_dir)
  ccpatch_frozen_flags_binary=$(@realpath@ "$1")
  ccpatch_frozen_flags_results="$ccpatch_frozen_flags_state/probes"
  if [ -f "$ccpatch_frozen_flags_results" ]; then
    ccpatch_frozen_flags_known=$(@awk@ -v b="$ccpatch_frozen_flags_binary" \
      '{ s = $1; $1 = ""; sub(/^ /, ""); if ($0 == b) r = s } END { print r }' \
      "$ccpatch_frozen_flags_results")
    if [ -n "$ccpatch_frozen_flags_known" ]; then
      printf '%s\n' "$ccpatch_frozen_flags_known"
      return 0
    fi
  fi
  @mkdir@ -p "$ccpatch_frozen_flags_state"
  ccpatch_frozen_flags_note "checking that this Claude Code release reads the flag cache (once per release)"
  ccpatch_frozen_flags_result=$(ccpatch_frozen_flags_probe "$ccpatch_frozen_flags_binary")
  printf '%s %s\n' "$ccpatch_frozen_flags_result" "$ccpatch_frozen_flags_binary" >>"$ccpatch_frozen_flags_results"
  printf '%s\n' "$ccpatch_frozen_flags_result"
}

# Print the first variable of the caller's environment that stops the flag
# fetch. A start does not remove the user's own opt-out to fetch a snapshot;
# only the explicit 'ccpatch-flags refresh' does.
ccpatch_frozen_flags_opted_out() {
  for ccpatch_frozen_flags_name in DISABLE_TELEMETRY DO_NOT_TRACK \
    CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC DISABLE_GROWTHBOOK CLAUDE_CODE_DISABLE_FEATURE_FLAGS; do
    if [ -n "${!ccpatch_frozen_flags_name:-}" ]; then
      printf '%s\n' "$ccpatch_frozen_flags_name"
      return 0
    fi
  done
}

# Fetch a new snapshot: run the binary without the variables that stop the
# fetch. `-p ""` exits before it sends a model request.
ccpatch_frozen_flags_fetch() {
  ccpatch_frozen_flags_state=$(ccpatch_frozen_flags_state_dir)
  @mkdir@ -p "$ccpatch_frozen_flags_state"
  # The run exits 1 because the prompt is empty.
  (
    cd "$ccpatch_frozen_flags_state" &&
      @env@ -u DISABLE_TELEMETRY -u DO_NOT_TRACK -u CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC \
        -u "$ccpatch_frozen_flags_marker" -u DISABLE_GROWTHBOOK -u CLAUDE_CODE_DISABLE_FEATURE_FLAGS \
        @timeout@ 120 "$1" -p "" </dev/null >/dev/null 2>&1
  ) || true
}

# Succeed if the cache holds every override in both keys.
ccpatch_frozen_flags_merged() {
  @jq@ -e --slurpfile o "$1" '
    . as $c | $o[0] | to_entries
    | all(.key as $k | .value as $v
      | ($c.cachedGrowthBookFeatures // {})[$k] == $v
        and ($c.cachedFeatureFlags // {})[$k] == $v)
  ' "$2" >/dev/null 2>&1
}

# Merge the overrides into both cache keys. Replace the file in one rename, so
# that a concurrent reader sees one version or the other.
ccpatch_frozen_flags_merge() {
  # mktemp creates the file with mode 0600; the file can hold account data.
  ccpatch_frozen_flags_tmp=$(@mktemp@ "$2.ccpatch.XXXXXX") || return 1
  if ! @jq@ --slurpfile o "$1" '
    .cachedGrowthBookFeatures = ((.cachedGrowthBookFeatures // {}) + $o[0])
    | .cachedFeatureFlags = ((.cachedFeatureFlags // {}) + $o[0])
  ' "$2" >"$ccpatch_frozen_flags_tmp"; then
    @rm@ -f "$ccpatch_frozen_flags_tmp"
    return 1
  fi
  @chmod@ --reference="$2" "$ccpatch_frozen_flags_tmp" 2>/dev/null || true
  @mv@ -f "$ccpatch_frozen_flags_tmp" "$2"
}

ccpatch_frozen_flags_overrides_valid() {
  @jq@ -e 'type == "object"' "$1" >/dev/null 2>&1
}

# Usage: ccpatch_frozen_flags_configure BINARY || true
# On a problem it prints a warning, and the client fetches flags as usual.
# The caller ignores the status, so that an error here does not stop the start.
ccpatch_frozen_flags_configure() {
  ccpatch_frozen_flags_file="${CCPATCH_FROZEN_FLAGS_FILE:-}"
  if [ -z "$ccpatch_frozen_flags_file" ]; then
    return 0
  fi
  if ! ccpatch_frozen_flags_overrides_valid "$ccpatch_frozen_flags_file"; then
    ccpatch_frozen_flags_note "$ccpatch_frozen_flags_file is not a JSON object; flags are fetched as usual"
    return 0
  fi
  case "$(ccpatch_frozen_flags_binary_status "$1")" in
  ok) ;;
  unknown)
    ccpatch_frozen_flags_note "the check failed for this Claude Code release: $ccpatch_frozen_flags_probe_tool did not follow $ccpatch_frozen_flags_probe_flag in the cache. The release ignores $ccpatch_frozen_flags_marker, or it changed the probe flag (then update nix/frozen-flags.sh). Overrides are not applied and flags are fetched as usual. 'ccpatch-flags check' runs the check again."
    return 0
    ;;
  *)
    ccpatch_frozen_flags_note "this Claude Code release does not read the flag cache with $ccpatch_frozen_flags_marker, or the check did not run. Overrides are not applied and flags are fetched as usual. 'ccpatch-flags check' runs the check again."
    return 0
    ;;
  esac

  ccpatch_frozen_flags_config=$(ccpatch_frozen_flags_config_file)
  ccpatch_frozen_flags_marker_file=$(ccpatch_frozen_flags_merged_file "$ccpatch_frozen_flags_config")
  # Only a fetch sets the snapshot time; the merge does not.
  if [ ! -f "$ccpatch_frozen_flags_config" ] ||
    [ -z "$(ccpatch_frozen_flags_snapshot_at "$ccpatch_frozen_flags_config")" ]; then
    ccpatch_frozen_flags_opt_out=$(ccpatch_frozen_flags_opted_out)
    if [ -n "$ccpatch_frozen_flags_opt_out" ]; then
      ccpatch_frozen_flags_note "no flag snapshot in $ccpatch_frozen_flags_config. $ccpatch_frozen_flags_opt_out is set, so the wrapper does not fetch one; run 'ccpatch-flags refresh' to fetch one"
      return 0
    fi
    ccpatch_frozen_flags_note "no flag snapshot in $ccpatch_frozen_flags_config; fetching one"
    ccpatch_frozen_flags_fetch "$1"
    @rm@ -f "$ccpatch_frozen_flags_marker_file"
    if [ ! -f "$ccpatch_frozen_flags_config" ]; then
      ccpatch_frozen_flags_note "the fetch did not create $ccpatch_frozen_flags_config; flags are fetched as usual"
      return 0
    fi
  fi

  if ! ccpatch_frozen_flags_merged "$ccpatch_frozen_flags_file" "$ccpatch_frozen_flags_config"; then
    if [ -f "$ccpatch_frozen_flags_marker_file" ]; then
      ccpatch_frozen_flags_note "a Claude process fetched flags and overwrote the overrides since the last start. It ran without DISABLE_TELEMETRY and $ccpatch_frozen_flags_marker; for example a background daemon that started without them (stop it with 'claude daemon stop --any'). The overrides are applied again."
    fi
    if ! ccpatch_frozen_flags_merge "$ccpatch_frozen_flags_file" "$ccpatch_frozen_flags_config"; then
      ccpatch_frozen_flags_note "cannot write $ccpatch_frozen_flags_config; flags are fetched as usual"
      return 0
    fi
  fi
  @mkdir@ -p "$(ccpatch_frozen_flags_state_dir)"
  : >"$ccpatch_frozen_flags_marker_file"

  ccpatch_frozen_flags_at=$(ccpatch_frozen_flags_snapshot_at "$ccpatch_frozen_flags_config")
  ccpatch_frozen_flags_max_age="${CCPATCH_FROZEN_FLAGS_MAX_AGE_DAYS:-14}"
  if [ -n "$ccpatch_frozen_flags_at" ] && [ "$ccpatch_frozen_flags_max_age" -gt 0 ] 2>/dev/null; then
    ccpatch_frozen_flags_age=$((($(@date@ +%s) - ccpatch_frozen_flags_at / 1000) / 86400))
    if [ "$ccpatch_frozen_flags_age" -ge "$ccpatch_frozen_flags_max_age" ]; then
      ccpatch_frozen_flags_note "the flag snapshot is $ccpatch_frozen_flags_age days old; run 'ccpatch-flags refresh'"
    fi
  fi

  export DISABLE_TELEMETRY=1
  export "$ccpatch_frozen_flags_marker=1"
}
