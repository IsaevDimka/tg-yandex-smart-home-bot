<img src="avatar.jpg" width="112" alt="Home Remote">

# Home Remote for Yandex Smart Home

[Live demo](https://isaevdimka.github.io/tg-yandex-smart-home-bot/) · [Инструкция](GUIDE.ru.md) · [Roadmap](ROADMAP.md) · [Feedback](https://github.com/IsaevDimka/tg-yandex-smart-home-bot/issues)

[Open the hosted Telegram bot](https://t.me/YandexSmartHome_Bot) or run your own instance. This independent project uses the Yandex IoT API and Telegram buttons. No language model or AI service is required.

<img src="dashboard.png" width="320" alt="Example home summary"> <img src="light.png" width="320" alt="Example light controls">

*Menu previews rendered from the bot with test data. Telegram styling varies by client.*

## Connect a home

1. Set up your devices and rooms in Home with Alice.
2. Open a private chat, send `/start` and choose **Connect Yandex**.
3. Open [Yandex device authorization](https://ya.ru/device), enter the code shown in your chat and grant access to the account that owns your home. Keep the code private. The home menu opens automatically.
4. Choose **Rooms** and a device. Use 🟢 or ⚫ for power and ☆ to save favorites. Available controls depend on the capabilities reported by Yandex. Station phrases require a preconfigured Yandex scenario.
5. Under **Scenes**, run a Yandex scenario or save current device settings. Review which devices are connected before restoring a whole-home snapshot. Under **Automations**, select a daily time or sensor change and the scene to run. Set your UTC offset in **Settings** (default UTC+3).
6. Open **Sensors & history** to enable alerts per sensor, view the last 30 changes as a text chart, check battery and energy readings, or download up to 50,000 recent changes as CSV. Quiet hours default to 23–08. Polling is approximately once a minute. Short events and schedules during downtime can be missed. Do not rely on this bot for emergency notifications.

Use `/help` for instructions, `/language` for English or Russian and `/start` to refresh a menu after 15 minutes.

## Home overview and rules

The home menu summarizes reported temperatures, humidity, power, lights, sockets and low batteries. Favorites open device controls. House selection filters rooms, favorites and new snapshots where Yandex provides household IDs. Sensors and scenarios remain account-wide.

Use Settings to enable a six-digit PIN for manual commands and rule edits. Automatic actions run unattended. Set a UTC offset and optional city coordinates for sunrise or sunset. Rules support numeric threshold crossings, AND/OR conditions, weekdays, time windows, delayed execution, repeats until midnight and a follow-up scenario. Use a disposable light for testing.

Choose a sensor to inspect change samples over 1, 7 or 30 days. Charts use up to 20,000 recent records. The average is sample-based. Set a per-kWh rate to estimate cost from cumulative meter increments. Optional daily readings enable a 365-day view going forward. Disable the option to erase daily readings. Digests run at 09:00 and 20:00, with a weekly summary on Mondays at 10:00. Quiet hours suppress delivery.

## Self-host

Install Docker with Compose. Create a Telegram bot with [BotFather](https://t.me/BotFather). Register your own [Yandex OAuth app](https://oauth.yandex.ru/) with device code support and permissions `iot:view` and `iot:control`. Each instance needs its own Telegram token.

```sh
git clone https://github.com/IsaevDimka/tg-yandex-smart-home-bot.git
cd tg-yandex-smart-home-bot
umask 077
cp .env.example .env
openssl rand -base64 32 | tr '+/' '-_'
openssl rand -hex 32
```

Set DATA_KEY to the first generated value and POSTGRES_PASSWORD to the second. Fill in TELEGRAM_BOT_TOKEN, YANDEX_CLIENT_ID and YANDEX_CLIENT_SECRET in .env. Keep a private backup of the key and database together. Losing the key makes existing records unreadable.

```sh
docker compose up -d --build
docker compose logs --tail 20 bot
docker compose run --rm --no-deps bot python -Bm unittest -v
```

Run one polling instance per token. No inbound ports are required. The optional branding.py script overwrites the Telegram profile. Customize it and avatar.jpg before running it.

## Privacy

The operator can access your home through the granted permissions. Use an instance you trust. Telegram IDs, sensor identifiers and timestamps are stored in PostgreSQL. OAuth tokens, account settings and readings are encrypted with Fernet. Redis holds temporary menu actions for up to 15 minutes. History expires after 30 days with hourly cleanup. Use `/delete` and confirm to remove your account, automations and history. Revoke the grant separately in Yandex ID. Telegram messages and downloaded exports are outside the bot database.

MIT license. This project is independent of Yandex and Telegram.


## Operations

Set ADMIN_ID to your numeric Telegram ID to enable aggregate account, sample and process error counts via /admin. No third-party analytics are used. The bot health check verifies both polling loops via Redis. Run ./backup.sh daily from the project directory for local PostgreSQL archives with seven-day rotation. Keep the encryption key separately. Hosted backups expire within seven days. The local archive check reads the dump but does not restore a new cluster.

The release workflow publishes a container to ghcr.io/isaevdimka/tg-yandex-smart-home-bot on GitHub releases or manual dispatch. The static landing page is served exclusively by GitHub Pages from main /docs.
