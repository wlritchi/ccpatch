# Per-daemon memory threshold on AOT builds

The stock wrapper parses [`CC_BG_LOW_MEM_MB`](../../README.md#background-low-memory-threshold)
with the same JavaScript operations as the source patch. Invalid or absent
input keeps the upstream memory guard, including remote flag changes. For
a valid value, the wrapper selects a copy built from the same pinned input.

The [native patcher](../../src/ccpatch/aot_low_memory.py) finds the flag's
placed string cell and both uses in the memory guard. Only the inline
cache's fast path changes. The override rejoins the original calculation
at the first multiply by 1024. All platform checks, measurements and
retirement decisions stay upstream.

- Linux passes the exact double as 16 hex digits in the private environment
  variable `_CCPMB`. Like the public value, this can be inherited by children.
  The daemon reads it with libc `getenv` and `strtoull`. The calls use
  the existing aligned stack and do not enter JavaScript. The flag callable
  survives in the unused threshold slot for a generic flag call if the
  private variable is missing. Bun remaps AOT code on startup, so the two
  imports use absolute slots from the fixed-address ELF executable.
- The Mac executable is position independent. Only the zero comparison
  matters on macOS. The builds feed 0 or 1 into the calculation. Positive
  input reaches the pressure reader and upstream checks that the level
  is defined and at least critical. A disabled guard returns before the
  reader. The package signs all variants after applying the other native edits.

## Recheck a release

Run on each target under normal memory pressure.

```sh
nix build .#claude-code-stock -o result-stock
CCPATCH_STOCK_CLAUDE="$PWD/result-stock/bin/claude" \
  uv run pytest tests/ccpatch/test_aot_low_memory.py tests/ccpatch/test_stock_background.py
```

Each daemon test uses a throwaway home and config, fake credentials and
a loopback Messages mock. The fixture seeds a private flag opposite to
the override and disables remote traffic in the fixture only. A second
dispatch changes the client's environment. The test checks the same daemon
PID and launch target, both replies, the low-memory log or spare creation,
and the unchanged fixture flags. It stops only the test daemon. There is
no need to allocate memory or change any live flag.

The build rejects unexpected image formats, flag loads, stack or branch
layouts, defaults, scale factors, pressure checks and missing imports.
The host test also mutates anchors on a private copy-on-write mapping.
On drift, inspect both paths in the new binary and verify the input
register, stack slot, branch destinations and platform checks before
updating the locator. Do not carry forward file offsets. For a structural
check with LLVM and LLD on PATH and an extracted pinned archive, run
`python3 src/ccpatch/aot_low_memory.py linux-x64 package/claude out` with
the archive's platform name and a new output directory. Use the Nix build
for signed macOS outputs. A structural check cannot validate execution.
