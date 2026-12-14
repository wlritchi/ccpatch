# Spike: patching the AOT program natively

Status: in progress, started 2026-12-14. Time box: one week. This is a spike,
not a commitment to ship native patches.

Background: [aot-upstream-builds.md](aot-upstream-builds.md) (option C). From
Claude Code 2.1.339, upstream ships a Bun ahead-of-time (AOT) image with no
JavaScript.

## Question

What does one native patch cost per upstream release? Targets, in order:

1. `auto-mode-local-fallback` (2.1.280+ form): the gate
   `function Ye(){return S("tengu_quiet_lantern",!0)}` must return `true`.
2. `background-low-memory-threshold`: the threshold in
   `let e=S("tengu_bg_low_mem_mb",1024)*1024*1024;if(e<=0)return{lowMem:!1,...}`.

All evidence is static analysis of the npm platform packages. The analysis
did not run an upstream binary.

## Findings so far (linux-x64)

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

The patcher refuses to write unless each read either has its own get-by-id
call, or branches to the site-number load of a patched call. Results (no
change to the tools between releases):

| Build        | 2.1.339 (v5) | 2.1.346 (v5) | 2.1.347 (v6) |
| ------------ | ------------ | ------------ | ------------ |
| linux-x64    | 5 edits      | 5 edits      | 5 edits      |
| linux-arm64  | 5 edits      | 5 edits      | 5 edits      |
| darwin-arm64 | 5 edits      | 5 edits      | 5 edits      |
| darwin-x64   |              | 5 edits      |              |
