self:
{
  config,
  lib,
  pkgs,
  ...
}:

let
  cfg = config.services.yubal-telegram-bot;
in
{
  options.services.yubal-telegram-bot = {
    enable = lib.mkEnableOption "yubal-telegram-bot, a Telegram bot that sends YouTube Music links to Yubal";

    package = lib.mkOption {
      type = lib.types.package;
      default = self.packages.${pkgs.stdenv.hostPlatform.system}.default;
      defaultText = lib.literalMD "the `default` package of this flake";
      description = "The yubal-telegram-bot package to use.";
    };

    tokenFile = lib.mkOption {
      type = lib.types.externalPath;
      example = "/run/secrets/yubal-telegram-bot-token";
      description = ''
        File containing the Telegram bot token. It is read by systemd, so that
        it may be readable by root only, and must not be in the Nix store.
      '';
    };

    allowedUsersFile = lib.mkOption {
      type = lib.types.externalPath;
      example = "/run/secrets/yubal-telegram-bot-users";
      description = ''
        File containing the numeric Telegram IDs of the users that may use the
        bot, separated by commas, spaces or new lines. Comments start with `#`.
        It is read by systemd, like the one of the token.
      '';
    };

    adminUsersFile = lib.mkOption {
      type = lib.types.nullOr lib.types.externalPath;
      default = null;
      description = ''
        File containing allowed private user IDs for queue, subscription and
        library administration. By default no users have this access.
      '';
    };

    showNavidromeLinks = lib.mkOption {
      type = lib.types.bool;
      default = false;
      description = "Send verified HTTPS playlist links to Telegram in private chats.";
    };

    yubalUrl = lib.mkOption {
      type = lib.types.str;
      default = "http://127.0.0.1:8000";
      example = "http://192.0.2.1:8000";
      description = ''
        URL of Yubal. Do not put a password in it: it would be in the Nix store,
        which is readable by everyone.
      '';
    };

    yubalApiKeyFile = lib.mkOption {
      type = lib.types.nullOr lib.types.externalPath;
      default = null;
      example = "/run/secrets/yubal-telegram-bot-api-key";
      description = ''
        File containing the API key of yubal-sec, the fork of Yubal with a
        login. Yubal itself needs none. It is read by systemd, like the one of
        the token.
      '';
    };

    replyToStrangers = lib.mkOption {
      type = lib.types.bool;
      default = false;
      description = ''
        Whether to tell the users that are not allowed their Telegram ID when
        they send `/start`. Otherwise, they get no answer at all.
      '';
    };

    allowGroups = lib.mkOption {
      type = lib.types.bool;
      default = false;
      description = ''
        Whether the bot works in groups: the ones in the file of the allowed users
        may use it as a whole, while in the other ones only the allowed users may.
        To let the bot be added to groups, run it with `--setup-bot`, too.
      '';
    };
  };

  config = lib.mkIf cfg.enable {
    systemd.services.yubal-telegram-bot = {
      description = "Telegram bot that sends YouTube Music links to Yubal";
      wantedBy = [ "multi-user.target" ];
      wants = [ "network-online.target" ];
      after = [ "network-online.target" ];

      # A rejected token or a wrong list of users does not fix itself: give up.
      startLimitBurst = 5;
      startLimitIntervalSec = 300;

      environment = {
        BOT_TOKEN_FILE = "%d/token";
        ALLOWED_USERS_FILE = "%d/users";
        SHOW_NAVIDROME_LINKS = lib.boolToString cfg.showNavidromeLinks;
        YUBAL_URL = cfg.yubalUrl;
        REPLY_TO_STRANGERS = lib.boolToString cfg.replyToStrangers;
        ALLOW_GROUPS = lib.boolToString cfg.allowGroups;
      }
      // lib.optionalAttrs (cfg.adminUsersFile != null) {
        ADMIN_USERS_FILE = "%d/admins";
      }
      // lib.optionalAttrs (cfg.yubalApiKeyFile != null) {
        YUBAL_API_KEY_FILE = "%d/api-key";
      };

      serviceConfig = {
        ExecStart = lib.getExe cfg.package;
        LoadCredential = [
          "token:${cfg.tokenFile}"
          "users:${cfg.allowedUsersFile}"
        ]
        ++ lib.optional (cfg.adminUsersFile != null) "admins:${cfg.adminUsersFile}"
        ++ lib.optional (cfg.yubalApiKeyFile != null) "api-key:${cfg.yubalApiKeyFile}";
        Restart = "on-failure";
        RestartSec = 10;

        DynamicUser = true;
        CapabilityBoundingSet = "";
        LockPersonality = true;
        MemoryDenyWriteExecute = true;
        NoNewPrivileges = true;
        PrivateDevices = true;
        PrivateUsers = true;
        ProcSubset = "pid";
        ProtectClock = true;
        ProtectControlGroups = true;
        ProtectHome = true;
        ProtectHostname = true;
        ProtectKernelLogs = true;
        ProtectKernelModules = true;
        ProtectKernelTunables = true;
        ProtectProc = "invisible";
        ProtectSystem = "strict";
        RestrictAddressFamilies = [
          "AF_INET"
          "AF_INET6"
          "AF_UNIX"
        ];
        RestrictNamespaces = true;
        RestrictRealtime = true;
        SystemCallArchitectures = "native";
        SystemCallFilter = [
          "@system-service"
          "~@privileged"
        ];
        UMask = "0077";
      };
    };
  };
}
