# ccpatch

A compatibility layer for Claude Code: a Python binary patcher, a local provider
proxy, and a coordinated launcher.

The patcher rewrites embedded JavaScript and repacks the Bun executable. The
proxy translates Anthropic Messages requests to the pi-ai OpenAI Codex provider.
The launcher checks proxy authentication before it enables OpenAI models.

## Build

```sh
nix build
./result/bin/claude --version
nix build .#ccpatch .#cc-openai-proxy
```

The default package is `claude-code-patched`. Other outputs are
`claude-code-stock`, `claude-code-catppuccin`, `ccpatch-plugin`, `ccpatch`,
`cc-openai-proxy` and `cc-openai-proxy-launcher`. The four platform sources
for each Claude version are pinned in `upstream.json`. The build dependencies
are pinned in `flake.lock`.

Linux execution currently requires an FHS host loader. The executable is not
modified with `patchelf`, which could damage the Bun container. NixOS needs a
separate loader/FHS setup. Darwin repacking remains experimental; evaluating a
Darwin derivation does not validate it on a Mac.

On Darwin, the `claude` wrapper sets `CLAUDE_CODE_SHELL` to a Nix bash, so that
Bash commands do not run in the bash 3.2 of macOS. A `CLAUDE_CODE_SHELL` that is
already set is kept.

## Stock build

The stock flavor uses Claude Code's native Anthropic support. It combines
build-time edits to the ahead-of-time (AOT) executable with a plugin.
It does not start the provider proxy. Use `CCPATCH_MODS=0` to disable the
bundled plugin. The native changes to model selection, completed thinking
and print defaults are independent of that switch.

```sh
nix build .#claude-code-stock
```

The stock pin is **2.1.358**. Use this flavor for native Anthropic access.
For the compatibility proxy, numbered accounts or the full patch suite, use
the default `claude-code-patched` (2.1.337).

To use it with Home Manager, set `programs.ccpatch.flavor = "stock"` and allow
the unfree `claude-code-stock` package. With the stock flavor, the proxy service
is off by default; set `programs.ccpatch.proxy.enable = true` to run it anyway.

### Catppuccin on AOT

`nix build .#claude-code-catppuccin -o result-palette` builds the stock pin
with all 24 Catppuccin Macchiato dark syntax scopes. Run
`result-palette/bin/claude` in a truecolor terminal. It uses the stock wrapper
and mods. The palette is part of the executable, so `CCPATCH_MODS=0` leaves it
in place. To roll back, start a fresh session with `claude-code-stock`.

For Home Manager, keep `flavor = "stock"`, set `programs.ccpatch.package` to
the flake's `claude-code-catppuccin` package and allow that package if
building with your own Nixpkgs. Remove the package override to roll back.
Darwin requires ad-hoc signing and still needs a Mac test.
See the [build checks and host tests](docs/specs/aot-catppuccin.md).

### Switching and rollback

Keep the previous generation and launcher options until you have tested a
fresh session. Let active jobs finish first. A running daemon can keep the
old executable and plugin environment across a package change. Start the
next daemon through the selected wrapper. For prompt delivery by a plugin
mod, omit its development channel argument and keep `--permission-mode auto`
if you use auto mode.

For stock 2.1.358 before the native changes, build the flake at commit
`017e5d8` with the `claude-code-stock` output.

To roll back, restore the previous Home Manager generation and launcher
options, or return `programs.ccpatch.flavor` to `"patched"`, allow
`claude-code-patched` and restore any earlier proxy settings. For a standalone
install, run `nix build .#claude-code-patched -o result-patched` and use
`result-patched/bin/claude`. Test with a fresh session. Switching executables
does not convert saved jobs or guarantee backward-compatible transcripts.

### Session-only `/model`

`/model <name>`, `/model default`, the model picker (also Alt+P), and the
Model row or `model=…` shorthand in `/config` switch only the current session.
The picker says “This session only”. Enter confirms the model and any effort
adjustment. The separate session-only shortcut disappears. To save a model
for future sessions, edit `model` in user settings. A separate `/effort`
command still has its usual persistence behaviour.

The [AOT patch](src/ccpatch/aot_model.py) selects the non-saving paths before
any default write. It leaves the settings file alone even when symlinked or
malformed. The old restore hook is gone. Loading the plugin alone on an
upstream executable no longer changes model persistence.

`CCPATCH_MODS=0` disables the plugin and leaves this native change in place.
For an upstream model picker and writes, rebuild with
`claude-code-stock.override { modelSessionOnly = false; }` and start a fresh
session. On macOS the patched binary needs an ad hoc signature and may
prompt again for system permissions.

### Mods

The stock wrapper loads the ccpatch plugin in `plugin/` (the `ccpatch-plugin`
package). Its hooks implement live thinking, compaction, retraction archiving
and nested Git checks. The wrapper adds the plugin to
`CLAUDE_CODE_PLUGIN_DIRS` and keeps the directories that are already in that
variable. Set `CCPATCH_MODS=0` to start without the mods.

The [voice call chime prototype](experiments/voice-chime/) is a separate
opt-in plugin for Linux. The stock wrapper leaves it off so an external
watcher can provide the warning without a second chime.

