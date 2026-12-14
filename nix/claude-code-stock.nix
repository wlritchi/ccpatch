# The unmodified upstream executable, with the ccpatch `claude` wrapper.
# From 2.1.339, upstream ships an ahead-of-time compiled executable that
# ccpatch cannot patch. Linux execution requires a host FHS loader.
{
  lib,
  stdenvNoCC,
  fetchurl,
  claude-wrapper,
}:

let
  release = (builtins.fromJSON (builtins.readFile ../upstream.json)).stock;
  inherit (release) version sources;
  system = stdenvNoCC.hostPlatform.system;
  source = sources.${system} or (throw "claude-code-stock: unsupported system ${system}");
in
stdenvNoCC.mkDerivation {
  pname = "claude-code-stock";
  inherit version;

  src = fetchurl {
    url = "https://registry.npmjs.org/@anthropic-ai/claude-code-${source.platform}/-/claude-code-${source.platform}-${version}.tgz";
    inherit (source) hash;
  };

  dontConfigure = true;

  wrapper = claude-wrapper {
    executable = "${placeholder "out"}/libexec/claude-code/claude";
    proxy = false;
    thinkingDisplay = true;
  };
  passAsFile = [ "wrapper" ];

  # The wrapper uses `--thinking-display`, which `--help` does not list.
  # Stop the build if an upstream release removes or renames it.
  buildPhase = ''
    runHook preBuild
    if ! grep -qaF -- '--thinking-display <display>' ./claude; then
      echo "claude-code-stock: Claude Code ${version} has no --thinking-display option." >&2
      echo "Update nix/thinking-display.sh for this release." >&2
      exit 1
    fi
    runHook postBuild
  '';

  installPhase = ''
    runHook preInstall
    install -Dm755 ./claude "$out/libexec/claude-code/claude"
    install -Dm755 "$wrapperPath" "$out/bin/claude"
    runHook postInstall
  '';

  dontStrip = true;
  dontPatchELF = true;
  dontFixup = true;

  meta = {
    description = "Unmodified Claude Code with the ccpatch wrapper";
    homepage = "https://github.com/wlritchi/ccpatch";
    license = lib.licenses.unfree;
    mainProgram = "claude";
    platforms = builtins.attrNames sources;
    sourceProvenance = [ lib.sourceTypes.binaryNativeCode ];
  };
}
