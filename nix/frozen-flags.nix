# The frozen flag cache: a launcher step that the `claude` wrapper sources, and
# the `ccpatch-flags` command.
{
  replaceVars,
  bash,
  coreutils,
  gawk,
  gnugrep,
  jq,
}:

let
  coreutilsTools =
    map
      (name: {
        inherit name;
        value = "${coreutils}/bin/${name}";
      })
      [
        "chmod"
        "cp"
        "cut"
        "date"
        "dirname"
        "env"
        "mkdir"
        "mktemp"
        "mv"
        "realpath"
        "rm"
        "sha256sum"
        "timeout"
      ];
  tools = builtins.listToAttrs coreutilsTools // {
    awk = "${gawk}/bin/awk";
    jq = "${jq}/bin/jq";
  };
  launcher = replaceVars ./frozen-flags.sh {
    inherit (tools)
      awk
      chmod
      cut
      date
      env
      jq
      mkdir
      mktemp
      mv
      realpath
      rm
      sha256sum
      timeout
      ;
  };
in
{
  inherit launcher;
  command = replaceVars ./ccpatch-flags.sh {
    inherit (tools)
      awk
      chmod
      cp
      date
      dirname
      jq
      mkdir
      mktemp
      mv
      realpath
      rm
      ;
    bash = "${bash}/bin/bash";
    inherit launcher;
  };
}
