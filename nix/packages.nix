{ pkgs }:

let
  packages = rec {
    ccpatch = pkgs.callPackage ./ccpatch.nix { };
    cc-openai-proxy = pkgs.callPackage ./cc-openai-proxy.nix { };
    cc-openai-proxy-launcher = pkgs.callPackage ./cc-openai-proxy-launcher.nix {
      inherit cc-openai-proxy;
    };
    claude-code-patched = pkgs.callPackage ./claude-code.nix {
      inherit ccpatch claude-wrapper;
    };
    claude-code-stock = pkgs.callPackage ./claude-code-stock.nix {
      inherit claude-wrapper;
    };
  };
  # A function, not a package, so it is not in the output set.
  claude-wrapper = import ./claude-wrapper.nix {
    inherit (pkgs) lib stdenvNoCC bash;
    inherit (pkgs) bashInteractive;
    inherit (packages) cc-openai-proxy-launcher;
  };
in
packages
