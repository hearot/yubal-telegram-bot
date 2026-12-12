<div align="center">

<img src="./assets/logo.svg" alt="" width="128" height="128">&nbsp;&nbsp;&nbsp;<img src="./assets/logo-sec.svg" alt="" width="128" height="128">

<h1>yubal-telegram-bot</h1>

**A Telegram bot that sends YouTube Music links to Yubal, or to yubal-sec.**

[![CI](https://img.shields.io/github/actions/workflow/status/hearot/yubal-telegram-bot/ci.yml?branch=master&style=flat-square&label=CI)](https://github.com/hearot/yubal-telegram-bot/actions/workflows/ci.yml) [![License: MIT](https://img.shields.io/badge/license-MIT-3aa99f?style=flat-square)](./LICENSE)

[Usage](#-usage) · [Self-hosting](#-self-hosting) · [yubal-sec](#-yubal-sec) · [Configuration](#%EF%B8%8F-configuration) · [Development](#%EF%B8%8F-development)

</div>

[Yubal](https://github.com/guillevc/yubal) is a self-hosted YouTube Music downloader. Send a link to this bot, and Yubal downloads it into your library. The files stay there: they are **not** sent to Telegram.

The bot works with Yubal and with [yubal-sec](https://github.com/hearot/yubal-sec), its fork with a login and API keys, in the same way: it finds out by itself which one it is talking to.

> [!NOTE]
> This is an unofficial project, not affiliated with Yubal. It was made for Yubal 0.11.0 and yubal-sec v0.11.0-sec.

| You send | You get |
| --- | --- |
| A track | 🎵 A card with a button to download it |
| An album | 💿 A card with a button to download all of it |
| A playlist | 📃 A card with a button to download it and one to subscribe to it |
| A track opened from a playlist | 🎵 The card of the track, or 📃 the one of the whole playlist |

Links from YouTube (`youtube.com`, `youtu.be`) and YouTube Music work the same way.

## ✨ Usage

- **Download**: send up to 10 links in a message, then tap **⬇️ Download** on the cards you get. The card follows the download, and **⏹ Stop** stops it.
- **Subscribe**: tap **🔔 Subscribe** on the card of a playlist. From then on, Yubal downloads its new tracks, too.
- **Look at the queue**: send `/queue` to see the downloads of Yubal.
- **Clear the queue**: send `/clear` to remove the ended downloads from the list. The files stay in your library.
- **Stop everything**: send `/stopall`, then confirm, to stop all the downloads, including the ones started by others.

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

The token file contains nothing but the token, the one of the users contains the Telegram IDs, and the one of the API key, if any, nothing but the key. They may be readable by root only. Keep them strings: a file in the Nix store would be readable by everyone. Secrets managed by [sops-nix](https://github.com/Mic92/sops-nix) or [agenix](https://github.com/ryantm/agenix) work, too.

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

[yubal-sec](https://github.com/hearot/yubal-sec) is a fork of Yubal that asks for a password, or for an **API key**, before doing anything. To use the bot with it, give the bot a key of its own:

1. Create the key. Either open the web interface of yubal-sec, log in and go to **API keys**, or run this on its machine:

   ```sh
   docker compose exec yubal yubal-api keys create "telegram bot"  # With Docker Compose
   sudo yubal-api keys create "telegram bot"                       # On NixOS
   ```

   The key, which starts with `yubal_`, is shown only once. A key chosen by you works, too: one of those set in the `YUBAL_API_KEY` of yubal-sec, 32 characters or more, or in its `auth.apiKeyFile` on NixOS.

2. Give it to the bot in one of these ways, then restart it:

   ```sh
   YUBAL_API_KEY=yubal_…                                   # In .env, with Docker Compose
   python -m yubal_telegram_bot --yubal-api-key "yubal_…"  # With Python
   services.yubal-telegram-bot.yubalApiKeyFile = "/var/lib/secrets/yubal-telegram-bot-api-key";  # On NixOS
   ```

When it starts, the bot says in its logs what it found: Yubal, yubal-sec that accepted the key, or yubal-sec that asks for one or refused it. In the last case, the users are told so when they send a link.

Nothing has to be set for Yubal itself, nor for yubal-sec when its login is turned off (`YUBAL_AUTH=off`): leave the key empty. To tell the two apart, the bot asks for `/api/sec`, which only yubal-sec answers to. The key is sent to the URL of Yubal and nowhere else, as an `Authorization: Bearer` header, or as `X-API-Key` when the URL has the credentials of a reverse proxy in it. It is never written in the logs.

If yubal-sec only answers to some names (`YUBAL_ALLOWED_HOSTS`), add the one in the URL of the bot to them: `yubal`, with Docker Compose. Without a login and without that list, it only answers to IP addresses and to names without dots, such as `yubal`.

To take the access away from the bot, revoke its key in the web interface of yubal-sec or, if you chose it, remove it from the settings of yubal-sec.

## ⚙️ Configuration

| Option | Environment variable | Value |
| --- | --- | --- |
| `-t`, `--token` | `BOT_TOKEN` | The token of the bot |
| `-f`, `--token-file` | `BOT_TOKEN_FILE` | A file containing the token |
| `-u`, `--allowed-users` | `ALLOWED_USERS` | The Telegram IDs of the users, and of the groups, that may use the bot, separated by commas or spaces |
| `-U`, `--allowed-users-file` | `ALLOWED_USERS_FILE` | A file containing the IDs, where comments start with `#` |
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
