# Catppuccin on AOT

`claude-code-catppuccin` builds the stock release from `upstream.json` with
the stock wrapper and mods. The stock and default outputs keep their previous
behaviour. For build and rollback instructions see the
[README](../../README.md#catppuccin-on-aot).

## What changes

The [patcher](../../src/ccpatch/aot_palette.py) uses the same 24 RGB values as
the JavaScript patch. This affects the dark syntax map used by Code and diffs.
A derived map that overrides a colour still wins. For example, an added
number in the test diff keeps its upstream highlight. Markdown's fenced
Python uses a separate ANSI renderer.

The [earlier experiment](aot-native-logic.md#replaying-the-native-palette-experiment)
used two fixed Linux arm64 specimens. This implementation finds the unique
map initializer in the Bun v6 code range. It resolves each string cell through
the image's string headers (linked pointers on ELF, packed text offsets on
Mach-O), checks the string stubs, allocation and insertion calls, colour
loads and stores, five foreground aliases and the final map store. A mismatch
stops the build before writing an output. Review the instruction sequence
and run the tests below when the image format or compiler changes.

The compiler emits 19 new colour objects. Five scopes reuse the foreground,
but those scopes need three different colours. The patch reorders insertions
to group scopes sharing gold and text, and gives `variable.language` its own
allocation. The foreground register (`x21` or `r15`) holds each group's new
object across the existing calls. This changes iteration order and object
sharing. The keys, lookup results and opacity are checked independently.
The original foreground object, shared constant pool, other maps, call sites
and file layout stay intact.

On arm64 the patch changes integer immediates. When blue and alpha share a
load, two paired stores make room for separate values. On amd64 it keeps
the first tagged integer load, then sets the low byte for each component
before storing it. Only the initializer changes before signing. On Darwin
the build replaces the upstream signature with an ad-hoc one, preserving
the identifier, entitlements and flags. This changes the code identity
and may cause new OS permission prompts.

## Verification on update

Run the following from the repository root with Nix, jq and uv. Each download
is checked against the pinned SHA-512. The test executes the patched map
instructions in Unicorn, stubbing the allocator, string loader and insertion
calls. It checks all 24 names and tagged RGBA values, exact byte preservation
outside the initializer, and rejection of a changed key, a changed end or a
duplicate match. It works across architectures and does not launch Claude.

```sh
set -eu
mkdir -p build/palette
version=$(jq -r .stock.version upstream.json)
for system in aarch64-linux x86_64-linux aarch64-darwin x86_64-darwin; do
  platform=$(jq -r --arg s "$system" '.stock.sources[$s].platform' upstream.json)
  hash=$(jq -r --arg s "$system" '.stock.sources[$s].hash' upstream.json)
  name="claude-code-$platform"
  url="https://registry.npmjs.org/@anthropic-ai/$name/-/$name-$version.tgz"
  file=$(nix store prefetch-file --json --hash-type sha512 --expected-hash "$hash" "$url" | jq -er .storePath)
  tar -xOf "$file" package/claude > "build/palette/$system"
  CCPATCH_PALETTE_INPUT="build/palette/$system" uv run --with unicorn==2.1.4 pytest -q tests/ccpatch/test_aot_palette.py
done
```

On **each native host**, run the terminal comparisons and stock wrapper tests.
Use the same flake for both executables. The terminal test loads a temporary
AbovePrompt plugin in isolated sessions with a loopback API. It checks actual
truecolor escapes for TypeScript, diff context and additions, default text,
backgrounds and Markdown. It compares light, light-daltonized, light-ansi
and dark-ansi output with the original. The sample exercises a subset of the
scopes.

```sh
nix build .#claude-code-stock -o result-stock
nix build .#claude-code-catppuccin -o result-palette
CCPATCH_STOCK_CLAUDE="$PWD/result-stock/bin/claude" \
  CCPATCH_PALETTE_CLAUDE="$PWD/result-palette/bin/claude" \
  uv run pytest -q tests/ccpatch/test_aot_palette_host.py
CCPATCH_STOCK_CLAUDE="$PWD/result-palette/bin/claude" \
  uv run pytest -q tests/ccpatch/test_thinking_display.py \
  tests/ccpatch/test_mods_plugin.py tests/ccpatch/test_stock_background.py
```

For 2.1.358, Nix evaluation and the emulated initializer passed on all four
inputs. Linux arm64 and amd64 also passed the Nix build and native host checks.
Under QEMU user emulation on arm64 Linux, both amd64 executables printed
their version and both crashed during interactive tests. Native Linux amd64
passed the same tests. Darwin builds and host checks, including Mac signing,
remain unverified.
