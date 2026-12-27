# Workstation AOT build. Linux requires a host FHS loader.
{
  lib,
  stdenvNoCC,
  fetchurl,
  llvmPackages,
  python3,
  nodejs_24,
  modelSessionOnly ? true,
  completedThinking ? true,
  catppuccinSyntax ? false,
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
  pname = if catppuccinSyntax then "claude-code-catppuccin" else "claude-code-stock";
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
      if [ "''${CCPATCH_THINKING_SUMMARIES:-1}" = 0 ]; then
        ccpatch_executable="''${ccpatch_executable%/claude}/no-print-patch/claude"
      fi
      if [ "''${CCPATCH_MODS:-1}" != 0 ]; then
        export CLAUDE_CODE_PLUGIN_DIRS="${ccpatch-plugin}''${CLAUDE_CODE_PLUGIN_DIRS:+:$CLAUDE_CODE_PLUGIN_DIRS}"
      fi
    '';
  };
  passAsFile = [ "wrapper" ];

  # Apply the common edits first. Both display modes must also work with
  # each daemon threshold variant. Sign only after the final edit.
  buildPhase = ''
    runHook preBuild
    # compact_session relies on these inputs to the in-turn auto check.
    # The host round trip also verifies when the engine reads them.
    for marker in PostToolBatch CLAUDE_CODE_AUTO_COMPACT_WINDOW CLAUDE_AUTOCOMPACT_PCT_OVERRIDE; do
      if ! grep -qaF -- "$marker" ./claude; then
        echo "claude-code-stock: Claude Code ${version} lacks $marker for compact_session." >&2
        echo "Check plugin/hooks/compact-session.ts and rerun test_compact_session.py." >&2
        exit 1
      fi
    done
    ${lib.optionalString modelSessionOnly ''
      python3 ${../src/ccpatch/aot_model.py} ./claude
    ''}
    ${lib.optionalString completedThinking ''
      python3 ${../src/ccpatch/aot_thinking.py} ${lib.last (lib.splitString "-" source.platform)} ./claude
    ''}
    ${lib.optionalString catppuccinSyntax ''
      PYTHONPATH=${lib.cleanSource ../src} python3 -m ccpatch.aot_palette ./claude ./recoloured
      mv ./recoloured ./claude
    ''}
    python3 ${../src/ccpatch/aot_low_memory.py} ${source.platform} ./claude variants
    mkdir variants/claude-code
    mv ./claude variants/claude-code/
    for dir in variants/*; do
      mkdir "$dir/no-print-patch"
      mv "$dir/claude" "$dir/no-print-patch/"
      python3 ${./thinking_display.py} ${source.platform} "$dir/no-print-patch/claude" "$dir/claude"
    done
    ${lib.optionalString stdenvNoCC.hostPlatform.isDarwin ''
      for binary in variants/*/claude variants/*/no-print-patch/claude; do
        /usr/bin/codesign --force --sign - --timestamp=none --preserve-metadata=identifier,entitlements,flags "$binary"
        /usr/bin/codesign --verify --strict "$binary"
      done
    ''}
    runHook postBuild
  '';

  installPhase = ''
    runHook preInstall
    for binary in variants/*/claude variants/*/no-print-patch/claude; do
      install -Dm755 "$binary" "$out/libexec/''${binary#variants/}"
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
