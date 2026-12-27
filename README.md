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
`claude-code-stock`, `ccpatch`, `cc-openai-proxy`, and
`cc-openai-proxy-launcher`. All four platform sources of both Claude builds are
pinned in `upstream.json`; `flake.lock` pins the Nix build dependencies.

Linux execution currently requires an FHS host loader. The executable is not
modified with `patchelf`, which could damage the Bun container. NixOS needs a
separate loader/FHS setup. Darwin repacking remains experimental; evaluating a
Darwin derivation does not validate it on a Mac.

On Darwin, the `claude` wrapper sets `CLAUDE_CODE_SHELL` to a Nix bash, so that
Bash commands do not run in the bash 3.2 of macOS. A `CLAUDE_CODE_SHELL` that is
already set is kept.

## Stock build

From Claude Code 2.1.339, upstream ships an ahead-of-time compiled executable
with no JavaScript, so ccpatch cannot patch it. `claude-code-stock` is the
unmodified upstream executable, pinned by the `stock` entry in `upstream.json`,
with the ccpatch `claude` wrapper. It has none of the patch sets. Its wrapper
does not configure the compatibility proxy, because the stock executable does
not use it.

```sh
nix build .#claude-code-stock
```

The stock pin is **2.1.358**. Use this flavor for native Anthropic access.
For the compatibility proxy, numbered accounts or the full patch suite, use
the default `claude-code-patched` (2.1.337).

To use it with Home Manager, set `programs.ccpatch.flavor = "stock"` and allow
the unfree `claude-code-stock` package. With the stock flavor, the proxy service
is off by default; set `programs.ccpatch.proxy.enable = true` to run it anyway.

### Switching and rollback

Keep the previous generation and launcher options until you have tested a
fresh session. Let active jobs finish first. A running daemon can keep the
old executable and plugin environment across a package change. Start the
next daemon through the selected wrapper. For prompt delivery by a plugin
mod, omit its development channel argument and keep `--permission-mode auto`
if you use auto mode.

To roll back, restore the previous Home Manager generation and launcher
options, or return `programs.ccpatch.flavor` to `"patched"`, allow
`claude-code-patched` and restore any earlier proxy settings. For a standalone
install, run `nix build .#claude-code-patched -o result-patched` and use
`result-patched/bin/claude`. Test with a fresh session. Switching executables
does not convert saved jobs or guarantee backward-compatible transcripts.

### Mods

The stock wrapper loads the ccpatch plugin in `plugin/` (the `ccpatch-plugin`
package). The plugin is a set of mods: hooks modules that run inside Claude
Code. They give the stock executable several behaviours of the patched build, with
a different user interface in places. The wrapper adds the plugin to
`CLAUDE_CODE_PLUGIN_DIRS` and keeps the directories that are already in that
variable. Set `CCPATCH_MODS=0` to start without the mods.

A background session gets the mods when the background daemon was started by
the wrapper, because the daemon keeps the environment of the session that
started it.

