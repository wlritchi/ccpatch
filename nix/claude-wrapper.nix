# The text of the `claude` wrapper script for the patched and the stock
# packages. `executable` can contain `placeholder "out"`.
{
  lib,
  stdenvNoCC,
  bash,
  bashInteractive,
  cc-openai-proxy-launcher,
  frozen-flags,
}:

{
  executable,
  # The patched build reads the proxy variables. The stock build does not.
  proxy ? true,
  # Add `--thinking-display summarized` to `-p` runs.
  thinkingDisplay ? false,
  # Bash lines to run before `exec`, for example to export variables.
  preExec ? "",
}:

''
  #!${bash}/bin/bash
  set -euo pipefail
''
+ lib.optionalString proxy ''
  source ${cc-openai-proxy-launcher}
  if ! cc_openai_proxy_configure optional claude && [ "''${CC_OPENAI_PROXY_URL+x}" = x ]; then
    exit 1
  fi
''
+ ''

  # Enable truecolor when the terminal supports it.
  if [ -z "''${CLAUDE_CODE_TMUX_TRUECOLOR:-}" ] && { [ "''${COLORTERM:-}" = truecolor ] || [ "''${COLORTERM:-}" = 24bit ]; }; then
    export CLAUDE_CODE_TMUX_TRUECOLOR=1
  fi
''
# Run Bash commands in a current bash, not the bash 3.2 of macOS.
+ lib.optionalString stdenvNoCC.hostPlatform.isDarwin ''
  export CLAUDE_CODE_SHELL="''${CLAUDE_CODE_SHELL:-${bashInteractive}/bin/bash}"
''
+ preExec
# Opt-in: the step does nothing unless CCPATCH_FROZEN_FLAGS_FILE is set.
+ ''
  source ${frozen-flags.launcher}
  ccpatch_frozen_flags_configure "${executable}" || true
''
+ (
  if thinkingDisplay then
    ''
      source ${./thinking-display.sh}
      ccpatch_thinking_display_args "$@"
      exec "${executable}" "''${ccpatch_thinking_args[@]}" "$@"
    ''
  else
    ''
      exec "${executable}" "$@"
    ''
)
