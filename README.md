# Exam alert bot

Checks the pages in `sources.json` every 6 hours and sends new links to your Telegram.

## Setup (about 15 minutes)

1. In Telegram, open @BotFather, send `/newbot`, and copy the token it gives you.
2. Open your new bot and send it any message.
3. In a browser, open `https://api.telegram.org/bot<TOKEN>/getUpdates` (put your token in place of `<TOKEN>`).
   Your chat ID is the number after `"chat":{"id":`.
4. Create a **private** repository on github.com and add `monitor.py`, `sources.json` and `README.md`.
5. Add the workflow with "Add file > Create new file", name it `.github/workflows/check.yml`, and paste the contents.
6. In the repository: Settings > Secrets and variables > Actions > New repository secret.
   Add `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID`.
7. Actions tab > Exam alerts > Run workflow.

The first message lists which sites worked (✅) and which failed (❌).

## Changing what it watches

Edit `sources.json`. `keywords` is optional: without it, every new link on the page is sent.

## Limits

- It detects new or renamed links. A change inside an existing PDF or plain text on a page is not detected.
- Some government sites block foreign servers or have certificate problems; these show as ❌.
- GitHub may run scheduled jobs late. Do not rely on this alone for deadlines.
