# Infron Free Model Monitor

A GitHub Actions monitor for the public Infron free-model catalog.

It checks **https://infron.ai/models?free=true** every day, compares the result with the previous snapshot, stores history in Git, and sends Telegram only when the free-model list changes.

## Features

- Daily check at **09:00 IST**.
- Detects newly added free models.
- Detects models removed from the free list.
- Detects display-name changes for the same model ID.
- **No Telegram message when nothing changed.**
- Optional **Sunday weekly summary**.
- Manual **Run workflow** button.
- `force_notify` option for testing Telegram.
- Keeps current snapshot plus up to 370 daily history records.
- Automatically commits data changes with `github-actions[bot]`.
- Uses a headless Chromium browser, which is safer for Infron's JavaScript marketplace than simple HTML regex scraping.
- Refuses to overwrite the previous snapshot if zero models are found.
- Uploads browser debug evidence when a scrape fails.

## Repository structure

```text
infron-free-model-monitor/
├── .github/workflows/monitor.yml
├── data/
│   ├── free_models.json
│   └── history.json
├── scripts/monitor.py
├── .gitignore
├── requirements.txt
└── README.md
```

## 1. Create your Telegram bot

1. Open Telegram and message **@BotFather**.
2. Run `/newbot`.
3. Copy the bot token.
4. Send at least one message to your new bot.
5. Find your numeric chat ID. One easy method is to open:

```text
https://api.telegram.org/bot<YOUR_BOT_TOKEN>/getUpdates
```

Look for `message.chat.id`.

## 2. Create the GitHub repository

Create an empty GitHub repository, for example:

```text
infron-free-model-monitor
```

Upload this repository's contents to it.

## 3. Add GitHub Actions secrets

Go to:

```text
Repository
→ Settings
→ Secrets and variables
→ Actions
→ Secrets
```

Create:

```text
TELEGRAM_BOT_TOKEN = your Telegram bot token
TELEGRAM_CHAT_ID   = your numeric Telegram chat ID
```

Do **not** put either value in the source code.

## 4. Weekly summary setting

Sunday summaries are enabled by default.

To disable them, create a GitHub Actions **Repository variable**:

```text
ENABLE_WEEKLY_SUMMARY = false
```

To enable them:

```text
ENABLE_WEEKLY_SUMMARY = true
```

Path:

```text
Repository
→ Settings
→ Secrets and variables
→ Actions
→ Variables
```

## 5. First run

Go to:

```text
Actions
→ Infron Free Models Monitor
→ Run workflow
```

For the first run, leave `force_notify` off.

The first successful run establishes the baseline. It intentionally does **not** announce every existing free model as "new".

## 6. Test Telegram

Run the workflow manually again with:

```text
force_notify = true
weekly_summary = no
```

You should receive a status message in Telegram even if the list has not changed.

## Normal daily behavior

At **09:00 IST** each day:

1. GitHub Actions launches Chromium.
2. Opens Infron's `?free=true` marketplace.
3. Loads lazy/infinite-scroll content.
4. Extracts canonical model IDs from model URLs.
5. Compares them with yesterday's snapshot.
6. Sends Telegram **only if something changed**.
7. Saves the latest snapshot/history.
8. Commits the data back to the repository.

Example change notification:

```text
🤖 Infron Free Model Monitor
📅 16 September 2026

📊 Free models: 18
🟢 Added: 2
🔴 Removed: 1
🔄 Renamed/details changed: 0

🟢 NEW FREE MODELS
• Example Model
  publisher/example-model

🔴 NO LONGER IN FREE LIST
• Old Model
  publisher/old-model
```

## Sunday behavior

Every Sunday, if `ENABLE_WEEKLY_SUMMARY=true`, Telegram also receives a short seven-day summary:

```text
📅 Infron Weekly Free-Model Summary
Week ending: 20 September 2026

Current free models: 18
🟢 Added this week: 3
🔴 Removed this week: 1
🔄 Renamed/changed: 0
```

The weekly message is sent even if Sunday itself has no model-list changes.

## Manual workflow controls

`force_notify`
: Sends a daily status message even when no changes exist. Useful for testing.

`weekly_summary = auto`
: Sends weekly summary only when it is Sunday and weekly summaries are enabled.

`weekly_summary = yes`
: Sends the weekly summary immediately during that manual run.

`weekly_summary = no`
: Suppresses the weekly summary for that manual run.

## Important safety behavior

The monitor will **not replace your last good snapshot with an empty list**. If Infron changes its website structure or fails to load, the workflow fails and uploads debug HTML/screenshot artifacts instead.

This prevents a temporary website problem from producing a false "all models removed" Telegram alert.

## Schedule

GitHub Actions cron uses UTC:

```yaml
- cron: "30 3 * * *"
```

`03:30 UTC` = `09:00 IST`.

## Change the daily time

For example, for 08:00 IST, use:

```yaml
- cron: "30 2 * * *"
```

Remember GitHub Actions scheduled workflows use UTC.
