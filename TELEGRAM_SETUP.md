# Telegram Bot Setup & Command Reference

> **Mode:** Research & Paper Trading Only (No real-money orders, no shell execution)

---

## 1. Configuration (`.env`)
1. Create a bot via `@BotFather` on Telegram and copy the bot token.
2. Find your numeric Telegram user ID and chat ID (e.g. via `@userinfobot`).
3. Add to `.env` (never commit `.env`):
   ```env
   TELEGRAM_BOT_TOKEN=<your-bot-token>
   TELEGRAM_ALLOWED_USER_IDS=<your-user-id>
   TELEGRAM_ALLOWED_CHAT_IDS=<your-chat-id>
   ```

## 2. Command Reference

| Command | Description | Confirmation Required? |
| :--- | :--- | :---: |
| `/start` | Initialize authorized bot session | No |
| `/status` | Engine, market data, halt state & AI health | No |
| `/budget` | View daily capital, available & reserved INR | No |
| `/budget <amount> confirm` | Update opening daily capital (when flat) | **Yes** |
| `/risk` | View risk/trade % and max daily loss | No |
| `/risk <pct> confirm` | Update forward risk % per trade (`0 < pct <= 5.0`) | **Yes** |
| `/positions` | Active positions & unrealized P&L | No |
| `/signals` | Current valid research opportunities | No |
| `/pnl` | Realized, unrealized P&L, charges & remaining daily risk | No |
| `/ai` | AI model, health, requests used & token usage | No |
| `/pause` | Suspend new entry signals (exit monitoring stays active) | No |
| `/resume` | Resume entry signals after daily-loss eligibility check | No |
| `/report` | Daily research trading summary | No |
| `/help` | List all commands | No |

## 3. Security Rules
* Unauthorized `user_id` or `chat_id` requests and callbacks are rejected immediately.
* Callback IDs are persisted in `processed_callbacks` (SQLite WAL) to block duplicate/replayed button clicks.
* Upstox tokens, Antigravity credentials, and shell commands are never exposed or executable via Telegram.
