# Spike: patching the AOT program natively

Status: done, 2026-12-14 to 2026-12-15. Time box: one week. This is a spike,
not a commitment to ship native patches.

Background: [aot-upstream-builds.md](aot-upstream-builds.md) (option C). From
Claude Code 2.1.339, upstream ships a Bun ahead-of-time (AOT) image with no
JavaScript.

See [the follow-up experiments](aot-native-logic.md) for the 2.1.337 inventory,
selective provider routing and a native syntax palette on Linux arm64.

## Question

What does one native patch cost per upstream release? Targets, in order:

1. `auto-mode-local-fallback` (2.1.280+ form): the gate
   `function Ye(){return S("tengu_quiet_lantern",!0)}` must return `true`.
2. `background-low-memory-threshold`: the threshold in
   `let e=S("tengu_bg_low_mem_mb",1024)*1024*1024;if(e<=0)return{lowMem:!1,...}`.

Most evidence is static analysis of the npm platform packages. A host test
of linux-x64 2.1.347 is in [Status of validation](#status-of-validation).

## Findings: linux-x64

### How compiled code refers to a string constant

Sources: Bun's WebKit fork, `Source/JavaScriptCore/aot/` at `ed67c459`
(`codegen/AOTConstantEmitter.cpp`, `stubs/AOTStubsConstants.cpp`,
`image/AOTNumbering.cpp`, `runtime/AOTInstanceLayout.h`).

- Each string constant has a number, its _string cell_. The first
  `numberOfPlacedConstants` words of the `StringConstants` section are the
  placed constants: `offset << 7 | length` into the `Text` section. The cell
  number of a placed constant is its index in that list.
- Code loads a string constant with `mov r32, <cell number>` and then calls a
  shared stub. The stub reads `[r13 + reg*4 + 0x60000]` (r13 is the instance
  register, `0x60000` is `offsetOfStringCells`) and makes the cell on first
  use.
- So the cell number of a unique string, as an immediate before a call to a
  string stub, finds each use of that string. No name, position or source is
  necessary. The stub is recognized by its first instruction, so the check
  does not depend on addresses.

Of the 12 functions in 2.1.346 that contain the immediate for
`tengu_quiet_lantern`, only 2 call a string stub after it. The other 10 are
unrelated constants with the same value. The stub check removes all of them.

### The compiler inlines small functions

`Ye()` does not exist as a function in 2.1.346. The compiler inlined it, and
the inline-cached fast path of `S`, into its two callers. In 2.1.337 these are:

- `aBd(e){return e==="server_input_rewritten"&&yie()==="off"&&Ye()}`
  (2.1.346 function #109439, 172 bytes; the `"off"` compare is visible as the
  immediate `0x66666f`);
- `sds(...){if(e==="arbiter")return Ye()&&o.kind==="none"&&...}`
  (function #43500, 790 bytes; the `"arbiter"` compare is visible as a
  `movabs`).

Each inlined copy has a fast path (a structure check, then a direct call of the
flag body) and a slow path (a generic call). So one JavaScript patch becomes
4 code sites in 2.1.346. A native patch must find every copy. A future release
can inline differently.

The low-memory function `pqi()` was not inlined: function #232983, 534 bytes.
Its machine code follows the source line by line: the flag read, two `mulsd` by
1024, a compare with 0, and an allocation of `{lowMem:false, level:undefined}`.

### Where the flag value appears

A flag read compiles to this sequence (2.1.346, `aBd`, fast path):

```
mov  esi, 0x6fdb          ; string cell of "tengu_quiet_lantern"
call <string stub>
mov  rdi, rax
lea  ecx, [r14 + 0xa]     ; undefined
lea  edx, [r14 + 7]       ; true (the default)
mov  r8, rdx
call <flag body>          ; returns an object
mov  edi, 0x1494a44       ; get-by-id site number
call <get-by-id stub>     ; rax = the flag value
```

The value is a property of the object that the flag body returns. The
property is read by an inline-cached get-by-id stub. The stub is recognized by
`movzx r9d, word ptr [r13 + rdi]` in its first instructions (some variants
are a `mov rdx, reg; jmp` thunk in front of it). The fast path and the slow
path of one read share the get-by-id site number, or in 2.1.347 they can each
have their own.

So the patch point is the 5-byte `call <get-by-id stub>`. Replace it with an
instruction of 5 bytes that puts the forced value in `rax`:

| Value   | Bytes                                         | Note                                                      |
| ------- | --------------------------------------------- | --------------------------------------------------------- |
| `true`  | `b8 07 00 00 00` (`mov eax, 7`)               | JSC encodes `true` as 7                                   |
| int32 0 | `49 8b 45 60 90` (`mov rax, [r13+0x60]; nop`) | `[r13+0x60]` holds the number tag; `pqi` compares with it |

The flag body still runs, so its side effects (exposure logging) stay.

| Target                | Patch points in 2.1.346 | Effect                                  |
| --------------------- | ----------------------- | --------------------------------------- |
| `tengu_quiet_lantern` | 3 calls in 2 functions  | the gate is always `true`               |
| `tengu_bg_low_mem_mb` | 2 calls in 1 function   | the threshold is 0, so the guard is off |

The low-memory patch is not equal to the JavaScript patch. The JavaScript patch
reads `CC_BG_LOW_MEM_MB`. A native patch cannot add a call of `process.env`
without new code, and new code needs space, frame maps for the collector,
and fault sites for exceptions. Without those, a collection or an exception
during the new call corrupts the process. So the native version can only fix
the value at build time (here: guard off).

### Integrity checks

- `Image::check` (`image/AOTImage.cpp`) compares the magic, the identity, the
  stamp, the format version, the options and the table sizes. The identity
  and the stamp identify the runtime build, not the content. No hash covers
  the code.
- Bun's graph loader keeps an optional source hash for each module, which is
  for string interning, not for integrity.

So a same-length byte patch in the R+X segment needs no change to the ELF
headers, the graph or the image tables. The multi-segment layout that
ccpatch's `ElfContainer` refuses only matters for changes that move or grow
data.

### Drift across releases (linux-x64)

The locator script (string cell → string-stub call → get-by-id site → every
call with that site) gave these results. No manual work was done per release.

| Release | Functions | Format | Gate patch points (function size) | Low-mem patch points |
| ------- | --------- | ------ | --------------------------------- | -------------------- |
| 2.1.339 | 287,277   | v5     | 2 + 1 (730, 150)                  | 2 (534)              |
| 2.1.340 | 290,075   | v5     | 2 + 1 (730, 150)                  | 2 (534)              |
| 2.1.341 | 295,521   | v5     | 2 + 1 (790, 150)                  | 2 (534)              |
| 2.1.345 | 300,772   | v5     | 2 + 1 (790, 172)                  | 2 (534)              |
| 2.1.346 | 303,174   | v5     | 2 + 1 (790, 172)                  | 2 (534)              |
| 2.1.347 | 308,127   | **v6** | 1 + 1 + 1 (790, 172)              | 2 (534)              |

- The functions move in every release (their numbers change by thousands), so
  fixed offsets are useless. The idioms around the anchor did not change.
- 2.1.347 changed the image format from 5 to 6, eight days after 2.1.339. Version 6
  adds one section (`InlinedStrings`), which moves `flags` and the number
  ranges by 8 bytes. The locator needed a one-line fix. A format change that
  moves strings into code would break the anchor. Version 6 did not do this for
  these two strings.

## Findings: arm64 and Darwin

The method carries over, but each architecture needs its own decoder and its
own instruction patterns. The two architectures share no code bytes, and the
compiler makes different inlining decisions for each one.

### arm64 (Linux and Darwin)

- A cell number is always loaded as `movz xR, #lo; movk xR, #hi, lsl #16`,
  including `movk #0` (`moveNumber32WithPatch`). Both words must match, which
  makes the anchor more exact than on x86-64.
- The string stub is `add x17, x26, #<cells>, lsl #12; ldr w16, [x17, xR, lsl #2]`.
  The constant depends on the OS: `0x6c` on Linux (64 KB pages move the string
  cells to `0x6c000`), `0x60` on Darwin (16 KB pages). See
  `runtime/AOTInstanceLayout.h`.
- The get-by-id site number goes in `x9` (movz/movk), then
  `bl <get-by-id stub>`. The stub is recognized by `ldrh w14, [x26, x9]`. Some
  variants are `mov x2, xR; b <stub>` thunks.
- Shared stubs are not at the start of the code. Copies of them sit between
  the functions, in range of `bl`. So a stub must be recognized by its code, not
  by its address.
- `FunctionStarts` counts 4-byte units on arm64. Even with that unit, the
  decoded starts do not match the prologues; they look like body starts with
  out-of-line code in front. The locator does not depend on function bounds.
  It searches all the code for the get-by-id site number, because site numbers
  are global and unique.
- The forced value replaces the 4-byte `bl`: `movz x0, #7` for `true`,
  `movz x0, #0xfffe, lsl #48` for int32 0. Any 64-bit tag value fits in one
  instruction, which is easier than on x86-64.
- The code layout differs from x86-64, so the locator must run on each
  platform. In all 10 builds the counts are the same: 4 reads and 3 calls for
  the gate, 2 reads and 2 calls for the threshold.

### A wrong match is silent

The first arm64 locator detected only forward `b` branches. On a slow path that
ends with a backward branch, it walked on and took the next get-by-id site,
which belonged to unrelated code. The patch would then have forced an unrelated
property read to `true`. Nothing in the image detects this. The process would
behave incorrectly, possibly only on a rare path. The error was found while
adding the completeness check (each read reaches a patched call), which
must decode the branch target. A production
tool needs checks of this kind for every pattern, and tests against known
builds.

### Darwin

- Darwin images are position independent (`imageForm` 1, link address 0).
  Calls and branches are relative, so the patch is the same. Darwin x64 needed
  no change to the x86-64 locator.
- The Mach-O file has a Developer ID signature with hardened runtime and
  these entitlements: `allow-jit`, `allow-unsigned-executable-memory`,
  `disable-library-validation`, `device.audio-input`,
  `automation.apple-events`. A byte patch makes that signature invalid. The
  patched file must be signed again (ad hoc, as `ccpatch/macho.py` does now
  for the JavaScript repack). An ad-hoc signature changes the code identity, so
  macOS asks again for microphone and Apple Events permission after each
  update. This is already true for ccpatch's current Darwin output.
- Not tested on a Mac.

### Coverage

A third flag, `tengu_harbor` (`channels-enabled`, patch `channelizer`), was
added with no change to the method. Its name has one more use:
`await eR("tengu_harbor")` passes the name to a refresh function and reads no
value. The patcher sorts each string load into one of three kinds:

- a read that has its own get-by-id call;
- a read whose path branches to the site-number load of a patched call;
- another use, whose first call after the string load is neither the flag body
  (the callee of the resolved reads) nor the generic call stub.

It refuses to write if a read of the first two kinds has no patched call. It
reports other uses and leaves them alone. Results for the three flags (no
change to the tools between releases):

| Build        | 2.1.339 (v5) | 2.1.346 (v5) | 2.1.347 (v6) |
| ------------ | ------------ | ------------ | ------------ |
| linux-x64    | 8 edits      | 8 edits      | 8 edits      |
| linux-arm64  | 8 edits      | 8 edits      | 8 edits      |
| darwin-arm64 | 8 edits      | 8 edits      | 8 edits      |
| darwin-x64   |              | 8 edits      |              |

In each build: 3 edits for the gate, 2 for the threshold, 3 for
`tengu_harbor`, and 1 other use (the refresh).

On Linux the patcher also decodes the property name of each patched site (see
below) and refuses a site that does not read `value`. All sites of the three
flags pass. A fourth flag, `tengu_kairos_push_notifications` (9 edits on
linux-x64 2.1.346, all on `value` sites), was located for the runtime test.

### Compared with a frozen flag cache

Session 88262977 found that stock 2.1.346 serves flags from the disk cache
without a fetch when `DISABLE_TELEMETRY=1` and
`CLAUDE_CODE_GB_DISK_CACHE_WHEN_TELEMETRY_OFF=1` are set, and that a seeded
value controls the client. That forces the same three flags with no change to
the executable. Its costs: all flags are frozen (none update from the server),
telemetry is off, and every process (including the background daemon) needs the
two variables. 126 flags are never read from disk. The three flags here are
not among them. A native patch forces only the chosen flags and leaves the
others live. That is its only advantage for flag patches.

## Other anchors and primitives

These were found during the spike. The patcher does not use them yet.

- **Property names of inline-cache sites.** `NamesOfSites` holds, for each
  site with cached answers, the identifier number of its property name. The
  site number in `edi`/`x9` is an instance offset into that table
  (`namesOfSitesByDistance` in `runtime/AOTInstance.cpp`). So the name of each
  get-by-id site can be decoded. All flag-value sites decode to `value`, and
  the site inside the flag client getter decodes to `client`. This gives
  anchors to patches that have only property names (`isTranscriptMode`,
  `channelsEnabled`, `showThinkingSummaries`). A property name is less unique
  than a flag name, so such a locator needs a second anchor nearby. Decoded on
  Linux. Darwin images are position independent and pack the string headers
  differently; that decoder is not written.
- **Export names.** Modules that are imported dynamically keep their export
  names (`getFeatureValue_CACHED_MAY_BE_STALE`, `runDaemonWorker`; about 1,100
  in 2.1.337). `moduleExports` maps a name to a static slot. Going from the
  slot to the compiled function needs more tables (statics, closure words).
  This was not done.
- **Swap an existing string.** A string load is `mov r32, <cell>`. Changing
  the immediate to the cell of another string that is already in the image is
  a same-length edit. Example: `"arbiter"` → `"arbiterWithLocalFallback"`,
  both in the image. Short literals that are compared inline (`"off"` as
  `0x66666f`) are immediates of the compare instead, with no cell.
- **Code caves.** x86-64 code has 18,446 runs of `hlt` padding (174 KB). About
  4,000 of them are 16–64 bytes, spread across the code. A jump to a cave can
  hold a few new instructions if they make no call: a call needs frame maps and
  fault sites, so it cannot be added. arm64 has almost no padding (38 runs of
  16 bytes or more).

## Answers

### (a) Repacking the multi-segment layout

A same-length byte patch needs no repack. The code is mapped from the file,
nothing hashes it, and no table holds a copy of the patched bytes. Only the
file offset of each edit is necessary. The patcher computes it from the
`BUNAOT01` header (image file offset + `codeOffset` + code offset). ELF program
headers, section headers, the graph and the compiled-program record are not
touched. So the `ElfContainer` limitation does not block this kind of patch.

A patch that grows data is a different problem:

- A longer or new string must go in `Text`. Its word, its hash
  (`hashesOfPlacedConstants`) and, for strings with headers, a 24-byte header
  with an absolute character address (non-PIE Linux) must change. `Text` has
  no free space. Growing it moves every later section, so every offset in the
  header and every absolute address in `StringHeaders` must change.
- New code needs entries in `Functions`, `FunctionStarts`, `CodeGranules`,
  `FrameMaps`, `FaultSites` and `SideTables`, which the collector and the
  exception unwinder read. A wrong entry crashes the process during a
  collection or an exception. This is a re-implementation of the image linker.
- Growing the image grows the `.bun` program header and its three `PT_LOAD`s.
  `ElfContainer` would need to support the multi-segment layout and the extra
  section headers.

A shorter string fits in place (new length in the word, new hash), but no
current patch needs one.

### (b) Locating the target without manual reverse engineering

For a flag read, the locator does it with no manual work:

1. Find the string cell number of the flag name in `StringConstants` and
   `Text`.
2. Find each `mov <reg>, <cell>` followed by a call of a string stub. The stub
   is recognized by its code.
3. From each load, find the first get-by-id call (`edi`/`x9` = site), or the
   branch to one.
4. Find every get-by-id call with that site number. Site numbers are global.
5. Run the completeness check above, then make a same-length edit.

It ran unchanged on 10 builds (3 releases × 3 platforms, plus darwin-x64),
except for one header fix for format version 6. Each architecture needs its
own decoder (x86-64 and arm64 patterns). The OS changes only constants (the
string cell offset, the string-header encoding).

Other kinds of patch do not have a locator:

- A literal or a condition in a function (7 of ccpatch's 88 patches) needs the
  function first. For most of them the only anchors are property names (see
  above) or common strings. Each one needs its own pattern, written by reading
  the machine code, and the compiler can inline or split the function
  differently in the next release or on the next platform.
- New logic (77 of 88 patches) has no native form.

### (c) arm64 and Darwin

- arm64 needs a second set of patterns (done for flag reads). The arm64 forms
  are stricter (`movz` and `movk` always), and the forced values are single
  instructions.
- Darwin needs a new ad-hoc signature after the patch and loses the Developer
  ID identity (macOS asks for permissions again). Darwin images are position
  independent; for flag reads this changes nothing.
- The compiler's inlining and block layout differ between x86-64 and arm64, so
  a pattern written by hand for one does not carry over.

## Coverage of ccpatch's patch sets

Classification of the 88 `Patch` objects that `default_patch_sets(2.1.301)`
applies (plus the custom `retraction-archive` set):

| Kind                                 | Patches | Native form                                                   |
| ------------------------------------ | ------- | ------------------------------------------------------------- |
| Flag read forced to a value          | 2       | Automatic (this spike): `tengu_quiet_lantern`, `tengu_harbor` |
| Flag read that reads an env var      | 1       | Fixed value only (`tengu_bg_low_mem_mb`)                      |
| Literal or condition                 | 7       | Manual reverse engineering per release and platform           |
| Longer string                        | 1       | Needs string-table growth (`worktree-nested-git-text`)        |
| New logic, calls, strings or modules | 77      | None without Bun's compiler                                   |
| Verification only                    | 1       | None needed                                                   |

About 7 of the new-logic patches could move to the proxy or to launcher flags
(see option B in [aot-upstream-builds.md](aot-upstream-builds.md)).

## Cost estimate

Evidence:

- **Image format.** Bun's WebKit fork changed the format from 4 to 5
  (2026-11-12 to 2026-11-14) and from 5 to 6 (by 2026-12-08). Claude Code took
  version 6 in 2.1.347, 8 days after its first AOT release. The fork's AOT
  directory gets large commits on most days.
- **Releases.** Upstream published 2.1.339, 340, 341, 345, 346 and 347 in 8
  days. Each one moves every function (the indexes of 287k–308k functions
  shift by thousands).
- **Locator stability.** Over those releases the flag-read idioms, the stub
  patterns and the instance layout did not change. The only fix was the header
  offset for version 6 (one line, under an hour with the fork's header at
  hand).
- **Mistakes.** Two locator bugs were found while extending the tools: the
  arm64 backward-branch bug (it would have patched unrelated code), and an
  x86-64 off-by-one at the end of a function (it refused a valid build). The
  first one shows that a wrong match does not fail by itself.

Estimate per upstream release, for the flag-read patches only:

| Work                                                     | Effort                                             |
| -------------------------------------------------------- | -------------------------------------------------- |
| Run the locator on 4 platforms                           | Minutes, automatic                                 |
| Format or stub-pattern change in Bun's fork              | 1–4 hours when it happens; seen once in 6 releases |
| Host smoke test (Linux); Mac test of the re-signed build | As now for ccpatch, plus a Mac for Darwin          |
| A flag read that upstream inlines into a new shape       | Unknown; manual reading of machine code            |

Estimate for each literal or condition patch: a first location by hand of
about a day per platform, then a pattern that can break at each release. The
basis is this spike: the format and conventions took most of a day, and one
target with a string anchor then took minutes. With 7 such patches on 4
platforms, a break in some release is likely.

Estimate for the remaining 77 patches: not possible natively.

## Status of validation

Host test on 2026-12-15, linux-x64 2.1.347. The patched copy has 17 edits
(85 bytes): `tengu_kairos_push_notifications`, `tengu_quiet_lantern` and
`tengu_harbor` forced to `true`, `tengu_bg_low_mem_mb` forced to 0. Each run
used a throwaway `CLAUDE_CONFIG_DIR` and a fake API key.

- `--version` prints `2.1.347 (Claude Code)` for both builds.
- Probe flag. The cache set `tengu_kairos_push_notifications`, and the model
  port was closed. The table shows whether `PushNotification` is in the
  `-p --output-format stream-json` init message:

  | Build   | Frozen, `false` | Frozen, `true` | Live, `false` | Live, `true` |
  | ------- | --------------- | -------------- | ------------- | ------------ |
  | Stock   | absent          | present        | absent        | present      |
  | Patched | present         | present        | present       | present      |

  The patched build ignores the cache value for this flag. Stock follows
  the cache in both modes, because the first `-p` turn does not wait for the
  fetch.

- A `-p` run against a recording mock gives the mocked reply with exit code 0
  for both builds (one model request each).
- Under gdb, with a breakpoint on each of the 17 patched instructions, a `-p`
  run (`--permission-mode auto`) exited normally and hit only the first
  push-notification site, 5 times. A `-p` run does not reach the other three
  flags:
  - `tengu_quiet_lantern` is read only when an auto-mode tool call has no
    server verdict;
  - `tengu_harbor` is read only when a channel is registered (`--channels`
    in `-p` mode exits with code 1 before that);
  - `tengu_bg_low_mem_mb` is read only in the background daemon.

  These sites are checked statically only (decode, `value` site name,
  completeness).

- Not tested: arm64, Darwin (needs a Mac and a new signature), and an
  interactive session.

## Tools

The scripts are in the session's scratch directory, not in the repository:
`aot_image.py` (header), `aot_strings.py` (strings), `aotlib.py`, `locate.py`
(x86-64), `arm_locate.py` (arm64), `npatch.py` (the patcher, with the
completeness check), `sitename.py` (site property names) and `caves.py`. They
read the executable with `mmap` and never run it.
