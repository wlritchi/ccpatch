# The ccpatch Claude Code plugin. Its hooks modules ("mods") give the stock
# executable the behaviour of four patch sets. The output directory is the
# plugin directory, for `--plugin-dir` or `CLAUDE_CODE_PLUGIN_DIRS`.
{
  lib,
  stdenvNoCC,
}:

stdenvNoCC.mkDerivation {
  pname = "ccpatch-plugin";
  version = (builtins.fromJSON (builtins.readFile ../plugin/.claude-plugin/plugin.json)).version;

  src = lib.fileset.toSource {
    root = ../plugin;
    fileset = lib.fileset.unions [
      ../plugin/.claude-plugin/plugin.json
      ../plugin/hooks
    ];
  };

  dontConfigure = true;
  dontBuild = true;

  installPhase = ''
    runHook preInstall
    cp -R . "$out"
    runHook postInstall
  '';

  meta = {
    description = "Claude Code mods for ccpatch behaviour on the stock executable";
    homepage = "https://github.com/wlritchi/ccpatch";
    platforms = lib.platforms.unix;
  };
}
