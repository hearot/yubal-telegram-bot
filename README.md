<div align="center">

<img src="./assets/logo.svg" alt="" width="128" height="128">&nbsp;&nbsp;&nbsp;<img src="./assets/logo-sec.svg" alt="" width="128" height="128">

<h1>yubal-telegram-bot</h1>

**A Telegram bot that sends YouTube Music links to Yubal, or to yubal-sec.**

[![CI](https://img.shields.io/github/actions/workflow/status/hearot/yubal-telegram-bot/ci.yml?branch=master&style=flat-square&label=CI)](https://github.com/hearot/yubal-telegram-bot/actions/workflows/ci.yml) [![License: MIT](https://img.shields.io/badge/license-MIT-3aa99f?style=flat-square)](./LICENSE)

[Usage](#-usage) · [Navidrome](#navidrome) · [Self-hosting](#-self-hosting) · [yubal-sec](#-yubal-sec) · [Configuration](#%EF%B8%8F-configuration) · [Development](#%EF%B8%8F-development)

</div>

[Yubal](https://github.com/guillevc/yubal) is a self-hosted YouTube Music downloader. Send a link to this bot, and Yubal downloads it into your library. The music stays on your server. Telegram receives progress updates.

This unofficial bot supports Yubal 0.11.0 and [yubal-sec v0.11.0-sec.1](https://github.com/hearot/yubal-sec). It detects the server and its features automatically.

| Setup | What you can do |
| --- | --- |
| Yubal 0.11.0 | Download music, follow the queue and subscribe to playlists. |
| yubal-sec v0.11.0-sec.1 | Also use a restricted bot key, check library statistics and retry failed tracks. |
| yubal-sec with [Navidrome](#navidrome) | Choose smart playlists per subscription. With the optional worker, follow scans, request a rescan and open verified playlists. |

**Upgrading from 1.x?** [Set up administrators](#administrators) to keep using `/clear` and `/stopall`.

| You send | You get |
| --- | --- |
| A track | 🎵 A card with a button to download it |
| An album | 💿 A card with a button to download all of it |
| A playlist | 📃 A card with a button to download it and one to subscribe to it |
| A track opened from a playlist | 🎵 The card of the track, or 📃 the one of the whole playlist |

Links from YouTube (`youtube.com`, `youtu.be`) and YouTube Music work the same way.

## ✨ Usage

- **Download**: send up to 10 links in a message, then tap **⬇️ Download** on the cards you get. The card follows the download, and **⏹ Stop** stops it.
- Tap **🔔 Subscribe** to keep a playlist up to date. **Subscribe + download** also queues a download immediately, including for an existing subscription.
- Use `/queue` for current and recent downloads. `/status` checks Yubal, refreshes the list of supported features, and shows library scanning when available.
- With yubal-sec, `/library` shows tracks, albums, artists, missing files and tracks without lyrics or covers. The counts come from yubal-sec’s local index, which grows as you download music and sync subscriptions. A Navidrome scan leaves those counts unchanged.
- With yubal-sec, **Retry failed** starts a new job for just the retryable tracks. Use `/retry` to choose from the ten most recent retryable downloads, or `/retry ID` with a known job ID.

Cards distinguish a partial download from a complete one. They report whether Yubal preserved an existing playlist, what changed in the library and whether the import was scanned or verified. A completed scan alone does not confirm the playlist contents. Cards wait up to five minutes for a pending library import, including automatic retries after a failed scan. The bot uses one authenticated event stream for active cards and checks snapshots periodically. It falls back to polling if the stream fails.

### Administrators

**In 2.0, `/clear` and `/stopall` require administrator access.** By default nobody has it. All the commands below work only in a private chat with the bot.

1. Choose trusted users already in `ALLOWED_USERS`. Put their positive Telegram IDs in `ADMIN_USERS`, or use `ADMIN_USERS_FILE` (`adminUsersFile` on NixOS). Group IDs and users outside the allowlist prevent startup.
2. Restart the bot with the new settings. With Docker Compose, run `docker compose up -d` to apply changes to `.env`.
3. Run [`--setup-bot`](#setting-up-the-bot-on-telegram) again to refresh Telegram’s command menus.

For example, the following settings let both users download music and only the first manage the shared queue.

```dotenv
ALLOWED_USERS=123456789,987654321
ADMIN_USERS=123456789
```

| Command | Action |
| --- | --- |
| `/subscriptions` | Select a subscription to pause, resume, sync now or confirm removal. On supported servers, choose smart playlists per subscription. |
| `/subscribe URL [presets]` | Create a subscription. For example, append `never_played favorites rediscover` after the playlist URL to select all three smart playlists. Use `/subscriptions` to change existing choices. |
| `/sync` | Queue all enabled subscriptions. |
| `/rescan` | Queue an incremental scan when the [Navidrome worker](#navidrome) is enabled. |
| `/clear` | Remove finished jobs from the queue. Files stay in your library. |
| `/stopall` | Confirm before stopping all downloads, including other users’ jobs. |

Older servers keep their existing download and subscription features. The bot checks `/api/sec` for optional features and skips requests for features the server does not advertise.

### Navidrome

We recommend [Navidrome](https://www.navidrome.org/) with yubal-sec for [smart playlists](https://github.com/hearot/yubal-sec/blob/master/docs/navidrome.md) based on favorites and listening history. Basic downloads, subscriptions, library statistics and retries work with yubal-sec alone.

For automatic scans, configure the [optional worker](https://github.com/hearot/yubal-sec/blob/master/docs/navidrome-worker.md) on the server. Check `/status` after a sync. **Scanned** means the scan finished. **Verified** means the worker also matched one playlist by title and checked its tracks in order, including repeats.

To show **Open in Navidrome**, enable **Report Real Path** for the worker’s dedicated player, configure `NAVIDROME_MUSIC_ROOT` and an HTTPS `NAVIDROME_PUBLIC_URL` on the worker, then set `SHOW_NAVIDROME_LINKS=true` on the bot. Only verified playlist links appear, and only in private chats. The URL is sent to Telegram. Leave this option off (the default) to keep it private.

### Privacy and limits

The bot only talks to Telegram and Yubal. It needs no Navidrome credentials. Group members who can use the bot can see the shared queue and library statistics and create subscriptions with playlist buttons.

Some links cannot be downloaded by Yubal: mixes and radios, personal playlists (such as your liked music) and the pages of albums (`music.youtube.com/browse/…`). For an album, tap **Share → Copy link** in YouTube Music.

The bot only remembers in memory which downloads it is following. If you restart it, the downloads go on, but their cards are not updated anymore.

## 🚀 Self-hosting

First of all, you need a working [Yubal](https://github.com/guillevc/yubal#readme) or [yubal-sec](https://github.com/hearot/yubal-sec#readme) server, and a bot:

1. Create the bot by sending `/newbot` to [@BotFather](https://t.me/BotFather) and following the instructions to get a **token**.
2. Find the **Telegram IDs** of the people that may use the bot. If you do not know yours, your own bot can tell you: run it with `ALLOWED_USERS` set to `1` and `REPLY_TO_STRANGERS` set to `true`, then send `/start` to it. Once you have set your ID, set `REPLY_TO_STRANGERS` back to `false` and restart the bot.

Then run it in one of the following ways. The bot uses long polling, so it needs no domain and no open ports.

Run **one instance per token**: Telegram rejects concurrent polling.

> [!WARNING]
> Yubal has no password, so anyone who can reach it can use it: do not expose it to the Internet, or use [yubal-sec](#-yubal-sec), which has one. Whoever has the Telegram account of an allowed user can use it, too: turn on two-step verification.

### Docker Compose

```sh
git clone https://github.com/hearot/yubal-telegram-bot
cd yubal-telegram-bot
cp .env.example .env  # Then, set BOT_TOKEN and ALLOWED_USERS in .env
docker compose up -d
```

The bot joins the Docker network of Yubal, so Yubal does not need to publish its port for the bot: if you only want to open its web page from the same machine, publish it as `127.0.0.1:8000:8000`. The network is called `yubal_default` if Yubal was started with Docker Compose from a folder named `yubal`, and `yubal-sec_default` if yubal-sec was started from one named `yubal-sec`. If yours has another name (see `docker network ls`), set `YUBAL_NETWORK` in `.env`.

If Yubal is not in Docker, or is on another machine, remove the `networks` section from `docker-compose.yml` and set `YUBAL_URL` in `.env`: keep in mind that `127.0.0.1` is the container of the bot itself.

Read the logs using `docker compose logs -f`. To update the bot:

```sh
git pull
docker compose build --pull
docker compose up -d
```

### Nix

Run it directly, with [flakes](https://wiki.nixos.org/wiki/Flakes) enabled:

```sh
BOT_TOKEN="your token" ALLOWED_USERS="your ID" nix run github:hearot/yubal-telegram-bot
```

On NixOS, use the module to run it as a sandboxed systemd service:

```nix
{
  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-26.11";
    yubal-telegram-bot.url = "github:hearot/yubal-telegram-bot";
  };

  outputs = { nixpkgs, yubal-telegram-bot, ... }: {
    nixosConfigurations.my-host = nixpkgs.lib.nixosSystem {
      modules = [
        ./configuration.nix
        yubal-telegram-bot.nixosModules.default
        {
          services.yubal-telegram-bot = {
            enable = true;
            tokenFile = "/var/lib/secrets/yubal-telegram-bot-token";
            allowedUsersFile = "/var/lib/secrets/yubal-telegram-bot-users";
            # adminUsersFile = "/var/lib/secrets/yubal-telegram-bot-admins";
            # showNavidromeLinks = true;
            yubalUrl = "http://127.0.0.1:8000";
            # Only for yubal-sec with a login:
            # yubalApiKeyFile = "/var/lib/secrets/yubal-telegram-bot-api-key";
          };
        }
      ];
    };
  };
}
```

Use a separate file for the token, allowed Telegram IDs, optional [administrator IDs](#administrators) and optional API key. These files can be readable by root only. Keep the paths as quoted strings to avoid copying secrets into the Nix store. Secrets managed by [sops-nix](https://github.com/Mic92/sops-nix) or [agenix](https://github.com/ryantm/agenix) work, too.

### Python

Python 3.11 or later is required.

```sh
git clone https://github.com/hearot/yubal-telegram-bot
cd yubal-telegram-bot
python -m venv .venv
source .venv/bin/activate  # On Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m yubal_telegram_bot --token "your token" --allowed-users "your ID"
```

## 🔐 yubal-sec

Leave the bot’s `YUBAL_API_KEY` empty for Yubal or for yubal-sec with authentication disabled (`YUBAL_AUTH=off`). For yubal-sec v0.11.0-sec.1 with authentication enabled, use a [restricted bot key](https://github.com/hearot/yubal-sec#api-keys).

1. Generate a distinct random key of at least 32 characters without whitespace. Keep it separate from ordinary API keys, the worker’s import key and the Navidrome player key.
2. On the **server**, put that key alone in a file and set `YUBAL_BOT_KEY_FILE` to its path. With Compose, mount the file read-only into the `yubal` service and set the variable to its path inside the container. On NixOS, use `services.yubal.auth.botKeyFile`.
3. Give the **bot** the same key. With the supplied Compose file, set `YUBAL_API_KEY` in the bot’s `.env`. For Python, use `YUBAL_API_KEY_FILE`. For NixOS, use `services.yubal-telegram-bot.yubalApiKeyFile`.
4. Restart both services and run `/status`. If yubal-sec restricts host names with `YUBAL_ALLOWED_HOSTS`, include the name used in `YUBAL_URL` (usually `yubal` on Compose).

The restricted key lets the bot manage downloads and subscriptions, inspect library statistics and request scans. It cannot manage cookies or API keys, read logs or report scan results. To rotate or revoke it, update the server settings and restart the service.

Older versions of yubal-sec can use an ordinary key from **API keys** in the web interface or from `yubal-api keys create "telegram bot"` on the server. Save it when shown and give it to the bot as in step 3. After switching to a restricted key, revoke the old key in **API keys** or remove it from the server configuration.

The bot logs whether yubal-sec accepted the key. It sends the key only to the configured Yubal URL, using `Authorization: Bearer` or `X-API-Key` when the URL contains credentials for a reverse proxy.

## ⚙️ Configuration

| Option | Environment variable | Value |
| --- | --- | --- |
| `-t`, `--token` | `BOT_TOKEN` | The token of the bot |
| `-f`, `--token-file` | `BOT_TOKEN_FILE` | A file containing the token |
| `-u`, `--allowed-users` | `ALLOWED_USERS` | The Telegram IDs of the users, and of the groups, that may use the bot, separated by commas or spaces |
| `-U`, `--allowed-users-file` | `ALLOWED_USERS_FILE` | A file containing the IDs, where comments start with `#` |
| `--admin-users` | `ADMIN_USERS` | Allowed user IDs with [admin rights](#administrators) in private chats. Empty by default. |
| `--admin-users-file` | `ADMIN_USERS_FILE` | A file containing those IDs, using the same format as `ALLOWED_USERS_FILE`. |
| `--show-navidrome-links` | `SHOW_NAVIDROME_LINKS` | Send verified playlist links to Telegram in private chats. Defaults to `false`. |
| `-y`, `--yubal-url` | `YUBAL_URL` | The URL of Yubal, or of yubal-sec (by default, `http://127.0.0.1:8000`) |
| `-k`, `--yubal-api-key` | `YUBAL_API_KEY` | The [API key](#-yubal-sec) of yubal-sec (by default, none, as Yubal has no keys) |
| `-K`, `--yubal-api-key-file` | `YUBAL_API_KEY_FILE` | A file containing the API key |
| `--reply-to-strangers` | `REPLY_TO_STRANGERS` | Whether users that are not allowed are told their ID, in private, when they send `/start`: `true` or `false` (by default, `false`: they get no answer, as if the bot were unused) |
| `--allow-groups` | `ALLOW_GROUPS` | Whether the bot works in [groups](#groups): `true` or `false` (by default, `false`) |
| `--read-group-messages` | `READ_GROUP_MESSAGES` | Whether the bot sees all the messages in groups: `true` or `false` (by default, `false`) |
| `--bot-name` | `BOT_NAME` | The name of the bot, such as `yubal`. If it is empty or `false`, as by default, the name is not changed |
| `--bot-photo` | `BOT_PHOTO` | The photo of the bot: `default` for the logo of the server it talks to, `yubal` or `yubal-sec` for the logo of either, or the path of a JPEG image. If it is empty or `false`, as by default, the photo is not changed |
| `--setup-bot` | | Set up the bot on Telegram, then exit: see [below](#setting-up-the-bot-on-telegram) |

Command-line options take precedence over environment variables, and values take precedence over files. Other users of the same machine can see command-line options, so prefer the variables or a file on a shared server.

The URL of Yubal may have a path (`https://example.com/yubal`) and, if there is a reverse proxy asking for a password, the credentials to use (`https://user:password@example.com`).

### Setting up the bot on Telegram

There is no need to use @BotFather to customize the bot:

```sh
python -m yubal_telegram_bot --setup-bot  # With Python
docker compose run --rm bot --setup-bot   # With Docker Compose
```

This updates the name of the bot and its photo, if they are set, whether it can be added to groups and the list of commands, then it exits. Telegram remembers them, so run it again only after changing the configuration or updating the bot. It can be run while the bot is running.

Only the allowed users and groups see the list of commands, and only if they have already started the bot, or added it.

With `BOT_PHOTO` set to `default`, the bot asks the server whether it is Yubal or yubal-sec, then uses its logo: the teal one or the purple one. If the server cannot be reached, the photo is not changed. `yubal` and `yubal-sec` choose a logo without asking.

With Docker, a photo other than the logos has to be made available in the container:

```sh
docker compose run --rm -v "$PWD/photo.jpg:/photo.jpg:ro" -e BOT_PHOTO=/photo.jpg bot --setup-bot
```

### Groups

By default, the bot does not work in groups. To change it, set `ALLOW_GROUPS` to `true`, set up the bot as above and restart it. Then:

- If the ID of a group is in `ALLOWED_USERS`, **everyone in the group** may use the bot there.
- In the other groups, only the users in `ALLOWED_USERS` may.

The ID of a group is negative. If the link to one of its messages is `https://t.me/c/1234567890/5`, its ID is `-1001234567890`.

By default, Telegram only shows bots the commands and the replies to their messages, not the links sent to the group. To let the bot see them, either make it an administrator of the group, or set `READ_GROUP_MESSAGES` to `true`, set up the bot again, then remove it from the group and add it back.

## 🛠️ Development

With Nix, `nix develop` opens a shell with all the tools and `nix flake check` builds the bot and runs its tests. Otherwise, after the Python setup above:

```sh
pip install --group dev  # Requires pip 25.1 or later
pytest
ruff check .
ruff format .
```

Dependencies are declared in `pyproject.toml` and pinned, along with their hashes, in `requirements.txt`. To update them, use [uv](https://docs.astral.sh/uv/):

```sh
uv pip compile --universal --generate-hashes --python-version 3.11 --upgrade pyproject.toml -o requirements.txt
```

The Nix package takes the dependencies from nixpkgs: update them using `nix flake update`.

## 📄 License

Released under the [MIT License](./LICENSE). The logo is the one of [Yubal](https://github.com/guillevc/yubal), created by Guillermo Alfonso Varela Chouciño and released under the [MIT License](./assets/LICENSE), too; the one of [yubal-sec](https://github.com/hearot/yubal-sec) is the same, in another color.

---

<sub>For personal archiving only. Comply with YouTube's Terms of Service and applicable copyright laws.</sub>
