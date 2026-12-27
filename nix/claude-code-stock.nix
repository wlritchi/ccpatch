# Stock provider and launcher with native completed thinking and the ccpatch mods.
# Linux execution requires a host FHS loader.
{
  lib,
  stdenvNoCC,
  fetchurl,
  python3,
  completedThinking ? true,
  claude-wrapper,
  ccpatch-plugin,
  frozen-flags,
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
    # Load the ccpatch mods. A plugin directory in the environment also
    # reaches the background daemon that this session starts.
    preExec = ''
      if [ "''${CCPATCH_MODS:-1}" != 0 ]; then
        export CLAUDE_CODE_PLUGIN_DIRS="${ccpatch-plugin}''${CLAUDE_CODE_PLUGIN_DIRS:+:$CLAUDE_CODE_PLUGIN_DIRS}"
      fi
    '';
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
    ${lib.optionalString completedThinking ''
      ${python3.interpreter} ${../src/ccpatch/aot_thinking.py} ${lib.last (lib.splitString "-" source.platform)} ./claude
      ${lib.optionalString stdenvNoCC.hostPlatform.isDarwin ''
        /usr/bin/codesign --force --sign - --timestamp=none --preserve-metadata=entitlements,flags ./claude
        /usr/bin/codesign --verify ./claude
      ''}
    ''}
    runHook postBuild
  '';

  installPhase = ''
    runHook preInstall
    install -Dm755 ./claude "$out/libexec/claude-code/claude"
    install -Dm755 "$wrapperPath" "$out/bin/claude"
    install -Dm755 ${frozen-flags.command} "$out/bin/ccpatch-flags"
    runHook postInstall
  '';

  dontStrip = true;
  dontPatchELF = true;
  dontFixup = true;

  meta = {
    description = "Claude Code with the stock provider and ccpatch wrapper";
    homepage = "https://github.com/wlritchi/ccpatch";
    license = lib.licenses.unfree;
    mainProgram = "claude";
    platforms = builtins.attrNames sources;
    sourceProvenance = [ lib.sourceTypes.binaryNativeCode ];
  };
}
