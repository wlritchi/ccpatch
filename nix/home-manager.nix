{
  config,
  lib,
  pkgs,
  ...
}:

let
  cfg = config.programs.ccpatch;
  packages = import ./packages.nix { inherit pkgs; };
  authFile =
    if pkgs.stdenv.hostPlatform.isDarwin then
      "${config.home.homeDirectory}/Library/Application Support/cc-openai-proxy/auth-token"
    else
      "${config.xdg.stateHome}/cc-openai-proxy/auth-token";
  command = [
    "${cfg.proxy.package}/bin/cc-openai-proxy"
    "--host"
    "127.0.0.1"
    "--port"
    "17780"
    "--auth-token-file"
    authFile
  ];
in
{
  options.programs.ccpatch = {
    enable = lib.mkEnableOption "patched Claude Code and its compatibility proxy";
    flavor = lib.mkOption {
      type = lib.types.enum [
        "patched"
        "stock"
      ];
      default = "patched";
      description = ''
        Which Claude Code build to install: `patched`, the pinned release with
        the ccpatch patch sets, or `stock`, the unmodified upstream executable
        with the ccpatch mods.
      '';
    };
    package = lib.mkOption {
      type = lib.types.package;
      default =
        if cfg.flavor == "stock" then packages.claude-code-stock else packages.claude-code-patched;
      defaultText = lib.literalExpression ''
        if flavor == "stock" then claude-code-stock else claude-code-patched
      '';
      description = "Claude Code package. The default follows `flavor`.";
    };
    proxy = {
      enable = lib.mkOption {
        type = lib.types.bool;
        default = cfg.flavor == "patched";
        defaultText = lib.literalExpression ''flavor == "patched"'';
        description = ''
          Run the local compatibility proxy as a user service. The stock build
          does not use the proxy, so the default is off for it.
        '';
      };
      package = lib.mkOption {
        type = lib.types.package;
        default = packages.cc-openai-proxy;
        description = "Compatibility proxy package.";
      };
      environment = lib.mkOption {
        type = lib.types.attrsOf lib.types.str;
        default = { };
        description = "Proxy settings. Use credential file paths, not secret values.";
      };
    };
    frozenFlags = {
      enable = lib.mkEnableOption ''
        the frozen flag cache. The `claude` wrapper stops remote flag fetches,
        turns off Claude Code telemetry (`DISABLE_TELEMETRY`), and merges
        `overrides` into the cached flags before each start. OpenTelemetry
        export is not affected'';
      overrides = lib.mkOption {
        type = lib.types.attrsOf lib.types.anything;
        default = { };
        example = {
          tengu_bg_low_mem_mb = 0;
        };
        description = "Remote feature flag values to keep, by flag name.";
      };
      maxAgeDays = lib.mkOption {
        type = lib.types.ints.unsigned;
        default = 14;
        description = "Warn at start when the flag snapshot is older than this. 0 turns the warning off.";
      };
    };
  };

  config = lib.mkIf cfg.enable {
    home.packages = [
      cfg.package
      cfg.proxy.package
    ];

    xdg.configFile."ccpatch/flag-overrides.json" = lib.mkIf cfg.frozenFlags.enable {
      text = builtins.toJSON cfg.frozenFlags.overrides;
    };
    home.sessionVariables = lib.mkIf cfg.frozenFlags.enable {
      CCPATCH_FROZEN_FLAGS_FILE = "${config.xdg.configHome}/ccpatch/flag-overrides.json";
      CCPATCH_FROZEN_FLAGS_MAX_AGE_DAYS = toString cfg.frozenFlags.maxAgeDays;
    };

    systemd.user.services.cc-openai-proxy =
      lib.mkIf (cfg.proxy.enable && pkgs.stdenv.hostPlatform.isLinux)
        {
          Unit.Description = "Claude Code compatibility proxy";
          Service = {
            Type = "simple";
            ExecStart = lib.escapeShellArgs command;
            Environment = lib.mapAttrsToList (name: value: "${name}=${value}") cfg.proxy.environment;
            UMask = "0077";
            Restart = "on-failure";
            RestartSec = 1;
          };
          Install.WantedBy = [ "default.target" ];
        };

    launchd.agents.cc-openai-proxy = lib.mkIf (cfg.proxy.enable && pkgs.stdenv.hostPlatform.isDarwin) {
      enable = true;
      config = {
        ProgramArguments = command;
        EnvironmentVariables = cfg.proxy.environment;
        Umask = 63;
        RunAtLoad = true;
        KeepAlive = true;
        ProcessType = "Background";
        ThrottleInterval = 1;
        StandardOutPath = "${config.home.homeDirectory}/Library/Logs/cc-openai-proxy.log";
        StandardErrorPath = "${config.home.homeDirectory}/Library/Logs/cc-openai-proxy.log";
      };
    };
  };
}
