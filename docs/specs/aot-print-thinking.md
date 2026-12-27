# Print thinking on the stock build

The reference is the 2.1.337 `thinking-summaries-noninteractive` patch and
its default and subagent tests. The [display table](../../README.md#thinking-summaries-in--p-runs)
describes the resulting requests. In 2.1.358 a hook that edits the HTTP
body can request a summary while the saved assistant row still says
`thinkingDisplay: "omitted"`. Selecting the display before the request also
keeps the transcript and the engine's stream handling in agreement.

## Updating the patch

Nix checks the upstream archive hash. [The patch](../../nix/thinking_display.py)
also checks the code around three file offsets before writing a second image.
Darwin signs the changed image ad hoc. The extra copy costs about one
executable per memory threshold variant and keeps the wrapper opt-out independent of
plugins. Use `CCPATCH_THINKING_SUMMARIES=0` for a fresh run to compare.

On drift, compare the unmodified release against the wrapper tests first.
If a change is still needed, disassemble the AOT code for each platform.
The seven-byte comparison with `omitted` packs two overlapping four-byte
loads into the immediate `0x6465747474696d6f` (x64 movabs, arm64 movz/movk).
Two uses locate the caller and the synchronous subagent filter.

1. Follow the caller's display selection call before that comparison.
   The helper returns an explicit value first. Redirect the noninteractive
   gate to the same effective setting read as interactive mode. It returns
   summarized or undefined.
2. When the helper returns undefined, take the caller's existing fallback
   for a missing display. Find its target via the earlier branch for disabled
   thinking. Verify that it reads the same frame slots and only sets omitted
   for noninteractive text or quiet JSON. Otherwise it leaves the upstream
   default alone. On x64 the longer jump fits by passing the result directly
   to the write instead of reloading it.
3. The local agent filter returns the input for explicit choices or an
   omitted display. Keep any defined display here. At this point automatic
   updates still have an undefined display, so the normal synchronous
   omission applies. Leave remote worker policy and asynchronous exceptions
   alone.

Review the branch destinations, registers and frame layout before changing
the offsets and fingerprints. No call is added or moved. Recheck all four
output digests before signing and repeat the host checks on each target.
A matching digest verifies the transformation only.

## Checks

Extract the pinned inputs into an ignored directory on any host.

```sh
mkdir -p build/stock-inputs
for system in aarch64-linux x86_64-linux aarch64-darwin x86_64-darwin; do
  platform=$(jq -r --arg s "$system" '.stock.sources[$s].platform' upstream.json)
  archive=$(nix build --no-link --print-out-paths ".#packages.$system.claude-code-stock.src")
  tar -xOf "$archive" package/claude > "build/stock-inputs/$platform"
done
CCPATCH_STOCK_BINARIES="$PWD/build/stock-inputs" \
  uv run pytest tests/ccpatch/test_thinking_display.py -k replay
```

On each native host run the real wrapper against the loopback fixture.

```sh
nix build .#claude-code-stock -o result-stock
CCPATCH_STOCK_CLAUDE="$PWD/result-stock/bin/claude" \
  uv run pytest tests/ccpatch/test_thinking_display.py
```

The fixture returns signed-looking synthetic thinking blocks with empty text
for omitted thinking. Tests check the requests, output format, assistant
records and synchronous child transcripts. They cover redirected stdout,
grouped short options, source restrictions, file and inline settings,
explicit flags, and the independent wrapper and mod switches. No account
or live API is involved.
