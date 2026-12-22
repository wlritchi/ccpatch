# Patch sets on the stock AOT binary

Status: finding, 2026-12-14. No mechanism is chosen yet.

## Problem

From Claude Code 2.1.339, upstream ships an ahead-of-time (AOT) compiled
executable with no JavaScript (see `aot-upstream-builds.md`). ccpatch stays on
2.1.337, the last release with JavaScript. The pin stays the primary build.
This spec answers one question for each patch set in `default_patch_sets`: can
a layer outside the client give the same behaviour on the stock AOT binary? If
so, the pin matters less when an upgrade becomes necessary.

The user ranked the features:

| Priority | Patch sets                                                                                                                                                                                                                          |
| -------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| P1       | `channels-enabled`, `dev-channel-inheritance`, `agents-view-handoff`, `background-provider-environment`, `thinking-expanded`, `streaming-thinking`, `thinking-summaries-noninteractive`, `retraction-archive`, `model-session-only` |
| P2       | `multi-provider-sdk` and the proxy (OpenAI, other providers, numbered Anthropic accounts), `auto-mode-local-fallback`, `compact-session-tool`                                                                                       |
| P3       | `background-low-memory-threshold`, `catppuccin-syntax-scopes`                                                                                                                                                                       |

A reduced or different user interface on the stock binary is acceptable.

## Summary

Most P1 behaviour can move. The research spec did not consider the most useful
extension point: **mods**. A mod is a TypeScript hooks module in a plugin, and
it runs inside the client. Mods are available on both the pin and the stock
binary.

| Patch set                           | Pri. | Verdict on stock 2.1.346                                 | Mechanism                                                                         |
| ----------------------------------- | ---- | -------------------------------------------------------- | --------------------------------------------------------------------------------- |
| `agents-view-handoff`               | P1   | Full; nothing to do                                      | Upstream forwards the configuration since 2.1.288                                 |
| `background-provider-environment`   | P1   | Full, after the gateway                                  | Settings `env` and `customHeadersHelper`; credentials in the proxy                |
| `channels-enabled`                  | P1   | Full where the user controls managed settings            | Managed drop-in with `channelsEnabled: true`                                      |
| `dev-channel-inheritance`           | P1   | Full with a mod transport; partial with a plugin channel | Mod that delivers messages with `$.prompt.submit`                                 |
| `thinking-expanded`                 | P1   | Close                                                    | Mod: `ui.render` on `ToolGroup`                                                   |
| `streaming-thinking`                | P1   | Partial                                                  | Mod: `turn.step` stream and a band above the prompt                               |
| `thinking-summaries-noninteractive` | P1   | Full                                                     | `showThinkingSummaries`; the wrapper adds `--thinking-display summarized` to `-p` |
| `model-session-only`                | P1   | Full behaviour, stock UI text                            | Mod: `config.set` hook restores the saved model                                   |
| `retraction-archive`                | P1   | Partial; built and tested on a real retraction           | Mod: `session.append` capture and turn-end diff                                   |
| `multi-provider-sdk`                | P2   | Partial (most of it)                                     | Proxy as the gateway for all traffic; `modelPicker` and `modelSettings`           |
| numbered Anthropic accounts         | P2   | Full for inference                                       | Gateway swaps the token by model prefix                                           |
| `auto-mode-local-fallback`          | P2   | Full in gateway mode                                     | Stock falls back to its own classifier behind a gateway                           |
| `compact-session-tool`              | P2   | Near-full                                                | Mod: a registered tool and `$.session.compact()`                                  |
| `background-low-memory-threshold`   | P3   | Partial                                                  | Frozen flag cache only                                                            |
| `catppuccin-syntax-scopes`          | P3   | Partial                                                  | `dark-ansi` theme with a Catppuccin terminal palette                              |

## Evidence

The evidence comes from these sources:

- the extracted 2.1.337 JavaScript;
- the strings of the stock 2.1.346 linux-x64 executable;
- the upstream changelog and the documentation at code.claude.com/docs,
  fetched on 2026-12-14;
- runs of stock 2.1.346 on the host.

Stock runs used throwaway `CLAUDE_CONFIG_DIR`s. The model endpoint was a local
recording mock of the Messages API at `ANTHROPIC_BASE_URL`. The mock streams one
thinking block and one text block, and it records each request. No run used
real credentials. Interactive runs were driven in tmux. Managed settings were
tested under a `bwrap` overlay of `/etc`.

