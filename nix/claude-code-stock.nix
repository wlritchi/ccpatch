# Linux execution requires a host FHS loader.
{
  lib,
  stdenvNoCC,
  fetchurl,
  python3,
  darwin,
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
    withoutThinkingDisplay = "${placeholder "out"}/libexec/claude-code/no-print-patch/claude";
    # Load the ccpatch mods. A plugin directory in the environment also
    # reaches the background daemon that this session starts.
    preExec = ''
      if [ "''${CCPATCH_MODS:-1}" != 0 ]; then
        export CLAUDE_CODE_PLUGIN_DIRS="${ccpatch-plugin}''${CLAUDE_CODE_PLUGIN_DIRS:+:$CLAUDE_CODE_PLUGIN_DIRS}"
      fi
    '';
  };
  passAsFile = [ "wrapper" ];

  buildPhase = ''
    runHook preBuild
    ${python3}/bin/python ${./thinking_display.py} ${source.platform} ./claude ./claude-print
    ${lib.optionalString stdenvNoCC.hostPlatform.isDarwin ''
      source ${darwin.signingUtils}
      sign ./claude-print
    ''}
    runHook postBuild
  '';

  installPhase = ''
    runHook preInstall
    install -Dm755 ./claude "$out/libexec/claude-code/no-print-patch/claude"
    install -Dm755 ./claude-print "$out/libexec/claude-code/claude"
    install -Dm755 "$wrapperPath" "$out/bin/claude"
    install -Dm755 ${frozen-flags.command} "$out/bin/ccpatch-flags"
    runHook postInstall
  '';

  dontStrip = true;
  dontPatchELF = true;
  dontFixup = true;

  meta = {
    description = "Claude Code with the ccpatch wrapper and native print defaults";
    homepage = "https://github.com/wlritchi/ccpatch";
    license = lib.licenses.unfree;
    mainProgram = "claude";
    platforms = builtins.attrNames sources;
    sourceProvenance = [ lib.sourceTypes.binaryNativeCode ];
  };
}
