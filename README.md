# Life Tracker Telegram Bot

Track activities, breaks, sleep and daily habits through Telegram. The bot stores
records in SQLite and offers history summaries, session editing and weekly wage
estimates. Tracking works without a Firebase account.

[Watch a demo](https://youtu.be/ZC8XmMDusQ4) · [Sync logic](src/bot/services/firestore_sync_service.py) · [Regression tests](tests/test_startup_and_sync.py)

## Run locally

Use Python 3.12 or 3.13. From the repository root, create a virtual environment
and install the dependencies.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

Set `BOT_TOKEN` in the process environment or in a private `.env` at the repository
root. Keep the token out of version control. Review the timezone and database
location in `config/settings.yaml`. Customize the activity menu in
`config/activities.json`.

```bash
python -m src.bot.main
```

Startup creates the SQLite database and applies pending SQL migrations in order.
Each migration and its entry in the migration history commit together. Back up
an existing database before upgrading.

Open a private chat with the bot. Use `/menu` to log an activity, `/history` to
review a date range, `/records` to inspect or edit a session, and `/wage` to
estimate pay. Set `HOURLY_WAGE` to your hourly rate to enable wage estimates.

## Optional Firestore sync

**A sync reconciles activity records and deletions for all users in both
directions.** It can change the local database and the remote collection.
Only enable it on a deployment where all users expect this.

1. Set `OWNER_USER_ID` to the owner's positive numeric Telegram user ID.
2. Store the Firebase service-account file outside version control. Set
   `FIREBASE_CREDENTIALS` to its absolute path or a path relative to the
   repository root.
3. Restart the bot. The owner can initiate sync from the main `/records` menu
   in a private chat. No other account or group chat can trigger it.

Leave `OWNER_USER_ID` unset to disable sync. A missing or invalid owner ID
disables the action even for old buttons.

## Offline tests

```bash
python -m unittest discover -s tests -v
```

The tests use real migrations and temporary SQLite databases. Telegram,
Firestore and startup settings are mocked. No credentials or live connections
are required.
