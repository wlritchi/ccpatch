# How much of ccpatch can move to an AOT release?

Research result, 2026-12-22. Keep the patched build on 2.1.337. The stock
build can carry more of the suite than the [first native
spike](aot-native-patching.md) showed, but there is no demonstrated way to
carry the whole suite forward.

Two experiments change the estimate.

- **Syntax colours.** An edit of 80 instructions gives the dark syntax map all
  24 Catppuccin entries on Linux arm64. It reuses allocations and calls.
- **Provider routing.** A stock mod can send selected model requests to a
  second server, leaving ordinary requests on their original route. It sees
  the assembled request and preserves streaming, including a tool round trip.
  A routing failure can send the prompt to the wrong server.

The original experiments below were separate from the shipped packages.
The syntax changes are now available in a separate package. The provider
result is worth testing before committing to a [gateway for all
traffic](aot-extension-points.md#providers).

## AOT migration inventory

As of 2026-12-25, **13 patch sets with 42 declared Patch objects** remain in
scope. Subspace delivers messages through its own mod, which makes it easier
to see what the agent received. That covers the use case for
[`channels-enabled` and `dev-channel-inheritance`](aot-extension-points.md#channels).
Their six patches stay in the 2.1.337 build.

The full 2.1.337 build still selects 15 sets with 48 declared Patch objects.
This count includes one verification and excludes custom transforms. In
particular, the archive has zero declared patches and its own apply method.
The SDK set does extra work after its 18 substitutions.

The earlier spike used 2.1.301. That version now selects 89 objects. The 46
in `background-provider-environment` stop at 2.1.337, which introduces five
in [background-held-credentials](background-held-credentials.md). Count after
the same version check as `ccpatch.cli._patch_source`. Calling
`default_patch_sets` alone still lists the retired set.

```sh
uv run python - <<'PY'
import json
from pathlib import Path
from ccpatch.patches import default_patch_sets, parse_version

version = parse_version(json.loads(Path("upstream.json").read_text())["version"])
covered_by_subspace = {"channels-enabled", "dev-channel-inheritance"}
sets = [
    s for s in default_patch_sets(version)
    if s.applies_to(version) and s.name not in covered_by_subspace
]
for s in sets:
    print(s.name, len(s.patches))
print(len(sets), sum(len(s.patches) for s in sets))
PY
```

The table tracks the 2.1.358 workstation build as of 2026-12-27. The counts
describe the earlier JavaScript implementation. See the [host checks](../../README.md#development-and-validation)
for the remaining platform coverage.

| Set                                 | Count | Best evidence and remaining gap                                                                                                                                            |
| ----------------------------------- | ----: | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `thinking-expanded`                 |     3 | Native patch for [completed thinking](#completed-thinking).                                                                                                                |
| `agents-view-handoff`               |     1 | Upstream already forwards the configuration. Verification only.                                                                                                            |
| `multi-provider-sdk`                |    18 | Selective routing worked with a mock. Model catalog, pricing, limits, attribution, token counts, side requests and provider-specific conversions remain separate concerns. |
| `catppuccin-syntax-scopes`          |     1 | [Opt-in AOT package](aot-catppuccin.md) with 24 dark syntax scopes.                                                                                                        |
| `thinking-summaries-noninteractive` |     2 | Shipped [native print defaults](aot-print-thinking.md) use upstream settings and preserve explicit choices and local synchronous agent summaries.                          |
| `compact-session-tool`              |     3 | [Mod](../../README.md#compact_session-tool) triggers the in-turn check after the tool batch, including in print mode. Requires auto-compaction.                            |
| `streaming-thinking`                |     4 | [Mod](../../README.md#thinking-display) shows inline Markdown for the active conversation or subagent. Long streams use pages.                                             |
| `model-session-only`                |     2 | Native patch for both commands, the picker and config. See [host checks](../../README.md#session-only-model).                                                              |
| `retraction-archive`                |     0 | The [mod](../../README.md#retraction-archive) observes live evictions and local records. A live-only row lacks private native metadata.                                    |
| `auto-mode-local-fallback`          |     1 | [Native fallback](auto-mode-local-fallback.md) tested on 2.1.358. Stock respects a disabled rollout switch.                                                                |
| `background-low-memory-threshold`   |     1 | [Native variants](aot-low-memory.md) follow the daemon's environment on launch.                                                                                            |
| `worktree-nested-git-text`          |     1 | [Mod with a shell parser](../../README.md#nested-shell-text-in-worktree-sessions) for worktree sessions.                                                                   |
| `background-held-credentials`       |     5 | The new set changes dispatch, daemon state and worker startup. Routing a request does not establish equivalent refresh, isolation or worker inheritance.                   |

## Completed thinking

The stock build now runs [aot_thinking.py](../../src/ccpatch/aot_thinking.py).
The mod API on 2.1.358 exposes calls and one expansion switch on `ToolGroup`.
It does not expose the thinking in the group. Setting that switch also opens
groups with no thinking.

The native patch implements the three changes in `thinking_expanded`.
It takes the existing undefined branch around the inline summary extractor
in the grouping loop. Tool classification and the following memory-save
check still run. In the ordinary thinking renderer it skips the early null
return and passes true for transcript mode and verbosity to that child
alone. Narration, redacted thinking, the transcript toggle and tool
rendering keep their own paths. No calls or data move.

To relocate the sites, start at the group loop's null test before the
assistant and thinking comparisons. On arm64 the first eight characters
are immediate values, on x64 they are RIP-relative loads. Check that
the target sets JS undefined (10) before the next null test. In the
renderer, look after the narration return for the two tests guarding a
null return and the memo slots for margin, transcript mode, block and
verbosity (56 through 59 in 2.1.358). Trace the two flags from those
tests into the child props, separate from the memo writes.

For structural checks, put the four pristine `package/claude` files under
their platform names (`linux-arm64`, `linux-x64`, `darwin-arm64`, `darwin-x64`)
in one directory. The test checks the byte changes and simulates renderer
drift. Run the host check with tmux installed on each target.

```sh
CCPATCH_THINKING_INPUTS=/path/to/binaries uv run pytest tests/ccpatch/test_aot_thinking.py
nix build .#claude-code-stock -o result-stock
CCPATCH_STOCK_CLAUDE="$PWD/result-stock/bin/claude" uv run pytest tests/ccpatch/test_completed_thinking.py
```

With patched 2.1.337 and stock flavor 2.1.358 on Linux arm64 the mock stream
shows the leading thought, one four-file count, then the thoughts from
inside and after that group. The following two pairs each keep one count.
Ctrl+O shows the eight individual reads and each thought once, and closing
it restores the counts. The same stream in `-p` prints just the final answer.

## Where new logic can run

The earlier session's stock 2.1.354 arm64 probe reached `session.start`.
The event was frozen. The mod context had no ambient Node or Bun globals,
and the built-in prototypes it checked were read-only. The shared-object
assumption behind the proposed native-to-mod callback was unsupported.
Changing a property name at an existing read would still require a suitable
object, a callback visible to that reader and the right calling convention.
No such general callback was demonstrated.

There is a working boundary for specific operations. A registered hook
receives data and can pass a changed copy to the engine where the event
allows it. The 2.1.354 bundled declarations describe `TurnStepInput` as
offering model and effort changes. The assembled HTTP body is available
later. Conversely, calling `$.session.compact({})` at `turn.step` on both
releases rejected the call because a turn was running. This explains why the
plugin schedules compaction after the turn.

The palette below also shows why counting calls in the replacement source
can overestimate the native work. Existing calls can sometimes be reused.
Adding a new call at an arbitrary point would still need the runtime's
[frame and exception metadata](aot-native-patching.md#answers).

## Selective routing on stock

Tested the unmodified Linux arm64 executables from 2.1.346 and 2.1.354. Each
print-mode run used a fresh home and config, a fake key, nonessential traffic
disabled, and two loopback Messages API mocks on different ports. The first
was the configured base URL. The second understood the same streaming format.
There was no real provider, subscription, or ccpatch proxy in this test.

The probe registered `http.fetch` in a temporary plugin. It selected engine
requests to the first mock's Messages path whose JSON model was
`openai:fixture`. It passed a copy to `next` with the second mock's origin,
the model `fixture`, and fresh content-type and API version headers. It
returned the result of `next` unchanged. Ordinary requests called `next(e)`.
The client warned about the unknown model but accepted it.

| Test                                                       | Observed on both releases                                                                                                                                                               |
| ---------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Default model                                              | First mock received the request with the fake key.                                                                                                                                      |
| Selected model                                             | Second mock received the system prompt, 12 tool definitions and the changed model, with neither API key nor Authorization header. The hook saw HTTP 200 and `isStreaming`.              |
| Tool round trip                                            | The second mock streamed a Read request for a temporary text file. It received the fixture contents in the next request and streamed the final answer. The CLI printed it and exited 0. |
| Exception before forwarding                                | Without a catch handler the engine sent the original request, including `openai:fixture`, to the first mock. The CLI exited 0.                                                          |
| Same exception with the hook's `.catch` returning a denial | Neither mock received the request. The CLI reported the denial and exited 1.                                                                                                            |

**A hook alone cannot guarantee routing.** A catch handler covered the
exception in this test. It cannot run if the plugin never loads. The bundled
2.1.354 `http.fetch` declaration also says that only the organization's own
mods see engine requests where its guard loads. Before using a provider
prefix for real prompts, establish what prevents a misdelivery in both
cases. Test retries, token counting, side requests, proxy authentication,
the actual provider response stream and background workers separately.
A local base URL and a fake API key give no evidence about subscription
traffic or signed requests.

## Replaying the native palette experiment

Use the unmodified `package/claude` from either Linux arm64 npm package.
The [replay script](../experiments/aot_palette.py) checks the entire input
and output against the host runs and creates a new file exclusively. It
does not run the file. Its offsets describe only the two measured fixtures.

```sh
uv run python docs/experiments/aot_palette.py path/to/package/claude ./claude-palette
```

For discovery, the scope keys were absent from the placed constants the
flag spike used. The remaining string cells point to string headers. Resolve
the header index from the low 24 bits of the cell word for these keys and
read the length and character address from the Linux header. The load of
`title.class.inherited` led to a run of all 24 scope keys in the order of
`_SYNTAX_DARK_MAP`. The key loads moved together between image formats 5
and 6. In 2.1.354 the stock keyword and comment colours had changed, so
looking for the first 2.1.337 RGB triple would have missed the map.

On both arm64 builds there are 19 fresh colours and five references to
the default foreground. Recolouring that foreground would also affect
unhighlighted text, and the five keys need three distinct colours.

1. Keep all 24 key cells, changing their insertion order. Give four slots
   to `attribute`, `type`, `title.class` and `title.class.inherited` and
   three to `variable`, `property` and `subst`. Give the remaining keys
   individual colours.
2. At the first insertion in each group, use the register that held the
   shared foreground to retain the newly allocated colour. The following
   shared insertions already read that register. No call moves.
3. Three allocations used the same 255 for blue and alpha. Two paired stores
   fit four independent components into the same six instructions. All other
   fresh colours take three changed integer immediates.

Decoding the result of each replay recovered the 24 expected scope names,
RGB triples and opaque alpha values. Both files changed at 80 four-byte
instruction positions and kept their length.
The changed insertion order could matter to a consumer that
iterates the map. The x64 2.1.354 initializer has the same keys but loads
colour components relative to the instruction pointer. Only the arm64
experiment was implemented. Darwin, collection under stress and future
compiler layouts remain untested.

### What the terminal showed

A temporary `AbovePrompt` hook rendered a TypeScript `Code` element and a
`Code` element with `format="diff"` in a dark, truecolour pseudo-terminal.
A local mock returned a fenced Python block in the same run. Compare stock
and replay using this source.

```ts
class Foo extends Bar {
  x = 123;
} // hello
function show(msg) {
  return "xyz" + this.x;
}
```

| Token           | Stock 2.1.346 | Stock 2.1.354 | Both replays |
| --------------- | ------------- | ------------- | ------------ |
| `return`        | 249,38,114    | 250,70,135    | 198,160,246  |
| `Foo` and `Bar` | 166,226,46    | 166,226,46    | 238,212,159  |
| `this`          | default       | default       | 237,135,150  |
| `x` in `this.x` | default       | default       | 202,211,245  |
| `// hello`      | 117,113,94    | 153,149,128   | 110,115,141  |

The context comment and added `let` in the diff also changed. Plain diff
foreground stayed 248,248,242. Markdown's `def` stayed ANSI bright blue.
The sample exercises a subset of the 24 entries. It does not establish
the colours of every token in every renderer.