A background session gets the mods when the background daemon was started by
the wrapper, because the daemon keeps the environment of the session that
started it.

The patched build uses its own patch sets and does not load this plugin.
Without the Nix wrapper, build the plugin with
`nix build .#ccpatch-plugin -o result-plugin` and load it with
`claude --plugin-dir "$PWD/result-plugin"`. The [nested shell check](#nested-shell-text-in-worktree-sessions)
needs the parser path set by that build.

#### Thinking display

Completed thinking appears in full as Markdown without verbose mode.
Tool calls keep their usual grouping. For example, four reads separated
by thinking still show as one count line. Ctrl+O opens the detailed
transcript. Print mode keeps its ordinary text output.

The stock package applies `thinking-expanded` at build time. Loading the
plugin alone leaves completed blocks under upstream control. `CCPATCH_MODS=0`
disables the live preview and other mods. The native patch remains active.
To restore upstream grouping and thinking display, build
`claude-code-stock.override { completedThinking = false; }` or restore the
previous generation. Start a fresh session. On macOS, the modified
executable is signed ad hoc and macOS may ask for permissions again.

The build requires one matching summary extractor and one matching
thinking renderer. If either changes, compare the instructions against
the [2.1.337 behavior](docs/specs/aot-native-logic.md#completed-thinking)
and rerun the terminal checks before updating the matcher.

In the terminal, the active conversation's thinking streams as Markdown
just before its spinner. Scroll back to read earlier lines. Switch to an
agent to see its own stream. The detailed transcript (ctrl+o) shows committed
blocks. Return to the prompt to see the live preview again.

The preview uses only thinking text the API streams. It changes no request
or transcript and clears on completion or interruption. As in 2.1.337, it
keeps up to one million UTF-16 code units per block. Stock limits each render
tree to 100,000 characters, so blocks over 96,000 use inline **Earlier** and
**Later** buttons. Each page renders its own Markdown.

After an upstream update, check spinner placement, agent IDs, streaming
and page navigation with tmux installed. The test holds local responses
open until the expected text appears.

```sh
nix build .#claude-code-stock -o result-stock
CCPATCH_STOCK_CLAUDE="$PWD/result-stock/bin/claude" \
  uv run pytest tests/ccpatch/test_stock_live_thinking.py
```

To roll back the live display, rebuild the previous stock revision and
start a fresh session. `CCPATCH_MODS=0` disables all ccpatch mods.

#### `compact_session` tool

The main conversation can call `mcp__ccpatch__compact_session` in the
terminal, in a background worker and in print mode (`-p`). It needs no
permission rule. After the current batch of tools finishes, Claude Code
runs its own auto-compaction check before the next model request. The model
continues in the same turn with the summary and recent tool results.
The mod submits no prompt. As in the patched build, a call within 300
seconds of the first does nothing.

Subagents cannot compact the main session. An interruption cancels any
pending request. Auto-compaction must be enabled and healthy. Claude Code
can skip compaction, for example when there is no older assistant message
to summarize. A skipped request does not carry over to the next turn.

The mod temporarily sets `CLAUDE_CODE_AUTO_COMPACT_WINDOW` to the model's
context size and `CLAUDE_AUTOCOMPACT_PCT_OVERRIDE` to 0.0001 percent.
An explicit window makes the engine check the threshold even on models
that usually wait for a context error. The mod restores the previous
environment as the engine enters compaction, or at the next step or turn
end if the engine skips it. These variables are process-wide. An unrelated
child started during that brief interval can inherit them. A policy that
blocks the writes can prevent the tool from working.

The stock build checks for the batch event and both variable names. After
an update, run the [host tests](#development-and-validation) to check event
order and behavior. To roll back, restore the previous stock generation
or use the [patched build](#switching-and-rollback) and start a fresh
session and daemon.

#### Retraction archive

When Claude retries a malformed tool call it can retract the attempt, even
the last reply of a session. The stock mod keeps one private file per removed
main-conversation row beside the transcript, under
`<session id>/ccpatch-retracted/<row uuid>.json`. It leaves the transcript and
active conversation to Claude. No archive text goes into a system message,
the terminal, the log or a model request. As with a transcript, a tool with
file access or a backup can still read these files.

For local recovery, inspect a copy in a private terminal. In the archive
directory, this lists the new records in observed order without printing the
messages.

```sh
jq -s 'map(select(.type == "ccpatch-retracted")) | sort_by(.placement.index) |
  map({originalUuid, retractedAt, source, placement})' ./*.json
```

Decode `payloadJson` with `jq '.payloadJson | fromjson' FILE`. For the live
version use `jq '(.livePayloadJson // .payloadJson) | fromjson' FILE`. A record
larger than 3 MiB has a small `ccpatch-retracted-parts` manifest. Concatenate
its numbered pieces in order (`cat FILE.part????`) and pipe the result into
the same decoder. Older mod files with a `message` field stay untouched.

The mod observes appends, the live message list and the local file. At a
possible retry, it lets the writer drain for up to 375 ms before returning
from the model step. It checks for live evictions before engine notes, checks
Claude's explicit retraction UUIDs and keeps checking disk changes every two
seconds after a turn and at session end. A row waiting for its first write is
not evidence of a deletion. Compaction and rewind retire the earlier watches.
Subagent files keep their own rows.

The [archive format](#retraction-archives) also records the append door,
origin, observation time and available step usage. A `transcript` source
keeps the complete JSON record with its physical line index, plus live fields
when they differ. A `session.append` source means only the live blocks were
observable. In particular, a background worker can evict a reply before it
appears on disk. The hook API omits some native fields, including the request
ID, exact creation timestamp and parent in that case. The mod never invents
these fields. Display code in this plugin can import `snapshot(sessionId)`
from `hooks/retraction-archive.ts` for detached entries and their UUID timeline.
Resume reads these files and legacy inline records.

The mod writes only for a local transcript. It retains pending copies in
memory and retries failed saves while the session runs. A persistent error,
a crash, or a removal between observations with neither a visible transition
nor a retry marker can still lose data. The mod cannot enter the native write
queue. The files share the session directory's lifetime. Project purge removes
them. Deleting only the JSONL by hand leaves them behind. To roll back, start
a fresh process and daemon with the prior wrapper and plugin. `CCPATCH_MODS=0`
disables all bundled mods. Neither operation rewrites saved history.

Run this check on each host after a Claude update. It exercises repeated
multi-block retractions, exit during retry, print and background resume,
compaction, local project purge and disabled persistence against loopback.

```sh
nix build .#claude-code-stock -o result-stock
CCPATCH_STOCK_CLAUDE="$PWD/result-stock/bin/claude" \
  uv run pytest tests/ccpatch/test_stock_retractions.py tests/ccpatch/test_mods_plugin.py
```

### Thinking summaries in `-p` runs

For thinking-capable requests, the stock build follows patched 2.1.337.
An explicit `--thinking-display` wins. Otherwise Claude Code uses its own
merged `showThinkingSummaries` setting, including enabled user, project
and local sources, `--settings` and managed policy.

| Output                            | Unset or false | True       |
| --------------------------------- | -------------- | ---------- |
| Text (also verbose), quiet JSON   | omitted        | summarized |
| Verbose JSON, verbose stream-json | updates        | summarized |
| Interactive                       | updates        | summarized |

These are the observed request values with the default model. `updates` is
a wire value. The hidden flag accepts `summarized`, `omitted` and `highlights`.
The wrapper passes arguments through unchanged. Local synchronous subagents
keep configured summaries too. The transcript records the chosen display
and the thinking content returned by the API. Text output still prints only
the answer.

Set `CCPATCH_THINKING_SUMMARIES=0` on launch to use upstream display selection
with the same wrapper and mods. This also restores upstream's omission of
summaries for text and quiet JSON even when enabled. `CCPATCH_MODS=0` alone
does not disable the native patch. See the [replay and drift checks](docs/specs/aot-print-thinking.md)
before updating the stock pin.

## Nix integration

Consumers can pin an immutable release tag, for example
`github:wlritchi/ccpatch/v2.1.337-ccpatch.5`, once that release is published. The
lockfile records the exact commit. A release tag versions the patcher, proxy,
launcher, and upstream binary together. Never move an existing release tag;
increment the `ccpatch` revision for another release of the same Claude version.
The Python package uses the corresponding PEP 440 version `2.1.337.post5`.

Use `packages.${system}.default` directly, or use `lib.mkPackages pkgs` or
`overlays.default` to build with the consumer's package set. Consumers of the
latter interfaces must allow the unfree `claude-code-patched` package.

For Home Manager, import `homeManagerModules.default` and set:

```nix
programs.ccpatch.enable = true;
nixpkgs.config.allowUnfreePredicate = pkg:
  builtins.elem (lib.getName pkg) [ "claude-code-patched" ];
```

This installs Claude and the proxy and registers a systemd user service on Linux
or a launchd agent on macOS. It does not import credentials or personal model
preferences. Set `programs.ccpatch.proxy.enable = false` to manage the service
separately. `programs.ccpatch.proxy.environment` accepts non-secret settings such
as `CC_OPENAI_AUTH_FILE`; do not put credentials in Nix values or the Nix store.

## Session-only model selection

On Claude Code 2.1.280 and later, `/model` and `/model <name>` change the current
session without updating the default model in settings. The picker also keeps
an effort adjustment local to the session. To change the model for new sessions,
edit the `model` setting directly. For the stock build, see
[Session-only `/model`](#session-only-model).

## Background low-memory threshold

On Claude Code 2.1.274 and later, the background daemon retires idle background
workers while free memory stays below a threshold. If memory stays low, it then
retires pinned workers too. The threshold comes from a remote flag. The default
is 1024 MB. Environment variables do not change the flag. If the free memory of
a host or container is always below the threshold, the daemon retires idle and
pinned workers every few minutes.

Both packages accept `CC_BG_LOW_MEM_MB` in the environment that **starts
the daemon**. Later clients cannot change that daemon's threshold.

- An unset, blank, invalid or non-finite value keeps the upstream flag.
  A trimmed finite JavaScript number such as `256`, `0.5`, `1e3` or `0x400`
  skips the flag read. A suffix such as `MB` is invalid.
- Zero or less disables low-memory retirement on both platforms.
- A positive value sets the Linux threshold in MiB. On macOS any positive
  value enables the native critical memory-pressure check, even when the
  flag would have disabled it.

```sh
CC_BG_LOW_MEM_MB=256 claude --bg "first task"  # Linux threshold of 256 MiB
CC_BG_LOW_MEM_MB=0 claude --bg "first task"    # alternative for a fresh daemon
```

For rollback, let jobs finish and unset `CC_BG_LOW_MEM_MB` before the next
daemon starts. The stock wrapper uses the upstream memory guard again. This
option leaves telemetry, configuration files and other flags alone. It
works independently of the mods and the frozen flag cache.

Each print mode has one extra executable on Linux and two on macOS
(pressure enabled or disabled). The macOS variants are signed ad hoc and may prompt for permissions again. See the
[native checks and host tests](docs/specs/aot-low-memory.md).

## Frozen flag cache

Claude Code fetches remote feature flags at each start and keeps a copy in
`cachedGrowthBookFeatures` in `.claude.json`. The frozen flag cache is an
opt-in way to override flags across a config directory on both builds.

With `DISABLE_TELEMETRY=1` and the undocumented
`CLAUDE_CODE_GB_DISK_CACHE_WHEN_TELEMETRY_OFF=1` in its process environment,
Claude Code does not fetch flags. It reads them from the cache. When
`CCPATCH_FROZEN_FLAGS_FILE` names a JSON object of flag values, the `claude`
wrapper does these steps before each start:

1. On the first start of each Claude Code release, it runs the release twice
   in a throwaway config directory to make sure that the release reads the
   cache (about 5 seconds). It keeps the result in
   `$XDG_STATE_HOME/ccpatch/frozen-flags/probes`.
2. If the config directory has no flag snapshot, it fetches one. If your
   environment already has `DISABLE_TELEMETRY`, `DO_NOT_TRACK`,
   `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC`, `DISABLE_GROWTHBOOK` or
   `CLAUDE_CODE_DISABLE_FEATURE_FLAGS`, it does not fetch. It prints a warning
   and starts without overrides; run `ccpatch-flags refresh` to fetch.
3. It merges the overrides into the cache.
4. It exports the two variables. The background daemon, its spare sessions, and
   its workers inherit them from the client that starts the daemon.

```sh
printf '{"tengu_bg_low_mem_mb": 0}\n' >~/.config/ccpatch/flag-overrides.json
export CCPATCH_FROZEN_FLAGS_FILE=~/.config/ccpatch/flag-overrides.json
```

With Home Manager:

```nix
programs.ccpatch.frozenFlags = {
  enable = true;
  overrides.tengu_bg_low_mem_mb = 0;
};
```

This writes `~/.config/ccpatch/flag-overrides.json` and sets
`CCPATCH_FROZEN_FLAGS_FILE` in `home.sessionVariables`, which only new login
shells read.

`ccpatch-flags` comes with both builds:

- `ccpatch-flags refresh` fetches the current flags and merges the overrides
  again. Run it when the wrapper says that the snapshot is old (after 14 days;
  set `CCPATCH_FROZEN_FLAGS_MAX_AGE_DAYS`, `0` turns the warning off). The
  fetch removes the variables above from its own environment, so it fetches
  also when you set them.
- `ccpatch-flags status` shows the snapshot age and each override with its
  cached value.
- `ccpatch-flags check` runs the release check again.

The costs:

- Claude Code telemetry to Anthropic is off. OpenTelemetry export
  (`CLAUDE_CODE_ENABLE_TELEMETRY` and the `OTEL_*` variables) still works: on
  stock 2.1.346 it exported the same events and metrics with and without the
  frozen cache.
- All flags stay at the snapshot until `ccpatch-flags refresh`. New server-side
  rollouts do not arrive. Flags that a newer release adds get their compiled
  defaults until a refresh.
- Some flags never come from the cache; they keep their compiled defaults. In
  2.1.337 there were 126 such flags. An override of one of them has no effect.
- The variables work only in the process environment, not in the `env` block
  of `settings.json`. A Claude process that starts without them, for example
  from an unwrapped `claude` or a daemon that started before you set
  `CCPATCH_FROZEN_FLAGS_FILE`, fetches the flags and overwrites the
  overrides. The wrapper merges them again at the next start and prints a
  warning. Stop an old daemon with `claude daemon stop --any`.
- The variable is not documented and can go away in any release. If the
  release check fails, the wrapper prints a warning, does not apply the
  overrides, and lets the client fetch flags as usual.

A frozen low-memory flag applies across the config directory. A valid
`CC_BG_LOW_MEM_MB` takes precedence in the daemon that starts with it.

## Nested shell text in worktree sessions

In a background worktree, use plain Git commands from that worktree.
Nested shell text such as `bash -c 'echo https://git.example.com/'` or
`sh -c 'echo digital github'` passes the ccpatch check. A bare `git`, a path
to git, `git-*`, `GIT_*`, `.git`, `git.exe`, `git.sh`, and `git.example.com`
outside a URL cause a refusal. The URL exception covers only the first host
label with at least two more labels. A path like `/repos/o/r/git/refs` or
a `.git` suffix still causes a refusal.

The patched build replaces a substring check in 2.1.301 and a looser
command-word check in 2.1.337. Stock 2.1.358 already accepts the allowed
examples. In a disposable worktree it also ran nested `git -C` against the
shared checkout, though it refused the same command directly.

The stock wrapper adds a `tool.run` mod for Bash. It checks linked Git
worktrees in background sessions and subagent calls. It checks the session
root (the current directory for a subagent) with `vcs.detect`. For commands
that may hand Git text to a shell it sends the command on stdin to the
packaged `shfmt` parser. It checks arguments from a command flag like `-c`
onward, including positional arguments. As in 2.1.337, it checks the whole
source for a computed argument or a pipe or heredoc feeding a shell.
A failed or truncated parse refuses the call. The mod can only refuse or
forward the original call unchanged. All native checks still apply.

This is a text rule. It cannot predict names constructed at runtime. It
depends on the mod loading in the worker and on Claude reporting the
linked worktree. A raw plugin checkout lacks the pinned parser and refuses
candidate calls. To roll back, restore the previous stock package and
start a fresh daemon after existing jobs finish. That restores the older
stock rules, including the gap above. The default patched 2.1.337 package
retains its own check.

After an update, run the comparison on each host. It uses private daemons,
a loopback mock and a disposable repository. The URL fixtures are data to
`printf`, never network requests. If the upstream baseline changes, review
the native policy and the hook before changing the expected refusals.

```sh
nix build .#claude-code-stock -o result-stock
CCPATCH_STOCK_CLAUDE="$PWD/result-stock/bin/claude" \
  nix develop -c uv run pytest tests/ccpatch/test_worktree_nested_git_text*.py
```

## Additional Anthropic accounts

Set `CLAUDE_CODE_OAUTH_TOKEN_1`, `CLAUDE_CODE_OAUTH_TOKEN_2`, and so on to tokens
from `claude setup-token`. Each nonblank variable adds the current Haiku, Sonnet,
Opus, and Fable aliases to `/model` and the subagent model choices. These aliases
follow the upstream catalog's first-party defaults. Historical releases and
Mythos are not listed, but explicit known model IDs still work:

```sh
export CLAUDE_CODE_OAUTH_TOKEN_1='<token for the first additional account>'
export CLAUDE_CODE_OAUTH_TOKEN_2='<token for the second additional account>'
claude --model anthropic1:claude-fable-5-1
claude --model anthropic2:claude-sonnet-5
```

Positive numeric suffixes need not be consecutive. Leading zeroes are not
supported. Qualified native aliases such as `anthropic1:fable` also work.
Unprefixed Claude models continue to use the primary login. Numbered accounts
use separate OAuth clients and send requests directly to `api.anthropic.com`,
not through the OpenAI proxy or `ANTHROPIC_BASE_URL`.

The selected account is retained in responses and resumed sessions. Tool child
processes do not inherit the numbered tokens or the provider tokens
(`CC_OPENAI_PROXY_AUTH_TOKEN`, `CC_KIMI_AUTH_TOKEN`, `CC_ZAI_AUTH_TOKEN`,
`CC_MINIMAX_AUTH_TOKEN`). Background agents get these tokens, the proxy URL
and the proxy availability flag from the dispatching session, never from job
state:

- Up to Claude Code 2.1.336, each dispatch sends them to its agent through an
  authenticated transient handoff.
- On Claude Code 2.1.337, each dispatch sends them over the authenticated
  daemon socket. The daemon keeps the newest values in memory only, and gives
  them to each agent that it starts or restarts. A running agent keeps the
  values that it started with. A dispatch from a session replaces the values,
  so a token that you remove is removed from the daemon as well. A dispatch
  from a tool or hook environment, for example `claude --bg` in a Bash tool,
  only adds or updates values, because that environment has no tokens. Such a
  dispatch can change the proxy URL only together with the proxy token. The
  values end with the daemon process.

Missing or expired tokens do not cause fallback to the primary account or another
numbered account. Replace expired tokens yourself; this route does not refresh
them or rotate accounts automatically.

The catalog describes models known to Claude Code, not each account's entitlements.
The server still decides access. `/login`, `/usage`, subscription discovery, and
other account-management features continue to describe the primary account.
Inference requests omit primary-account metadata and credit tokens. Message
Threads remain disabled for account-prefixed requests to avoid cross-account
thread reuse.

## Proxy configuration

The managed service listens on `127.0.0.1:17780`. The launcher starts it when
needed. Set `CC_OPENAI_PROXY_AUTOSTART=0` to disable service startup. Without an
available authenticated proxy, ordinary Claude use continues but OpenAI models
are unavailable.

The proxy reads provider credentials from `~/.pi/agent/auth.json` by default.
`CC_OPENAI_AUTH_FILE` or `PI_AUTH_FILE` can select another credential file. OAuth
refreshes are persisted there. Run `cc-openai-proxy --help` for model, transport,
and cache settings.

### Several Codex subscriptions

Each pi auth file is one ChatGPT account. By default the proxy uses the primary
auth file plus every `auth.*.json` next to it, for example
`~/.pi/agent/auth.json` and `~/.pi/agent/auth.work.json`.
`CC_OPENAI_AUTH_FILES` replaces that discovery with an explicit list separated
by the platform path delimiter (`:` on Linux and macOS). To log a second account
in with the pi CLI, point it at another directory, run `/login`, and copy or
link the resulting file into place:

```sh
PI_CODING_AGENT_DIR=~/.pi/agent-2 pi
ln -s ../agent-2/auth.json ~/.pi/agent/auth.work.json
```

The proxy persists refreshed tokens into whichever file it read, so a symlink
keeps the pi CLI in the second directory logged in as well.

The proxy reads each account's usage from the Codex usage endpoint (no quota is
consumed) and refreshes it every `CC_OPENAI_USAGE_TTL_MS` milliseconds (default
300000). Requests are spread over accounts in proportion to remaining capacity
per hour until reset: an account at 10% remaining with a reset in six hours
weighs the same as one with half the plan capacity, 10% remaining, and a reset
in three hours. Plan capacities are relative multipliers from a built-in table
(`plus` 1, `prolite` 5, `pro` 20, ...); `CC_OPENAI_PLAN_CAPACITY=plus=1,pro=20`
overrides entries. A Claude Code session stays on the account it first used
while that account is available, which keeps the Codex prompt cache warm.

### Usage limits

When an account reports a usage limit, the proxy marks it unavailable until the
reset time and retries the request on another account. When no account is
available, the proxy answers with an Anthropic-shaped 429 (`rate_limit_error`)
carrying the `anthropic-ratelimit-unified-*` headers, with the earliest reset
across accounts. Claude Code then shows its usage-limit dialog ("You've hit your
weekly limit · resets ...") and can wait for the reset instead of reporting a
server error. Claude Code only waits automatically when the reset is less than
24 hours away; weekly Codex windows usually exceed that.

Successful responses carry the same headers with `allowed` status and the
serving account's window utilization, so Claude Code's usage warnings reflect
the Codex plan. Set `CC_OPENAI_USAGE_HEADERS=0` to omit them. Transient
per-minute rate limits are returned as a plain 429 with `retry-after`, which
Claude Code retries by itself.

For a separately managed proxy, set both `CC_OPENAI_PROXY_URL` and
`CC_OPENAI_PROXY_AUTH_TOKEN`. An explicit but unusable configuration is an error;
the launcher does not silently fall back. Use TLS or a trusted local tunnel when
the proxy is not on localhost.

### Proxy bearer files

The local bearer is stored in
`${XDG_STATE_HOME:-$HOME/.local/state}/cc-openai-proxy/auth-token` on Linux, or
`~/Library/Application Support/cc-openai-proxy/auth-token` on macOS. The proxy and
`cc-openai-proxy-auth` helper create a random 32-byte token if the file is absent.
For this **managed** mode, the immediate parent directory must be owned by the
current user with mode `0700`; the regular token file must have the same owner
and mode `0600`. Neither may be a symlink. Invalid existing files are rejected,
not repaired or replaced. Select another managed path with `--auth-token-file`
or `CC_OPENAI_PROXY_AUTH_FILE`.

For Kubernetes Secrets and other **externally managed** credentials, use an
existing file instead:

```sh
cc-openai-proxy --host 0.0.0.0 --auth-token-source-file /run/secrets/proxy-auth/token
# Alternatively, set CC_OPENAI_PROXY_AUTH_SOURCE_FILE to that path.
```

External mode reads the file without creating, chmodding, or replacing it. It
allows symlinks (including Kubernetes Secret-volume links), different ownership,
and read-only or group-readable modes. The resolved source must be a readable
regular file. Missing or invalid sources stop startup; there is no fallback to a
managed token. The deployment is responsible for access control: use a read-only
Secret mount and restrict access with the pod's UID/group configuration. Do not
put secrets in images or the Nix store. Protect non-local connections with TLS or
a trusted tunnel and restrict network access to the proxy.

Both modes accept a nonempty token of any length made of printable ASCII
characters without whitespace. One final LF or CRLF is allowed; other line breaks,
control characters, and non-ASCII bytes are rejected. Use a high-entropy token;
acceptance does not guarantee strength. Generation remains 32 random bytes encoded
as 43 base64url characters.

The managed and external options are mutually exclusive. A CLI file option
selects the mode and overrides both environment variables; without a CLI option,
setting both variables is an error. The helper supports the same options and
prints the token to stdout. The managed Claude Code launcher continues to use the
platform-default managed file, regardless of these environment variables. Clients
of a separately managed proxy still need `CC_OPENAI_PROXY_URL` and
`CC_OPENAI_PROXY_AUTH_TOKEN`.

The proxy loads either token file **once, before listening**. Restart the proxy
(or roll out new pods) after Secret rotation and update clients to use the new
token. A Kubernetes volume update alone does not change the in-memory token.

### Tool call IDs

The proxy encodes tool call IDs that contain characters outside `A-Z`, `a-z`,
`0-9`, `_`, and `-`. The wire format is `ccpatch_tc1_` followed by the original
UTF-8 ID in unpadded base64url. IDs that already start with this reserved prefix
are encoded too. Other valid IDs are unchanged. The proxy decodes one layer on
both tool calls and tool results before conversion to OpenAI requests.

pi-ai combines the OpenAI tool call ID and Responses item ID as
`call_id|item_id`. The encoding preserves both IDs without truncation; two
64-character IDs produce a 184-character wire ID. It does not store account or
routing information and does not require a persistent lookup table.

Legacy unencoded IDs remain supported on input. Malformed encoding envelopes
are left unchanged. The prefix is reserved: an old external ID that exactly
matches a canonical envelope cannot be distinguished from an encoded ID.
New responses escape that case. Stored sessions are not rewritten, so old
OpenAI tool calls can still prevent a direct switch to Claude.

### Migrate existing transcripts

Preview all transcripts under `~/.claude/projects`, including subagent transcripts:

```sh
ccpatch migrate-tool-ids
# From this repository: uv run ccpatch migrate-tool-ids
```

Stop all Claude sessions that write to this directory, then apply the migration
from a separate terminal:

```sh
ccpatch migrate-tool-ids --apply
```

Use `--projects-dir PATH` for another machine's copied transcript directory or a
custom Claude configuration directory. `--dry-run` explicitly selects the default
read-only preview. The tool does not change credentials or send transcript data
anywhere.

The migration recognizes `call_…|fc_…` and `call_…|ctc_…` IDs. It encodes tool-call
and tool-result fields with the proxy's wire format, including repeated messages,
embedded progress messages, and tool-reference metadata. It leaves native IDs,
already encoded IDs, message text, tool inputs, and tool-output bodies unchanged.
Other unknown composite formats are not migrated. Existing OpenAI sessions remain
compatible with the updated proxy after migration.

Each affected file gets an exact, private (`0600`) adjacent backup named
`SESSION.jsonl.ccpatch-tool-ids-UNIQUE.bak` before atomic replacement. Backups are
not scanned on subsequent runs; rerunning the migration is safe. To restore a
file, stop its Claude session and copy the corresponding backup over the original
`.jsonl` file. Backups contain conversation data: protect and retain them until
you have verified the migrated sessions.

Unchanged JSONL lines remain byte-for-byte identical. Changed lines are
reserialized, with their line endings and all unrelated JSON values preserved.
The replacement retains the file's permission mode, but not its timestamps,
extended attributes, or other filesystem metadata. Malformed records (including
duplicate JSON keys) cause the entire file to be left untouched. Errors are
reported per file with a nonzero exit status; other files can still be migrated.
Symlink files/directories are not followed, and hardlinked files are rejected.

The tool checks for concurrent changes before replacement, but cannot lock out
Claude's writers. **Do not apply it to active sessions**: a writer could append
between that check and the replacement, or retain an open handle to the old file.
It does not modify the messages already loaded in a running Claude process.

## Retraction archives

For Claude Code 2.1.274, 2.1.280, 2.1.288, 2.1.301, and 2.1.337, retractions remove messages from active conversation
state as before, but retain local archive copies. The patch covers terminal
retractions, SDK persistence eviction, and text-continuation replacement. Tool
cancellation and fallback behavior are unchanged. This does not undo tool side
effects, and it does not yet display archived blocks.

The transcript contains `ccpatch-retracted` metadata records instead of the
removed message records. Each record has `schemaVersion: 1`, an `archiveId`,
`originalUuid`, `sessionId`, and an escaped `payloadJson` containing the original
record. When the persisted and live versions differ, `livePayloadJson` also
retains the live version. There is no top-level `uuid` or nested message object:
upstream deletion code must not mistake an archive for the original message.

Stock 2.1.274, 2.1.280, 2.1.288, 2.1.301, and 2.1.337 ignore these records when loading conversation context and
keep them during local transcript compaction. Newer versions remain selected and
fail patching if required anchors change; other Claude versions and external
transcript tools have not been validated. Forks
and exports that copy only recognized messages can omit archives. Session
retention and deletion still apply to the whole file.

The patched process holds archives outside active message arrays, accessible to
future display code through
`globalThis.__ccpatchRuntime.retractions.snapshot(sessionId)`. Snapshots contain
complete decoded messages, a revision, a stable observed UUID timeline, and
placement metadata: original index, preceding/following UUIDs, parent UUID, and
on-disk record index. Display code must merge copies only into its presentation
model, never into the active conversation. No red-text display is implemented.

Archive records do not go through transcript event persistence or mirror
callbacks. Normal API requests use only the native active conversation. A tool
that explicitly reads the transcript, an external backup, or a raw-file upload
can still expose its contents. Archives increase local disk and memory use.
With an injected V5 backend, copies remain in memory only and native disk purge
continues. The patch does not send archive records to that backend: upstream
provides no way to prove that it is local. Same-file archival is enabled only
for direct local transcript storage.

Local replacement uses a private temporary file and atomic rename inside the
native serialized write queue. A synchronous final file check and rename prevent
same-process metadata appends from interleaving with replacement; changed files
are retried up to three times. This does not lock out other processes.
Archive write failures retain the in-memory
copy and fall back to native deletion, rather than keeping a normal message
that could return to context. This is best-effort persistence, not a guarantee
against process crashes, disk failure, or concurrent external writers.

## Development and validation

```sh
nix develop
uv sync --locked
uv run ruff check src tests
uv run ruff format --check src tests
uv run ty check
uv run pytest
npm --prefix proxy ci
npm --prefix proxy test
nix flake check
```

The Nix proxy build runs its JavaScript tests. Flake checks build all packages
and run the Python suite. Tests that need historical upstream captures are
explicitly skipped when captures are absent; a green unit run is not a full
historical compatibility sweep.

After building on a supported host, exercise the actual patched executable:

```sh
nix build
CCPATCH_TEST_PATCHED_BINARY="$PWD/result/libexec/claude-code/claude" \
  uv run pytest tests/ccpatch/test_elf_integration.py \
    -k patched_binary_help
```

Run the workstation tests on each native host. They build the stock and
Catppuccin packages without installing them. The tests use private tmux
servers, disposable homes, fake keys and a loopback Messages API. For the
Subspace test, point the variable at a trusted checkout of the hook module.

```sh
CCPATCH_SUBSPACE_MOD=/path/to/subspace/plugin/subspace/hooks/register.ts \
  nix develop -c bash tests/stock-host.sh
```

The test copies only the module. A private Unix socket supplies a synthetic
batch to the background worker before and after resume. Each time it checks
the acknowledgement, the next API request, the saved turn and the attached
terminal for the visible prompt, reply and auto mode. No channel argument
or live relay is involved. Without `CCPATCH_SUBSPACE_MOD`, only the fixture
plugin tests delivery. The suite reports skips for optional archive inputs
and the legacy comparison when those are absent.

For the additional compaction comparison, build the legacy package. Compare
the stock wrapper with the patched 2.1.337 executable using private tmux
servers, isolated daemons, fake credentials and a loopback Messages API.

```sh
nix build .#claude-code-stock -o result-stock
nix build .#claude-code-patched -o result-patched
CCPATCH_STOCK_CLAUDE="$PWD/result-stock/bin/claude" \
CCPATCH_COMPACT_BASELINE="$PWD/result-patched/libexec/claude-code/claude" \
  uv run pytest tests/ccpatch/test_compact_session.py
```

Both builds must request a summary after the tool batch, send the summary
and the preserved tool pair on the next step, honor the cooldown and finish
with one prompt ID. The tests also check print resume, an interrupted
summary, disabled auto-compaction and a forced subagent call.

For model selection, install tmux and run the terminal checks on each host.
These start concurrent sessions on a private socket and compare real request
bodies, settings file identity, change time and contents. To check the native
edit and drift detection separately, point `CCPATCH_AOT_MODEL_INPUT` at the
pristine `package/claude` from any pinned stock archive.

```sh
CCPATCH_STOCK_CLAUDE="$PWD/result-stock/bin/claude" \
  uv run pytest tests/ccpatch/test_aot_model.py
CCPATCH_AOT_MODEL_INPUT="$PWD/package/claude" \
  uv run pytest tests/ccpatch/test_aot_model.py -k drift
```

The build checks Bun image format, string cells, instructions and branch
targets. On drift, inspect the picker’s default callback read, both command
handlers and the model and effort saves in the config handler before
updating the checks. Repeat the terminal tests even if the build succeeds.

For 2.1.358 the combined edits applied to the pinned Linux arm64, Linux
amd64 and macOS arm64 inputs. Both Linux architectures passed native builds
and host checks, including attached terminals before and after resume.
macOS arm64 has only structural checks and Nix evaluation. It still needs a
native build, signature verification and the workstation tests above.

Stock 2.1.358 can request its own auto mode review when a completed
response lacks a server review and the client classifier is available.
It respects a disabled fallback switch. With nonessential traffic disabled
and no flag cache loaded, the same write was denied on both stock 2.1.358
and patched 2.1.337. See the [auto mode host checks](docs/specs/auto-mode-local-fallback.md)
for the policy and credential controls and the limits of the mocks.
The [migration inventory](docs/specs/aot-native-logic.md#aot-migration-inventory)
tracks the other differences.

To run the plugin tests and manifest validation directly:

```sh
result-stock/libexec/claude-code/claude plugin test plugin
result-stock/libexec/claude-code/claude plugin validate plugin
```

Claude Code writes the mod API's type declarations to
`plugin/.claude-plugin/types/` when it loads the plugin from a checkout. With
them, `npx -p typescript tsc -p plugin` type-checks the plugin.

Historical source tests use local, untracked `build/sweep-resume/` captures or
the documented `CCPATCH_*` environment variables in each test. Upstream Claude
binaries and extracted upstream source are not included.

For 2.1.337, set `CCPATCH_337_SOURCE` to a file containing the output of
`ccpatch.cli._entry_source` on the pristine `package/claude` bytes. Run
`uv run pytest tests/ccpatch/*_337.py -k native` once per Linux package pinned
in `upstream.json`. Both inputs work on either host. The minifier assigns
different names across builds. When checking a rewritten call, take the
expected bindings from the same pristine input so a change of names passes
and a change of arguments fails.

## Upstream software

Claude Code itself is proprietary and its fetched/patched package is marked
unfree. This repository contains build recipes and compatibility code, not
redistributed upstream executables.
