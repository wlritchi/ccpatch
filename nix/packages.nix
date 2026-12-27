{ pkgs }:

let
  packages = rec {
    ccpatch = pkgs.callPackage ./ccpatch.nix { };
    cc-openai-proxy = pkgs.callPackage ./cc-openai-proxy.nix { };
    cc-openai-proxy-launcher = pkgs.callPackage ./cc-openai-proxy-launcher.nix {
      inherit cc-openai-proxy;
    };
    claude-code-patched = pkgs.callPackage ./claude-code.nix {
      inherit ccpatch claude-wrapper frozen-flags;
    };
    ccpatch-plugin = pkgs.callPackage ./ccpatch-plugin.nix { };
    claude-code-catppuccin = pkgs.callPackage ./claude-code-catppuccin.nix {
      inherit claude-code-stock;
    };
    claude-code-stock = pkgs.callPackage ./claude-code-stock.nix {
      inherit claude-wrapper ccpatch-plugin frozen-flags;
    };
  };
  # Not packages, so they are not in the output set.
  frozen-flags = pkgs.callPackage ./frozen-flags.nix { };
  claude-wrapper = import ./claude-wrapper.nix {
    inherit (pkgs) lib stdenvNoCC bash;
    inherit (pkgs) bashInteractive;
    inherit (packages) cc-openai-proxy-launcher;
    inherit frozen-flags;
  };
in
packages
