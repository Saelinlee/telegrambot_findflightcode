# Deployment guide: Vercel + Neon (free, always on)

Telegram sends each message to Vercel (webhook); the bot handles it, replies, and goes idle.
Invites, usage counts and cooldowns live in Neon (Postgres). Both free plans are enough.

```
Telegram ──(secret header)──▶ Vercel  /api/telegram  ──▶ AeroAPI · adsb.fi
                                     │
                                     └──▶ Neon Postgres (invites, usage, cooldowns, cache)
```

---

## 0. What you need
- GitHub account, Vercel account (sign up with GitHub), Neon account (no card needed)
- Your existing `AEROAPI_KEY` and `TELEGRAM_BOT_TOKEN`

## 1. Create the secrets (on your computer)
```powershell
python -m pip install -r requirements.txt
python bot_admin.py secrets
```
Use `python -m pip`, not `pip`: with Anaconda installed, `pip` can install into a different Python.

Put the printed `INVITE_CODE` and `WEBHOOK_SECRET` into `.env`.
The invite code needs at least 6 characters. You can choose your own, but make it a
**random mix, not a word or name** (avoid things like `scoot1`, flight numbers or your friend's name).

## 2. Neon database
1. In Neon, click **New Project** → Region: **AWS Asia Pacific (Singapore)**.
2. On the project page, click **Connect** and copy the connection string **with connection pooling on**
   (the host contains `-pooler` and it ends with `?sslmode=require...`).
3. Add `DATABASE_URL=<copied value>` to `.env`, then create the tables:
   ```powershell
   python bot_admin.py init-db
   ```
   Success looks like `Tables ready: authorized_chats, cooldowns, ...`.
   If you see `No module named 'psycopg'`, run `python -m pip install -r requirements.txt` from step 1 again.

## 3. Push to a private GitHub repository
```powershell
git init
git add .
git status            # .env must NOT be in the list (.gitignore blocks it)
git commit -m "Flight tracker bot"
```
Create a **Private** repository on GitHub, then run the `git remote add` and `git push` commands it shows.

## 4. Deploy on Vercel
1. Vercel → **Add New → Project** → **Import** the repository.
   It is detected as FastAPI automatically (`app` in `app.py`).
2. Under **Environment Variables**, add the values from `.env` one by one:
   - `AEROAPI_KEY`, `TELEGRAM_BOT_TOKEN`, `DATABASE_URL`, `INVITE_CODE`, `WEBHOOK_SECRET`
     → tick **Sensitive**, environment **Production only**
   - The limit settings (`REFRESH_COOLDOWN_SEC`, etc.) can be skipped to use the defaults.
3. Click **Deploy**. When it finishes, open `https://<project>.vercel.app/` and check that it shows `{"ok":true}`.
   (`vercel.json` runs the function in Singapore, `sin1`, next to the Neon database.)

## 5. Connect Telegram to Vercel
1. **First stop `python bot.py` on your computer** (Ctrl+C). Both cannot receive messages at the same time.
2. Register the webhook:
   ```powershell
   python bot_admin.py set-webhook https://<project>.vercel.app
   ```
   Success shows `Webhook set.`, `Pending updates: 0` and no error.

## 6. Invite again and test
- Old invites were stored in a file on your laptop, so the new database doesn't have them.
  Open this once on each phone: `https://t.me/<bot_username>?start=<INVITE_CODE>`
- Send `160`, `going jakarta now` and `china`, and try the Refresh and Live location buttons.
- If something fails, check the Vercel project → **Logs**, and `Last error` in `python bot_admin.py webhook-info`.

---

## Security checklist

| # | What | How it is covered |
|---|---|---|
| 1 | Block fake requests | Every request must carry `WEBHOOK_SECRET`, which only Telegram knows, in a header. Otherwise 403 and nothing runs (built into the code) |
| 2 | Keep strangers out | Random invite code of 6+ characters (the generator makes 8), compared in a timing-safe way. Chats without an invite get no reply (built in) |
| 3 | Store secrets safely | In Vercel environment variables, **Sensitive + Production only**. `.env` is excluded by `.gitignore`, and the repository is **Private** |
| 4 | Preview URLs | Vercel's default Standard Protection guards preview deployments. **Do not turn protection on for Production**, or Telegram cannot get in. Previews have no secrets, so they reject every request anyway |
| 5 | Fewer entry points | FastAPI's automatic docs (`/docs`, `/openapi.json`) are off. Only `/` and `/api/telegram` are open |
| 6 | Limit what Telegram sends | The webhook accepts only `message` and `callback_query` (set by `set-webhook`) |
| 7 | No double processing or cost spikes | Each update ID is handled once. Daily and monthly limits and the 5-minute cooldown are counted atomically in the database (tested: still exact with 20 requests at once) |
| 8 | Encrypted database connection | `sslmode=require` in the Neon connection string; the settings check warns if it's missing |
| 9 | No personal data in logs | Message text is never logged; library logs that would show the bot token are switched off |

**If a value leaks**
- Bot token: BotFather → `/revoke` → put the new token in Vercel and redeploy → run `set-webhook` again
- `WEBHOOK_SECRET`: make a new one with `secrets`, put it in Vercel and redeploy → run `set-webhook` again
- `DATABASE_URL`: Neon → Roles → reset the password → replace with the new connection string
- AeroAPI key: create a new key at FlightAware, then delete the old one

---

## Testing changes locally later
```powershell
python bot_admin.py delete-webhook   # pause the webhook
python bot.py                        # run locally against the same Neon database (Ctrl+C to stop)
python bot_admin.py set-webhook https://<project>.vercel.app   # reconnect
```
Pushing code to GitHub makes Vercel redeploy automatically. The webhook stays as it is.

## Good to know
- **First reply after a quiet spell:** Vercel and Neon need to wake up, so it can take a few seconds.
- **Usage:** send `/usage` to the bot, or run `python bot_admin.py usage`.
- **Cost:** Vercel Hobby and Neon Free are both $0. The limits keep AeroAPI within its $5 monthly free allowance.