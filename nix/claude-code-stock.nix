# Stock and an opt-in AOT memory threshold override. Linux requires a host FHS loader.
{
  lib,
  stdenvNoCC,
  fetchurl,
  llvmPackages,
  python3,
  nodejs_24,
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

  nativeBuildInputs = [
    python3
    llvmPackages.llvm
    llvmPackages.lld
  ];

  wrapper = claude-wrapper {
    executable = "$ccpatch_executable";
    proxy = false;
    thinkingDisplay = true;
    # Load the ccpatch mods. A plugin directory in the environment also
    # reaches the background daemon that this session starts.
    preExec = ''
      ccpatch_executable="${placeholder "out"}/libexec/claude-code/claude"
      if [ -n "''${CC_BG_LOW_MEM_MB:-}" ]; then
        threshold=$(NODE_OPTIONS= ${nodejs_24}/bin/node ${../src/ccpatch/bg_low_memory.cjs} ${
          if stdenvNoCC.hostPlatform.isDarwin then "darwin" else "linux"
        })
        if [ -n "$threshold" ]; then
          ${
            if stdenvNoCC.hostPlatform.isDarwin then
              ''
                ccpatch_executable="${placeholder "out"}/libexec/$threshold/claude"
              ''
            else
              ''
                export _CCPMB="$threshold"
                ccpatch_executable="${placeholder "out"}/libexec/override/claude"
              ''
          }
        fi
      fi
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
    python3 ${../src/ccpatch/aot_low_memory.py} ${source.platform} ./claude ./with-threshold
    ${lib.optionalString stdenvNoCC.hostPlatform.isDarwin ''
      source ${darwin.signingUtils}
      sign ./with-threshold/pressure/claude
      sign ./with-threshold/disabled/claude
    ''}
    runHook postBuild
  '';

  installPhase = ''
    runHook preInstall
    install -Dm755 ./claude "$out/libexec/claude-code/claude"
    for binary in with-threshold/*/claude; do
      install -Dm755 "$binary" "$out/libexec/''${binary#with-threshold/}"
    done
    install -Dm755 "$wrapperPath" "$out/bin/claude"
    install -Dm755 ${frozen-flags.command} "$out/bin/ccpatch-flags"
    runHook postInstall
  '';

  dontStrip = true;
  dontPatchELF = true;
  dontFixup = true;

  meta = {
    description = "Claude Code with the ccpatch wrapper and optional memory threshold";
    homepage = "https://github.com/wlritchi/ccpatch";
    license = lib.licenses.unfree;
    mainProgram = "claude";
    platforms = builtins.attrNames sources;
    sourceProvenance = [ lib.sourceTypes.binaryNativeCode ];
  };
}
