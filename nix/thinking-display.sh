# Sourced by the stock `claude` wrapper and by the tests.
#
# Stock Claude Code requests `display: "omitted"` thinking in `-p` text and
# json runs, and ignores `showThinkingSummaries` there. The hidden
# `--thinking-display` flag sets the display in every mode.

# Set `ccpatch_thinking_args` to the arguments to put before "$@".
ccpatch_thinking_display_args() {
  ccpatch_thinking_args=()
  if [ "${CCPATCH_THINKING_SUMMARIES:-1}" = 0 ]; then
    return 0
  fi
  local arg print=0
  for arg in "$@"; do
    case "$arg" in
      --) break ;;
      --thinking-display | --thinking-display=*) return 0 ;;
      -p | --print) print=1 ;;
      --*) ;;
      # A cluster of short options, for example `-cp`.
      -*[!a-zA-Z]*) ;;
      -*p*) print=1 ;;
    esac
  done
  if [ "$print" = 1 ]; then
    ccpatch_thinking_args=(--thinking-display summarized)
  fi
}