Consequences of this setup:

- The mock cannot answer the auto mode classifier, and it cannot start a
  server-side retraction.
- The served model catalog of a real claude.ai login was not seen.

[Open checks](#open-checks-with-real-credentials) lists what is still to check.

The scripts and the throwaway configurations are not in the repository.

## Extension points on stock 2.1.346

### Mods

A plugin can declare `"modules": ["./register.ts"]` in `hooks/hooks.json`. The
client runs the module in its own process. Mods have been on by default since
2.1.287. The changelog has mod entries back to 2.1.290 at the latest, so the
2.1.337 pin has them too. Each build writes its own type declarations
(`claude-code.d.ts`).

There are three ways to load a mod:

- `--plugin-dir <dir>`. No trust prompt appeared.
- `CLAUDE_CODE_PLUGIN_DIRS`, in the process environment or in the settings
  `env` block.
- A marketplace install.

The hooks and APIs that the findings use:

| Hook or API                      | Used for                                                          |
| -------------------------------- | ----------------------------------------------------------------- |
| `ui.render`                      | Change the props of a component before it renders                 |
| `turn.step`                      | See model output chunks while they stream, including thinking     |
| `turn.complete`                  | Act when a turn ends                                              |
| `session.append`                 | See each transcript row with its uuid                             |
| `config.set`                     | Wrap writes to settings                                           |
| `session.start`                  | Start work when a session starts                                  |
| `$.tool.register`                | Add a tool that the model can call                                |
| `$.session.compact()`            | Compact the session, as `/compact` does                           |
| `$.session.append({name, data})` | Add a named system row (2.1.333+) that is never sent to the model |
| `$.prompt.submit`                | Send a prompt into the session                                    |
| `$.fs`                           | Read and write files                                              |

Mods are an upstream contract with types for each build. They are not minified
anchors. The mod API changes often, so the maintenance cost is real, but much
lower than the cost of patching.

A mod cannot do these things:

- change the request body, for example `thinking.display`;
- change the schema of a built-in tool;
- open a gate in the client;
- change the arguments that the agents view gives to a dispatched session.

### Gateway: `ANTHROPIC_BASE_URL` with the subscription login

With only `ANTHROPIC_BASE_URL` set, stock sends the saved claude.ai login to the
base URL. It sends the `Authorization: Bearer` header and the `oauth-2025-04-20`
beta. The documentation for LLM gateways, under "Subscriptions and gateways",
says the same. So the proxy can forward first-party traffic unchanged and route
other models by name.

Stock sends model IDs that it does not know, for example `openai:gpt-6.1-sol`,
as written. It prints `[claude-code:unrecognized_model]` and continues.

These are the known costs of a non-Anthropic base URL:

- Remote Control is off (documented since 2.1.196).
- Organization policy is not fetched (documented).
- The auto mode role changes. See
  [`auto-mode-local-fallback`](#auto-mode-local-fallback).
- Every request depends on the proxy.

The internal variable `_CLAUDE_CODE_ASSUME_FIRST_PARTY_BASE_URL` is still in
2.1.346. It may avoid the first two losses. It is not tested.

### Settings

These settings are relevant:

- **`modelPicker`** (2.1.242+) adds labelled rows to `/model`. A row's
  `behavesAs` maps an unknown ID to the capabilities of a known model.
- **`modelSettings.<id>.autoCompactWindow`** sets the context window of one
  model. Without it, stock assumes 1M for an unknown ID.
- **The settings `env` block** reaches the daemon, the spare sessions and the
  background jobs.
- **`customHeadersHelper`** (2.1.341+) is a command that prints request headers.
  It runs again for each request, also in a spare session that started earlier.
- **`showThinkingSummaries` and `verbose`** control thinking. See the
  [thinking](#thinking-display) section.
- **`modelPricing`** is read only from managed sources.

### Managed settings

Stock reads `/etc/claude-code/managed-settings.json` and drop-ins in
`/etc/claude-code/managed-settings.d/`. A drop-in merges with the base file.
On macOS the directory is `/Library/Application Support/ClaudeCode`.

Writing these files needs root, or admin on macOS. `--settings` and the
undocumented `CLAUDE_CODE_MANAGED_SETTINGS_PATH` do not change managed values.

If server-managed settings or MDM are in force, a local file is skipped.

### Hidden CLI flags

`--thinking-display <summarized|omitted|updates>` is not in `--help`. It is in
the 2.1.346 strings and in the argument list of the Agent SDK.

### Remote feature flags

The client fetches flags from a fixed host, `https://api.anthropic.com/`, at
`/api/eval/sdk-…`. `ANTHROPIC_BASE_URL` does not move this request, so the
proxy cannot serve flags.

The override hooks are stubs in the public build:

- `getEnvironmentOverrides(){return null}`;
- `readConfigOverrides(){return}`.

`CLAUDE_INTERNAL_FC_OVERRIDES` had no effect on 2.1.346.

The one override that works is a **frozen flag cache**. Every Claude process
needs `DISABLE_TELEMETRY=1` (or `DO_NOT_TRACK=1`) and
`CLAUDE_CODE_GB_DISK_CACHE_WHEN_TELEMETRY_OFF=1` in its process environment.
The client then does not fetch flags. It reads `cachedGrowthBookFeatures` from
`.claude.json`. Two tests confirmed this on 2.1.346:

- a test with the flag `tengu_kairos_push_notifications` and the
  `PushNotification` tool;
- the channel tests below, which also showed that background workers read the
  frozen value.

The costs of the frozen cache:

- Telemetry is off.
- All flags stay at the snapshot until it is refreshed.
- 126 flags never read the disk cache. Their values are the compiled defaults.
- The two variables do not work from the settings `env` block.
- A process that starts without the variables fetches the flags and overwrites
  the cache. So a launcher must merge the overrides again before each start.
- The variable is not documented and can go away in any release.

Use the frozen cache only as a fallback.

#### OpenTelemetry with the frozen cache

The user made the frozen cache conditional on OpenTelemetry export. Test on
stock 2.1.346, 2026-12-14: `-p` runs exported OTLP over `http/json`
(`CLAUDE_CODE_ENABLE_TELEMETRY=1`, `OTEL_METRICS_EXPORTER=otlp`,
`OTEL_LOGS_EXPORTER=otlp`) to the recording mock. The cache was seeded with
`tengu_kairos_push_notifications: true`.

| Environment (with the disk-cache variable unless noted) | `/v1/logs` | `/v1/metrics` | Cache read   |
| ------------------------------------------------------- | ---------- | ------------- | ------------ |
| no variables                                            | yes        | yes           | no, fetched  |
| `DISABLE_TELEMETRY=1`                                   | yes        | yes           | yes          |
| `DO_NOT_TRACK=1`                                        | yes        | yes           | yes          |
| `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1`            | yes        | yes           | yes          |
| `DISABLE_TELEMETRY=1`, no disk-cache variable           | yes        | yes           | no, defaults |
| `DISABLE_TELEMETRY=1`, `OTEL_*` in the settings `env`   | yes        | yes           | yes          |

Each run exported the same events (`api_request`, `assistant_response`,
`managed_settings_resolved`, `plugin_loaded`, `user_prompt`) and metrics
(`active_time.total`, `cost.usage`, `session.count`, `token.usage`). The OTLP
path does not test the telemetry-off variables.

All three variables enable the disk-cache mode. In the 2.1.337 source,
`DISABLE_TELEMETRY` and `DO_NOT_TRACK` give the same mode (`no-telemetry`).
`CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC` gives `essential-traffic`, which
turns off more. `DO_NOT_TRACK` is a convention of many tools, so every command
from the Bash tool would inherit it. The user chose `DISABLE_TELEMETRY`.

#### Frozen flag cache launcher (built)

The `claude` wrapper of both builds has an opt-in launcher step,
`nix/frozen-flags.sh`, and both builds install `ccpatch-flags`. The README
documents the behaviour. Design decisions, from the user on 2026-12-14:
`DISABLE_TELEMETRY`, opt-in through `CCPATCH_FROZEN_FLAGS_FILE` (or the
Home Manager option `programs.ccpatch.frozenFlags`), and a manual refresh
command with an age warning.

Findings from the implementation, on stock 2.1.346:

- `claude -p ""` without the variables fetches the flags and exits 1 before a
  model request. `ccpatch-flags refresh` uses it.
- The client does not save a fetch that equals the cache
  (`syncRemoteEvalToDisk` in 2.1.337). So `cachedGrowthBookFeaturesAt` shows
  when the snapshot changed, not when a process last fetched. A fetch that
  only differs by an unserved key, such as `tengu_bg_low_mem_mb`, can keep the
  key. A release that ignores the disk-cache variable would then leave the
  cache unchanged and still not use it.
- For that reason the wrapper does not trust the cache contents. On the first
  start of each release it runs a probe twice in a throwaway config dir, with
  the probe flag `tengu_kairos_push_notifications` true and false in the cache,
  and checks the `PushNotification` tool in the `-p` init message. Only a
  client that reads the cache follows both values. The model endpoint is a
  closed port, so the probe sends no request. The probe passed on stock
  2.1.301, 2.1.337 and 2.1.346.
- To detect a process that ran without the variables, the wrapper checks at
  each start that the cache still has the override values.

Background test on stock 2.1.346, through the wrapper, with a throwaway config
dir and two `--bg` dispatches:

- With `tengu_bg_low_mem_mb: 1000000` the daemon logged
  `bg: low memory (10364MB free) — retiring settled workers before spawning …`
  and started no spare sessions.
- With `0` it logged no low-memory line and started spare sessions.
- The daemon, the PTY hosts, the spare sessions and the workers all had
  `DISABLE_TELEMETRY=1` and the disk-cache variable in `/proc/<pid>/environ`.
  `cachedGrowthBookFeaturesAt` did not change.

A transient daemon stops only with `claude daemon stop --any`.

## Patch sets

### Background agents

**`agents-view-handoff`: nothing to move.** From 2.1.288 the patch only checks
that upstream forwards the session's configuration. It does not change the
source. A stock 2.1.346 session dispatched from the agents view received these
in `respawnFlags`:

- `--add-dir`;
- `--strict-mcp-config`;
- `--settings`;
- `--plugin-dir`;
- `--mcp-config`.

The `env` of the `--settings` file reached the worker. The channel options are
not forwarded; see
[`dev-channel-inheritance`](#dev-channel-inheritance).

**`background-provider-environment`: full, after the provider move.** The patch
carries ccpatch's own variables into background jobs: the proxy URL and token,
the provider tokens, and `CLAUDE_CODE_OAUTH_TOKEN_<n>`.

Stock forwards an allowlist for each dispatch. The allowlist has the model
variables (`ANTHROPIC_MODEL`, `ANTHROPIC_DEFAULT_*_MODEL`,
`ANTHROPIC_CUSTOM_MODEL_OPTION` and others). All other variables come from the
client that started the daemon.

In a test with a warm daemon, a second client's `CLAUDE_CODE_OAUTH_TOKEN_2` was
missing in its job. Its other variables had the first client's values.

Stock refuses a `--bg` dispatch from a shell with a different
`ANTHROPIC_BASE_URL`. The error message tells the user to put the gateway
variables in the settings `env` block. This is upstream's supported path.

With the [gateway](#providers), the client needs no provider variables:

1. The settings `env` block sets `ANTHROPIC_BASE_URL` to the proxy.
2. A `customHeadersHelper` reads the existing proxy token file. Each request
   gets the current token, and no secret goes in `settings.json`.
3. The proxy holds all provider credentials.

Background jobs then route the same way as foreground sessions.

What is lost: provider configuration for each shell. All sessions of one config
directory share the settings.

Two other mechanisms were tested:

- `CLAUDE_CODE_PROCESS_WRAPPER` reaches the daemon and the spare sessions, but
  each value is fixed when the spare session starts.
- A `claude` wrapper on `PATH` does not reach the daemon.

### Channels

**`channels-enabled`: full where the user controls the managed settings.** The
patch removes two gates.

The first gate is `channelsEnabled`. For a session with an API key,
`ANTHROPIC_AUTH_TOKEN` or `apiKeyHelper`, any managed settings without
`channelsEnabled: true` block channels. This bug is still in stock 2.1.346; it
was tested under a fake `/etc`. Each of these fixes it:

- `"channelsEnabled": true` in the managed file;
- a drop-in `managed-settings.d/50-channels.json` with that key.

`--settings` does not fix it. A claude.ai login on Pro, Max or Ultra has no
such gate. On Team or Enterprise, only the organization's admin toggle helps.

The second gate is the flag `tengu_harbor` (default `false`). Today the server
sends `true`, even to a configuration with no login, so this half of the patch
has no effect. If the server value changes, the frozen flag cache keeps
channels on. A test with a frozen `false` value showed that background workers
read the frozen value.

Before you deploy a managed file on a machine that has none, check its side
effects. A debug log line suggests that managed settings seat a built-in
security plugin.

**`dev-channel-inheritance`: full only with a different transport.** Both gaps
are in stock 2.1.346:

- A `--bg` worker gets `--dangerously-load-development-channels`, then skips
  the entry: "not in --channels list". The flag is also left out of the saved
  respawn flags.
- A new session dispatched from the agents view gets only `--agent` and
  `--permission-mode`. It loses `--channels` too.

No setting, environment variable, wrapper or mod hook changes the dispatch
arguments.

There are two options:

- **Mod transport (full).** The messaging plugin adds a hooks module. In
  `session.start` the module starts its relay. It sends each message with
  `$.prompt.submit`; with `wait: false` (2.1.333+) the message enters a running
  turn. A test mod reached the model in the interactive session, in a session
  moved to the background, and in a session dispatched from the agents view.
  The test used no channels, managed settings or flags.
  - Messages arrive as plugin prompts, not as `<channel>` events.
  - There is no permission relay.
  - The mod must not act in the agents-view host session. There it dispatched
    an extra session.
  - This work belongs to the messaging plugin, not to ccpatch.
- **Approved plugin channel (partial).** Launch with
  `--channels plugin:<name>@<marketplace>`. Approve the plugin in managed
  `allowedChannelPlugins` together with `channelsEnabled: true`.
  - This covers `--bg` sessions, resumed sessions and sessions moved to the
    background.
  - It does not cover new sessions dispatched from the agents view.
  - `allowedChannelPlugins` replaces Anthropic's default list, so other channel
    plugins must be listed again.

### Thinking display

Stock 2.1.346 requests thinking as follows:

| Mode                         | Default   | `showThinkingSummaries: true` | `--thinking-display summarized` |
| ---------------------------- | --------- | ----------------------------- | ------------------------------- |
| interactive                  | `updates` | `summarized`                  | `summarized`                    |
| `-p` text or json            | `omitted` | `omitted`                     | `summarized`                    |
| `-p` stream-json `--verbose` | `updates` | `summarized`                  | `summarized`                    |

`updates` uses the beta `thinking-display-updates-2026-08-18`. In 2.1.337, an
explicit `--thinking-display` also stops synchronous subagents from being forced
to `omitted`.

On stock, thinking renders as a collapsed "Thought for Ns" row. It shows in
full only with `verbose`, and it never streams live.

**`thinking-summaries-noninteractive`: full.** Interactive sessions and `-p`
stream-json with `--verbose` honour `showThinkingSummaries`. For `-p` text and
json, the `claude` wrapper adds `--thinking-display summarized` when `-p` or
`--print` is present and the caller gave no `--thinking-display`.

The risk: the flag is hidden and can change without a changelog entry.

Rejected mechanisms:

- `CLAUDE_CODE_EXTRA_BODY` replaces the whole `thinking` object. In a test it
  turned thinking on when the user had turned it off.
- A mod cannot change the request body.

If first-party traffic later goes through the gateway, the proxy can change
`display` to `summarized`. The API documentation says that a change of
`display` between turns is supported.

**`thinking-expanded`: close.** A mod `ui.render` hook on `ToolGroup` returns
the props with `isExpanded: true`. Each thinking block then renders in full in
the main view, without `verbose`. This was tested with and without a tool call.

The difference: the tool calls of the group also show as one row each. Their
output stays truncated.

With no code, `verbose: true` is a fallback. It also shows full tool output
and token counts.

**`streaming-thinking`: partial.** A `turn.step` hook receives
`{kind: 'thinking', text}` chunks while the block streams. The mod collects
them and draws them in a band above the prompt. The band clears when the step
ends. The differences:

- The band is above the prompt, not in the message list.
- The band height has a limit, so long thinking shows only its end.
- The text is raw, not formatted by the transcript renderer.

The patch is still necessary on the pin for the inline view.

### Session-only `/model`

**`model-session-only`: full behaviour, with stock UI text.** On stock
2.1.346:

- The picker has `s` ("use this session only").
- Enter and a typed `/model <name>` write `model` to `settings.json`.

Two mechanisms failed:

- A `keybindings.json` entry that maps Enter to `modelPicker:thisSessionOnly`.
  Enter still saves.
- A `config.set` hook that denies the write. The deny also blocks the switch,
  because one gated writer does both.

What works is a `config.set` hook that calls `next(e)` and then writes the old
value back to `settings.json`. The test covered a typed `/model haiku` and
picker Enter:

- The session switched, and later requests used the new model, also after the
  settings reload.
- `settings.json` kept the old value.
- A new session started on the saved default.

The differences from the patch:

- The picker still says "enter to save".
- The result line still says "saved as your default", which is false.

An implementation must restore only the `model` key, and the effort key if the
same write changes it. It must not restore the whole file.

### Retraction archive

**`retraction-archive`: partial, through a mod; not tested on a real
retraction.** These retraction paths are still in 2.1.346:

- the armed refusal fallback (`model_refusal_fallback` with
  `retractedMessageUuids`);
- abandoned streaming attempts with tool calls;
- the retry after a malformed tool use.

Stock removes a row by rewriting the transcript in place. It truncates and
rewrites the tail, or it rewrites the whole file. It appends no record.

With the mock, stock kept the text in these cases:

- a stream error after text;
- a stream error after thinking only;
- a refusal without an armed fallback.

The mock could not arm the retracting fallback.

The best mechanism is a mod:

1. A `session.append` hook copies each persisted row: its uuid and its full
   content.
2. At `turn.complete` and `session.end`, the mod compares the copies with the
   transcript file. A missing uuid is a retracted row.
3. The mod writes the archive as a named system row with
   `$.session.append({name, data})`. Stock loads such rows and never sends them
   to the model.

The capture and the comparison were tested on normal turns. The rows of the
`queue` door must be ignored.

The differences from the patch:

- Rows that are only displayed and never persisted (`displayOnly`) are lost.
- The placement metadata is only approximate, from the order of appends.
- The mod sees a removal only at the end of the turn.
- The mod must ignore rows that compaction removes.

Other mechanisms are weaker:

- An inotify sidecar races with in-place rewrites.
- Stop and PostToolUse snapshots miss removals inside a turn.
- A proxy archive gets all model output, but it has no transcript uuids and no
  tool results. It also needs the gateway.

**Result, 2026-12-22: built as a mod in `plugin/`, tested on a real
retraction.** A mock reply with `stop_reason: "tool_use"` and no `tool_use`
block makes stock 2.1.337, 2.1.346 and 2.1.354 retry the request. Stock then
removes the attempt's assistant rows from the main transcript, and appends a
meta user row with `retractedMessageUuids`. This needs no account and no flag.
Other findings from these runs:

- Interactive sessions remove the rows from the file only after the
  `turn.complete` hooks return. The mod checks at the turn end and again one
  second later, and it watches a row until two checks found it.
- A subagent's transcript keeps its retracted rows. Only the main transcript
  loses them.
- `/compact` removes no rows from the file.
- The retry's meta row comes in by the `note` door, with the origin `engine`.
- A named system row with an empty `content` is not drawn. A row with text
  shows its first line, dim, and all of its text in the transcript view.
- A `-p` run stores a plugin's system row only when a later row follows it.
  The mod also writes one file per retracted row, which has no such loss.
- A plugin can hook an event without a matcher only once. The mods share one
  `turn.complete` hook.
- `displayOnly` tombstones change only the screen. They remove nothing from the
  file, so the mod has nothing to keep for them.

README.md lists what the mod keeps and the differences from the patch set.

### Providers

**`multi-provider-sdk`: partial (most of it), with the proxy as the gateway.**
In this design the proxy is at `ANTHROPIC_BASE_URL` for all traffic:

- **Pass-through.** Requests for unprefixed models, and all paths other than
  `/v1/messages`, go unchanged to `api.anthropic.com`. This includes the
  headers, `safeguards` and the streamed `safeguard_results`.
- **`openai:`** goes to the existing Codex conversion, without the prefix.
- **`moonshot:`, `zai:` and `minimax:`** go to each provider's
  Anthropic-compatible endpoint. The request fixups move from `patches.py`
  into the proxy.
- **`anthropicN:`** goes to `api.anthropic.com` with
  `CLAUDE_CODE_OAUTH_TOKEN_N`. The proxy removes the primary account's
  metadata (`metadata.user_id`).
- **`/v1/messages/count_tokens`** uses the same routing.

A generator writes the user settings from the catalog. These settings were
tested on stock:

- `modelPicker` rows, with `behavesAs` where a capability match exists;
- `modelSettings.<id>.autoCompactWindow`;
- a pinned `ANTHROPIC_DEFAULT_HAIKU_MODEL`, so that title requests and other
  small requests stay on Claude;
- agent definitions for subagents on provider models.

What is lost or different:

- The `model` parameter of the Agent tool is the enum `sonnet`, `opus`,
  `haiku`, `fable`. A model cannot pick a provider model there. Agent
  definitions with `model: openai:…` work.
- Provider models get a default price. `modelPricing` works only from a
  root-owned managed file, and it has no long-context tiers.
- No row is hidden when the proxy is down. A request then fails.
- The system prompt names the raw model ID, and attribution says "Claude
  Code". The proxy can rewrite both.
- All Claude traffic depends on the proxy, and the
  [gateway costs](#gateway-anthropic_base_url-with-the-subscription-login)
  apply.

**Numbered Anthropic accounts: full for inference.** Stock already maps
`anthropic1:claude-fable-5-1` to `claude-fable-5-1`, with list pricing and the
correct limits. Only the token swap is necessary. `/login`, `/usage` and the
account display continue to describe the primary account, as on the pin.

### `auto-mode-local-fallback`

**Full in gateway mode, natively.** When `ANTHROPIC_BASE_URL` is not an
Anthropic host, stock selects the role `arbiterWithLocalFallback`. On 2.1.346,
a mock `tool_use` with no `safeguard_results` made the client send its own
classifier requests to `claude-sonnet-5`. The documentation (permission modes,
"Server-side classifier review") agrees.

The conditions:

- The proxy passes `safeguards` and `safeguard_results` through for Claude
  models.
- The proxy forwards the classifier requests.

The documentation says that after the first fallback, `/status` shows the auto
mode server as disabled for the session. So Claude turns may also use the
local classifier, and this counts toward usage.

### `compact-session-tool`

**Near-full through a mod.** The mod works as follows:

1. `$.tool.register` adds `compact_session`.
2. The tool call sets a pending flag.
3. A `turn.complete` hook calls `$.session.compact()` for the main agent.

On the stock TUI the compaction ran after the turn, with the mod's
instructions.

The differences from the patch:

- The tool name is `mcp__<plugin>__compact_session`. A `tool.call` hook that
  answers the call runs before the permission check, so the tool needs no
  permission rule.
- Compaction runs after the turn, not between requests inside it.
  `$.prompt.submit` can continue the work after compaction.
- In `-p` the process exits before the compaction.

Hooks, channels and `--autocompact` cannot start a compaction.

### `background-low-memory-threshold`

**Partial.** `tengu_bg_low_mem_mb` is still in 2.1.346. No setting or
environment variable has replaced it. The server does not send it, so the
default of 1024 MB applies.

A frozen flag cache with the value `0`, or a number of MB, has the same effect
as `CC_BG_LOW_MEM_MB`. The cost is a frozen cache for all flags.

Built and tested against the daemon; see
[the launcher](#frozen-flag-cache-launcher-built).

### `catppuccin-syntax-scopes`

**Partial, configuration only.** The dark syntax colours are a fixed table.
Custom themes (`{name, base, overrides}`) change only the UI colour keys.
2.1.339 to 2.1.346 add no syntax colour keys.

The `dark-ansi` theme maps syntax scopes to ANSI palette indices. A terminal
with a Catppuccin palette then shows Catppuccin colours, with fewer distinct
scopes than the patch.

A custom theme with an ANSI base may keep the truecolour UI. This is not
tested.

## Candidate work

Each item is a separate unit of work. Each needs a decision before
implementation.

| #   | Work                                                                                                                                                                                  | Covers                                       | Size              | Depends on                                        |
| --- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------- | ----------------- | ------------------------------------------------- |
| 1   | ccpatch mods plugin: `model-session-only`, `thinking-expanded`, `streaming-thinking`, `compact_session`; loaded by the Nix wrapper and Home Manager through `CLAUDE_CODE_PLUGIN_DIRS` | 3 P1 and 1 P2                                | Small to moderate | —                                                 |
| 2   | Retraction archive mod                                                                                                                                                                | P1                                           | Moderate          | A real retraction to test against                 |
| 3   | `claude` wrapper adds `--thinking-display summarized` to `-p`                                                                                                                         | P1                                           | Small             | —                                                 |
| 4   | `channelsEnabled` managed drop-in: a NixOS or nix-darwin option, or documentation                                                                                                     | P1                                           | Small             | Root                                              |
| 5   | Mod transport in the messaging plugin                                                                                                                                                 | P1                                           | Moderate          | Outside ccpatch                                   |
| 6   | Proxy gateway mode: pass-through, prefix routing, numbered accounts, settings generator, `customHeadersHelper`                                                                        | P2, and P1 `background-provider-environment` | Large             | Open checks below                                 |
| 7   | Frozen flag cache launcher                                                                                                                                                            | P3 low memory; a fallback for `tengu_harbor` | Small             | Accept that telemetry is off and flags are frozen |
| 8   | Catppuccin through `dark-ansi`: documentation only                                                                                                                                    | P3                                           | Trivial           | —                                                 |

Items 1 and 2 also run on the 2.1.337 pin. There they could replace patch sets
and reduce the maintenance of patch anchors. This needs a check that the
2.1.337 mod API has the same hooks.

Item 6 changes how all first-party traffic flows. Until the open checks pass,
it should be an option, off by default.

## Decisions

On 2026-12-14 the user split the work by the capability or compromise that
each part needs. Each line is a separate unit of work:

- **Mods, no compromise:** item 1.
- **Mods, partial:** item 2, after item 1 exists. It must be tested against a
  real retraction.
- **Hidden CLI flag:** item 3.
- **Managed settings:** item 4, and the other managed keys (`allowedChannelPlugins`,
  `modelPricing`). Managed settings are not possible in all environments, so
  this must be optional and must not be a requirement of other work.
- **Gateway:** item 6 as a prototype. A gateway for all traffic is probably not
  viable. Prototype the parts that it unlocks, and record which of them can
  work without it.
- **Frozen flag cache:** item 7, built so that it can be tried. It is used only
  if OpenTelemetry export (`CLAUDE_CODE_ENABLE_TELEMETRY` and the `OTEL_*`
  variables) still works while `DISABLE_TELEMETRY` is set. It does; the
  launcher is built (see
  [OpenTelemetry with the frozen cache](#opentelemetry-with-the-frozen-cache)).
- **Messaging plugin:** item 5 is research in that plugin's repository. An
  approved plugin channel is worth a look too, though it does not cover
  sessions dispatched from the agents view.

Item 8 is not planned.

## Open checks with real credentials

- Do the served model catalog and `modelPicker` rows work under a real claude.ai
  login in gateway mode?
- What does `_CLAUDE_CODE_ASSUME_FIRST_PARTY_BASE_URL=1` change for Remote
  Control, the policy fetch and the auto mode role?
- Does server-side auto mode review work through a pass-through proxy?
- Does a root-owned `modelPricing` work?
- Do the retraction mod and a live retraction (an armed refusal fallback or a
  malformed tool use) work together? Yes, for a malformed tool use, which needs
  no real credentials: see [Retraction archive](#retraction-archive).
- Do the thinking mods work in fullscreen mode, after a resume, and in subagent
  rows?

## Results

Item 1 is the plugin in `plugin/`, loaded by the `claude-code-stock` wrapper.
The README documents it. The mod API of 2.1.337 has the hooks that the plugin
uses. The plugin tests and host runs passed on stock 2.1.337, 2.1.346 and
2.1.347.

On the pin, the mods could replace two patch sets with a small loss of user
interface: `model-session-only` (stock picker text) and `thinking-expanded`
(tool groups unfold too). They would lose behaviour if they replaced
`streaming-thinking` (no inline view) and `compact-session-tool` (compaction
after the turn, an extra turn to continue, no tool in `-p`). No patch set was
removed.
