# Preserve the Bun container: do not strip or patch the ELF interpreter.
# Linux execution requires a host FHS loader. Darwin repacking is experimental.
{
  lib,
  stdenvNoCC,
  fetchurl,
  ccpatch,
  claude-wrapper,
  frozen-flags,
}:

let
  release = builtins.fromJSON (builtins.readFile ../upstream.json);
  inherit (release) version sources;
  system = stdenvNoCC.hostPlatform.system;
  source = sources.${system} or (throw "claude-code: unsupported system ${system}");
in
stdenvNoCC.mkDerivation {
  pname = "claude-code-patched";
  inherit version;

  src = fetchurl {
    url = "https://registry.npmjs.org/@anthropic-ai/claude-code-${source.platform}/-/claude-code-${source.platform}-${version}.tgz";
    inherit (source) hash;
  };

  dontConfigure = true;
  nativeBuildInputs = [ ccpatch ];

  wrapper = claude-wrapper {
    executable = "${placeholder "out"}/libexec/claude-code/claude";
  };
  passAsFile = [ "wrapper" ];

  buildPhase = ''
    runHook preBuild
    ccpatch apply ./claude -o ./claude-patched --version ${version} --no-smoke
    runHook postBuild
  '';

  installPhase = ''
    runHook preInstall
    install -Dm755 ./claude-patched "$out/libexec/claude-code/claude"
    install -Dm755 "$wrapperPath" "$out/bin/claude"
    install -Dm755 ${frozen-flags.command} "$out/bin/ccpatch-flags"
    runHook postInstall
  '';

  dontStrip = true;
  dontPatchELF = true;
  dontFixup = true;

  meta = {
    description = "Claude Code with the ccpatch compatibility layer";
    homepage = "https://github.com/wlritchi/ccpatch";
    license = lib.licenses.unfree;
    mainProgram = "claude";
    platforms = builtins.attrNames sources;
    sourceProvenance = [ lib.sourceTypes.binaryNativeCode ];
  };
}