The patched build does not load the plugin, because its patch sets already
give these behaviours. Earlier mods were also tested on stock 2.1.337,
2.1.346 and 2.1.347. The nested shell check was tested on 2.1.358.
Without the Nix wrapper, build the plugin with
`nix build .#ccpatch-plugin -o result-plugin` and load it with
`claude --plugin-dir "$PWD/result-plugin"`. The [nested shell check](#nested-shell-text-in-worktree-sessions)
needs the parser path set by that build.

#### Session-only `/model`

`/model <name>`, an Enter in the `/model` picker, and a model change in
`/config` change the model of the current session only. The default model for
new sessions stays as it was. An effort change in the picker also stays in the
session.

Stock Claude Code switches the model and saves it in the user `settings.json`
in one step. The mod lets the save happen, and then writes back the earlier
values of `model`, `effortLevel` and `modelSettings.<model>.effortLevel`. It
does not change other keys. If `settings.json` is a symbolic link, the mod
writes the file that the link leads to.

Differences from the `model-session-only` patch set:

- The picker still says "Your pick is the default for new sessions" and "enter
  to save", and the result line still says "saved as your default for new
  sessions". A toast says that the default is unchanged.
- For a moment, `settings.json` holds the new model. A session that starts in
  that moment uses it as its default.
- If `settings.json` is not valid JSON, the mod does not restore it and shows a
  toast.

#### Thinking display

Each thinking block shows in full in the main view, without `verbose`. While
the model thinks, its thinking shows live in a band above the prompt. The band
shows the last 12 rows and clears when the thinking block ends.

Differences from the `thinking-expanded` and `streaming-thinking` patch sets:

- Stock Claude Code folds thinking into the summary line of a group of tool
  calls. The mod unfolds each such group, so the tool calls of the group also
  show as one row each. Their output stays short.
- Live thinking shows in the band above the prompt, not in the message list, as
  raw text, not formatted as markdown. A long block shows only its end.
- Only the main conversation's thinking shows live, not a subagent's.

#### `compact_session` tool

The model can call `mcp__ccpatch__compact_session` to compact the session.
Compaction runs when the turn ends. Then the plugin sends the prompt "The
compaction that you scheduled with compact_session is done. Continue the task.",
so the model continues its work. A second call within 300 seconds schedules
nothing. The tool needs no permission rule.

Differences from the `compact-session-tool` patch set:

- The tool name has the `mcp__ccpatch__` prefix.
- The patched build compacts before the next model request inside the turn.
  The mod compacts after the turn, so the tool result tells the model to end its
  turn. Continuing takes one more short turn, also when the task was done.
- `-p` runs do not get the tool, because the process ends with its last turn,
  before a compaction can run.
- A subagent's call is refused. If the user interrupts the turn, the compaction
  does not run.

#### Retraction archive

Stock Claude Code removes some rows from the main transcript file after it
writes them: a retraction. It does this, for example, when the model's reply
asks for a tool call but has none, and Claude Code retries the request. Stock
keeps no copy. The mod copies each row of the main conversation as Claude Code
stores it. When a turn ends, and again one second later, it compares the copies
with the transcript file. For each row that the file no longer has, and that a
later row of the file follows, the mod writes:

- a file `<session id>/ccpatch-retracted/<row uuid>.json` beside the transcript
  file, in the session's folder. It holds the row as stored (its type, role and
  content blocks: text, thinking, tool calls and tool results), the uuids of the
  rows of the file before and after it, the other rows retracted with it, and
  when the mod copied the row and found it missing;
