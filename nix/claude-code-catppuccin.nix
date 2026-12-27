# Keep the stock wrapper, mods and source pin. Patch before installation so
# the package has one executable and rollback needs no runtime switch.
{
  lib,
  python3,
  stdenvNoCC,
  claude-code-stock,
}:

claude-code-stock.overrideAttrs (old: {
  pname = "claude-code-catppuccin";
  postBuild =
    (old.postBuild or "")
    + ''
      PYTHONPATH=${lib.cleanSource ../src} ${python3}/bin/python -m ccpatch.aot_palette ./claude ./recoloured
      mv ./recoloured ./claude
    ''
    + lib.optionalString stdenvNoCC.hostPlatform.isDarwin ''
      /usr/bin/codesign --force --sign - --timestamp=none --preserve-metadata=identifier,entitlements,flags ./claude
      /usr/bin/codesign --verify --strict ./claude
    '';
  meta = old.meta // {
    description = "Claude Code with Catppuccin Macchiato dark syntax and the ccpatch mods";
  };
})
