# Claude Code ahead-of-time builds (2.1.339 and later)

Status: finding, 2026-12-14. Decision: pin the patched build to 2.1.337,
move features to the stock binary where possible (see
`aot-extension-points.md`), and run a spike on native patching (option C).

## Problem

ccpatch extracts the JavaScript entry module from the Bun standalone graph,
applies text patches, and rebuilds the graph. From Claude Code 2.1.339, upstream
builds with Bun's ahead-of-time (AOT) compiler (`bun compile`, Bun 1.4.6). The
graph then has no JavaScript to patch. 2.1.337 is the last release that ships
JavaScript.

Questions:

1. Can the JavaScript, or an equivalent that Bun can run, be recovered from a
   2.1.339+ build?
2. If it can, can a patched build drop the compiled program and run from
   source, and at what cost?
3. If it cannot, what are the realistic options, and what does each cost to
   maintain?

## Summary

1. No. The build omits function source text, source maps, module source, and
   bytecode. It is native code plus tables and string constants. Only string
   constants and short expression fragments with minified names remain.
2. Not applicable, because there is no source to run.
3. The options are to pin to 2.1.337, to move features out of the binary, to
   patch the native code, or to ask upstream for a JavaScript build. They are
   compared in [Options](#options).

## Evidence

The evidence comes from static analysis of the npm platform packages of 2.1.337,
2.1.339 and 2.1.346, with Bun's documentation and source. No upstream binary was
run.

### All distribution channels ship the AOT build

| Package (2.1.346) | Unpacked size, 2.1.337 → 2.1.346 | AOT image |
| --- | --- | --- |
| `claude-code-linux-x64` | 428 MB → 305 MB | yes |
| `claude-code-linux-arm64` | 411 MB → 328 MB | (size only) |
| `claude-code-linux-x64-musl` | 413 MB → 301 MB | (size only) |
| `claude-code-darwin-arm64` | 412 MB → 320 MB | yes |
| `claude-code-darwin-x64` | 427 MB → 299 MB | (size only) |
| `claude-code-win32-x64` | 381 MB → 309 MB | yes |

- The `@anthropic-ai/claude-code` main package has only a launcher. It depends
  on the platform packages.
- `@anthropic-ai/claude-agent-sdk` 0.3.346 also depends on platform packages
  of the same size. Its own files are SDK modules, not the CLI.
- The VS Code extension 2.1.346 (Open VSX, linux-x64) contains
  `resources/native-binary/claude`. It is byte-for-byte the same size as the
  linux-x64 npm binary.

So no other channel ships JavaScript.

### Layout of the 2.1.339 linux-x64 executable

**Outer graph.** The `.bun` program header (type `0x6fb00002`) covers 208 MB.
That range contains three `PT_LOAD`s: R (54 MB), R+X (149 MB), and R (5 MB).
The graph has these properties:

- Flags `0x417f`. Bit 14 (`HAS_COMPILED_PROGRAM`) is set. Bit 13 (linked
  bytecode) is not set.
- 155 modules.
- The JavaScript entries (`/$bunfs/root/cli`, the hooks worker and the
  leak-scan canary) have 0-byte contents, no bytecode and no source map.
- The other modules are assets (`.md.zst`, `.txt.zst`, fonts, two minified
  third-party libraries) and two `.node` addons.

**Compiled-program record.** The record follows the startup-module count. It
has these fields:

- `image`: offset 0x3ff8 in the graph, 204,455,936 bytes.
- 7 entry points: `src/entrypoints/cli.js`,
  `src/plugins/functionHooks/hooks-worker/hooks-worker.js`,
  `scripts/native/leak-scan-canary.js`, and the two addons, each listed twice.
- Record flags 0. So `--aot-allow-code-from-disk` is off.

The record layout is defined in Bun's `src/standalone_graph/compiled_program.rs`.

**AOT image.** The image starts with the magic `BUNAOT01`, format version 5.
Bun's WebKit fork defines this format in `Source/JavaScriptCore/aot/`
(`image/AOTImageFormat.h`), not Bun's own `src/aot`. Version 5 is in the fork
up to commit `ed67c459`. Bun main now uses version 6, with a different header
layout.

**Recorded compile options.** At image offset 80 the bytes are
`1f00000000000000 00 01 01 01 00 00 00 00`:

- `targetFeatures` = 0x1f
- `validates` = 0
- `omitsFunctionSource` = 1
- `architecture` = 1
- `referenceWidth` = 1

**Image flags.** The flags are `0x1657`. They include `IsObfuscated` and
`AdmitsUnknownJavaScript`.

**Contents.** The image holds:

- 287,277 functions in about 137 MB of machine code;
- string tables, partly prefix-coded with per-context Huffman codes;
- 20 MB of program tables;
- no line or column position rows.

2.1.346 has the same options and flags.

### What is not in the image

**Function source.** `AOTFunctionSources.cpp` writes no function source when
the encoder obfuscates or `omitsFunctionSource` is set. In 2.1.339, the
`functionSources`, `quotedSourceGroups`, `quotedSourceRows` and
`quotedSourceText` tables all have count 0. When function source is kept, it is
stored uncompressed. So the absence is not a compression scheme that can be
decoded.

**Module source and source maps.** Graph modules have no contents and no source
map. The `Positions` section has 2,288 bytes for 287k functions: only the code
tables, with no rows. Bun's debugging documentation says that `--obfuscate` and
`--sourcemap=external` move names, paths, lines and columns into a map file that
is not shipped.

**Bytecode.** There is no bytecode: no per-module bytecode, no builtin bytecode
entries, and no linked payload. The executable contains JavaScriptCore's
interpreter only for `eval`, `new Function`, and two modules that Bun loads
from disk when present (`yaml`, `@microsoft/mxc-sdk`).

**Text counts.** Counted over the whole executable, from 2.1.337 to 2.1.339:

- `=>{` drops from 28,876 to 33.
- `return ` drops from 139,741 to 8,183. Of these, 6,046 are in Bun's own
  `.bun_builtins`.
- In a sample of 400 `Error("...")` messages from 2.1.337, 388 of the message
  strings are present in 2.1.339. Only 3 are present together with the code
  around them.

**Names.** About 6,000 of the 287k functions have a name. All of these names
come from Bun's runtime or libraries.

### What remains

**String constants.** About 30k string constants remain, including prompts and
messages.

**Coded texts.** About 74k coded texts remain. They are short call-site
expressions with minified names, such as `x.argv.slice`.

**JavaScript inside strings.** About 40 string literals over 2 KB contain
JavaScript, for example an embedded parser and sandbox preludes.

**Program tables.** The tables give the shape of the program: functions,
modules (chunk names such as `chunk-m3276b06.js`), closures, and fault sites.

None of this is a program that can run.

### Runtime extension points that the AOT executable refuses

Bun's AOT compatibility documentation lists these as not supported:

- `--preload` and `--import` in `BUN_OPTIONS`;
- `preload` in `bunfig.toml`;
- `BUN_BE_BUN=1`;
- `--inspect`, unless the executable is built with `--compile-inspector`.

Without `--aot-allow-code-from-disk`, the executable refuses to load
JavaScript from disk. With it, the code runs in the interpreter, cannot import
the compiled modules, and gets its own copy of each package.

The executable cannot replace the methods of built-in objects. The build must
see a replacement in the source; a replacement made at runtime throws. So code
injected at runtime cannot change compiled functions, even if a way to load it
existed.

## Options

### A. Pin to 2.1.337

Keep ccpatch on 2.1.337, the last JavaScript release, and carry patches forward
only for the 2.1.337 source.

- **Cost now:** none past the current 2.1.337 port.
- **Maintenance:** low at first.
- **Risk:** the risk grows with time. Pinning gets no new upstream features,
  tools, or fixes. A change on the server side (a minimum client version, a
  changed API contract or OAuth flow, a feature that needs new client code)
  can make the pin unusable without notice.
- **Model support:** the served model catalog can add models without a client
  update. Our earlier work found that this catalog hides compiled picker rows
  and cannot carry `openai:*` models.
- **Verdict:** this is the only option that keeps the full patch set. It has
  no exit path except one of the other options.

### B. Move features out of the binary

Put features in the layers that ccpatch or upstream can change without the
client source:

- the existing proxy (request and response rewriting);
- a feature-flag override, if the flag fetch can be routed through the proxy;
- upstream extension points: settings, environment variables, hooks, MCP
  servers, plugins, and channels.

Then run the stock AOT binary at each new release.

| Feasibility | Patch sets |
| --- | --- |
| Probably possible | `thinking-summaries-noninteractive` (a request parameter); OpenAI model routing in the proxy (already there) |
| Possible through flag override (to be investigated) | `background-low-memory-threshold`; parts of `channels-enabled`; `auto-mode-local-fallback`, if the proxy can answer the classifier |
| Not possible | thinking rendering, `catppuccin-syntax-scopes`, `streaming-thinking`, `model-session-only`, `compact-session-tool`, `agents-view-handoff`, `retraction-archive`, `background-provider-environment`, the picker and catalog parts of `multi-provider-sdk`, `dev-channel-inheritance` |

These patch sets change client UI or logic.

- **Maintenance:** moderate. The proxy follows upstream API contracts, which
  change less often than the bundle.
- **Coverage:** most of the current patch set is lost. Each patch set needs its
  own investigation before it can be confirmed.
- **Verdict:** this can be combined with A. Use the pin for the full feature
  set, and move what can move so that the pin matters less.

### C. Patch the native code

Find functions in the machine code and patch them.

- Only string constants and table metadata identify functions. The image has
  no names, positions or source.
- Each release relinks 287k functions in a new order, so a fixed offset never
  carries forward.
- Each patch must be found again per release and per architecture (x86-64 and
  arm64), and per OS for Darwin.
- Changing a string constant means rewriting the string tables and their
  headers, which hold absolute addresses (the image is not position
  independent).
- The graph rebuild must also learn the multi-segment layout and the extra
  section headers, which ccpatch's ELF container refuses today.

**Cost:** a tool to disassemble and match code signatures, then
reverse-engineering work for each patch, repeated at each upstream release. A
gate that a flag name or a unique string controls is perhaps feasible. The 89
patches of ccpatch are not.

**Verdict:** not realistic except for one or two small gates. Even then,
maintenance is high and fragile.

### D. Ask upstream for a JavaScript build

Ask Anthropic for one of these:

- a `--no-aot` or JavaScript distribution;
- function source kept in the build;
- settings for the behavior that ccpatch patches.

**Cost:** low. **Outcome:** uncertain, and outside our control. This can be
combined with A and B.

## Question 2: cost of running from source

This question does not apply, because there is no source to run. For reference:

- The 2.1.337 JIT build is 428 MB and the 2.1.346 AOT build is 305 MB
  (linux-x64).
- Bun's documentation says AOT starts faster and uses less memory. Its
  example is a CLI whose cold start goes from 1.67 s to 0.69 s with a startup
  profile.
- These numbers are not measured for Claude Code here. A host comparison of
  the startup times of 2.1.337 and 2.1.346 is still to do.