- one system row per check in the transcript, named `ccpatch.retracted`. The
  transcript shows its first line, dim ("ccpatch kept 2 retracted rows
  (thinking, text)"). The transcript view (ctrl+o) shows the retracted content,
  up to 20000 characters. The row's data holds the same records as the files,
  without the content when it is larger than 90000 characters.

Claude Code loads the row on resume and never sends it to the model. The model
can read the files and the transcript with its own tools. The files stay as long
as the session's folder does.

`/compact` keeps the earlier rows in the file, but Claude Code can later rewrite
the file without the rows before a compaction. The mod does not archive those
rows. It checks before each compaction and before a session swap (`/clear`,
`/resume`). It does not watch
subagents: stock keeps the retracted rows of a subagent in its transcript.

Differences from the `retraction-archive` patch set:

- The mod keeps the row as stored, not the whole transcript record: no parent
  uuid, timestamps, structured tool result or the live version of the row.
  Placement is the uuids of the rows before and after, not indices.
- The archive is a system row of the stock format and a set of files. The
  patched build puts a `ccpatch-retracted` record in place of the removed row.
- The mod finds a retraction only when the turn ends. If the session ends
  within one second of that, the retraction can be lost. A retraction that no
  later row follows is found at the next turn.
- In a `-p` run, Claude Code does not always store the system row of the last
  turn, so only the files have the archive.
- Display code cannot read the archive from the process: there is no
  `__ccpatchRuntime.retractions.snapshot`. It reads the files or the system
  rows.

The patched build does not load the plugin. If you load it there, the mod skips
rows that the patch set already archived. The mod was tested with a malformed
tool call reply on stock 2.1.337, 2.1.346 and 2.1.354, in `-p` and interactive
sessions.

### Thinking summaries in `-p` runs

Stock Claude Code requests summarized thinking in interactive sessions and in
`-p --output-format stream-json --verbose` when `showThinkingSummaries` is on.
In `-p` text and json runs it always requests omitted thinking, so the
transcript has no summaries.

The stock wrapper adds `--thinking-display summarized` to each `-p` or
`--print` run (also in a short option group such as `-cp`), unless the
arguments already contain `--thinking-display`. Set
`CCPATCH_THINKING_SUMMARIES=0` to turn this off.

Differences from the `thinking-summaries-noninteractive` patch set of the
patched build:

- The wrapper does not read `showThinkingSummaries`. It requests summaries in
  every `-p` run, also when the setting is off.
- In `-p --output-format stream-json --verbose`, the wrapper requests
  `summarized` where stock would otherwise request live thinking updates.
- In the 2.1.337 source, an explicit `--thinking-display` also applies to
  synchronous subagents, which are otherwise forced to omitted thinking. This
  was not checked on the AOT releases.

The risk: `--thinking-display` is a hidden flag. `--help` does not list it, and
upstream can change or remove it without a changelog entry. The
`claude-code-stock` build stops with an error if the executable does not
contain the option. If a release removes it with no build in between, every
wrapped `-p` run fails with an unknown-option error; set
`CCPATCH_THINKING_SUMMARIES=0` until the wrapper is updated.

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

Set `CC_BG_LOW_MEM_MB` to replace the threshold, in MB. A value of `0` or less
disables the guard. If the variable is unset, empty, or not a number, the daemon
uses the flag threshold. On macOS the guard uses memory pressure, not free
memory, so only a value of `0` or less has an effect there.

```sh
export CC_BG_LOW_MEM_MB=256  # retire workers only below 256 MB free
export CC_BG_LOW_MEM_MB=0    # never retire workers for low memory
```

The daemon reads the variable from its own process environment. Set it in the
shell environment of the session that starts the daemon. A daemon that is
already running keeps the value it started with.

`CC_BG_LOW_MEM_MB` is a patch set, so the stock build ignores it. On the stock
build, set the flag `tengu_bg_low_mem_mb` with the
[frozen flag cache](#frozen-flag-cache).

## Frozen flag cache

Claude Code fetches remote feature flags at each start and keeps a copy in
`cachedGrowthBookFeatures` in `.claude.json`. No setting or environment
variable overrides a flag. The frozen flag cache is the one override that works
on the stock build. It is opt-in, and it works with both builds.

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

Differences from `CC_BG_LOW_MEM_MB` on the patched build: the value applies to
all sessions of the config directory, and it changes only at the next daemon
start.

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

Run the stock host checks on each target with a local recording server.
They use temporary homes and a fake key. The background test starts a
private daemon, checks auto mode and the ccpatch tool in a model request,
stops the worker, resumes the same session and receives a prompt from a
second fixture plugin without channel arguments.

```sh
nix build .#claude-code-stock -o result-stock
CCPATCH_STOCK_CLAUDE="$PWD/result-stock/bin/claude" \
  uv run pytest tests/ccpatch/test_thinking_display.py \
    tests/ccpatch/test_mods_plugin.py tests/ccpatch/test_stock_background.py
```

For stock 2.1.358, the three target archives passed SHA-512, architecture
and option checks. Nix evaluated all three. Only Linux arm64 has run the
host checks, including an interactive attach before and after resume.
Linux x86-64 and macOS arm64 still need native builds, the suite above and
an attached terminal check for visible plugin prompts and auto mode.

With a loopback endpoint on Linux arm64, auto mode honored mock allow and
deny verdicts for the same file write. It denied the reviewed action when
the response omitted the verdict. No local classifier request followed.
This does not establish behavior with a live Anthropic account. Stock does
not install the local fallback patch or native syntax palette. See the
[nested shell check](#nested-shell-text-in-worktree-sessions),
[migration inventory](docs/specs/aot-native-logic.md#aot-migration-inventory)
and the [low-memory option](#background-low-memory-threshold).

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
