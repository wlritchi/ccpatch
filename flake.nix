{
  description = "Claude Code patches and provider compatibility proxy";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/release-26.05";

  outputs =
    { self, nixpkgs }:
    let
      systems = [
        "x86_64-linux"
        "aarch64-linux"
        "x86_64-darwin"
        "aarch64-darwin"
      ];
      forAllSystems = nixpkgs.lib.genAttrs systems;
      pkgsFor =
        system:
        import nixpkgs {
          inherit system;
          config.allowUnfreePredicate =
            pkg:
            builtins.elem (nixpkgs.lib.getName pkg) [
              "claude-code-patched"
              "claude-code-stock"
              "claude-code-catppuccin"
            ];
        };
    in
    {
      lib.mkPackages = pkgs: import ./nix/packages.nix { inherit pkgs; };
      overlays.default = final: _prev: self.lib.mkPackages final;
      homeManagerModules.default = import ./nix/home-manager.nix;

      packages = forAllSystems (
        system:
        let
          packages = self.lib.mkPackages (pkgsFor system);
        in
        packages // { default = packages.claude-code-patched; }
      );

      checks = forAllSystems (
        system:
        let
          pkgs = pkgsFor system;
          # Tests read files by paths relative to the repository root, so the
          # check runs them in a copy that keeps the repository layout.
          testSource = pkgs.lib.fileset.toSource {
            root = ./.;
            fileset = pkgs.lib.fileset.unions [
              ./pyproject.toml
              ./src
              ./tests
              ./nix/claude-code.nix
              ./nix/claude-code-stock.nix
              ./nix/claude-wrapper.nix
              ./nix/frozen-flags.nix
              ./nix/frozen-flags.sh
              ./nix/ccpatch-flags.sh
              ./nix/thinking_display.py
              ./plugin/.claude-plugin/plugin.json
              ./plugin/hooks
            ];
          };
        in
        {
          inherit (self.packages.${system})
            ccpatch
            ccpatch-plugin
            cc-openai-proxy
            claude-code-patched
            claude-code-stock
            claude-code-catppuccin
            ;
          unit-tests =
            pkgs.runCommand "ccpatch-tests"
              {
                nativeBuildInputs = [
                  (pkgs.python3.withPackages (ps: [
                    ps.pytest
                    ps.pytest-mock
                  ]))
                  pkgs.nodejs_24
                  pkgs.jq
                  pkgs.shfmt
                  pkgs.gawk
                ];
              }
              ''
                export HOME="$TMPDIR/home"
                mkdir -p "$HOME"
                cp -R ${testSource} source
                chmod -R u+w source
                cd source
                export PYTHONPATH="$PWD/src"
                pytest tests
                touch "$out"
              '';
        }
      );

      formatter = forAllSystems (system: (pkgsFor system).nixfmt);
      devShells = forAllSystems (
        system:
        let
          pkgs = pkgsFor system;
        in
        {
          default = pkgs.mkShell {
            packages = [
              pkgs.python3
              pkgs.uv
              pkgs.nodejs_24
              pkgs.nixfmt
              pkgs.shfmt
              pkgs.tmux
              pkgs.oxfmt
            ];
          };
        }
      );
    };
}
