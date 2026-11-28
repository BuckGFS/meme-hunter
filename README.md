# 🎯 Meme Hunter

Finds internet memes early and ranks them as Roblox game opportunities. No API keys for AI are needed: the AI work runs on your Claude plan.

## How it works

Two jobs share one Supabase database.

**1. Scan: GitHub Actions, every 4 hours, no AI**
- **Collect:** pulls fresh items from Reddit (rising + top-of-day in meme subs, r/OutOfTheLoop and others), YouTube (recent uploads by views), Google Trends ("Trending now"), Know Your Meme (newest + homepage) and Wikipedia (articles that suddenly entered the daily top 1000).
- **Measure:** for every trend it measures cross-platform spread (searches Reddit and YouTube by name), Wikipedia daily views, and **Roblox's own game search** (visits, players online, likes, creation date of each matching game).
- **Score:** calculates freshness and momentum from that data, combines them with the analyst's judgment scores into the 100-point total, and saves a history snapshot.
- **Queue and alert:** marks trends that need a new or updated report, with their measured evidence, and sends Discord alerts.

**2. Analyst: a scheduled Claude task on your claude.ai plan, twice a day (01:23 and 13:23 UTC)**
- It runs in the Claude Code conversation where Meme Hunter was built, because that conversation has the Supabase connection. Keep that conversation; don't archive it.
- Groups new items into trends across platforms and drops non-memes.
- For the queued trends, researches the meme on the live web, checks Roblox competition, scores it with written reasons, and writes three game concepts.
- When it's done, it starts a scan, so scores and alerts update right away.
- The exact instructions it follows are in [`ANALYST.md`](ANALYST.md).

**Score weights:** freshness 20, momentum 20, game potential 20, playability 15, viral 10, competition 10, monetization 5.

**Labels in the dashboard:** **measured** = collected from a platform · **verified** = a source states it · **AI estimate** = inferred · **AI judgment** = Claude's assessment with its reason.

## What's in this repo

| Path | What it is |
|---|---|
| `hunter/sources.py` | One function per data source. Add a platform = add a function + list it in `SOURCES`. |
| `hunter/score.py` | Freshness, momentum, breakout detection, weighted total |
| `hunter/run.py` | The scan: collection, measurement, Roblox checks, scoring, analysis queue, Discord alerts |
| `ANALYST.md` | Instructions the scheduled Claude analyst session follows |
| `docs/index.html` | The dashboard (served by GitHub Pages) |
| `schema.sql` | Database schema (already applied to your Supabase project) |
| `test_pipeline.py` | Offline end-to-end test (runs before every scan) |

## Setup (one time, ~15 minutes)

The Supabase project **meme-hunter** (organization NikkosCode) already exists with the schema applied, and the analyst session is scheduled.

### 1. Keys to collect (all free)

| Secret name | Where to get it | Required? |
|---|---|---|
| `SUPABASE_URL` | `https://qslqozciixqoapkcnvmg.supabase.co` | yes |
| `SUPABASE_SERVICE_KEY` | Supabase → project meme-hunter → Project Settings → API Keys → **Secret key** (`sb_secret_…`). Never put this in the dashboard. | yes |
| `DISCORD_WEBHOOK_URL` | Discord → your server → channel ⚙ → Integrations → Webhooks → New Webhook → Copy URL | for alerts |
| `YOUTUBE_API_KEY` | console.cloud.google.com → create project → enable **YouTube Data API v3** → Credentials → Create API key | strongly recommended |
| `REDDIT_CLIENT_ID` / `REDDIT_CLIENT_SECRET` | reddit.com/prefs/apps → "create another app" → type **script** → redirect `http://localhost` → the ID is under the app name, plus the secret | strongly recommended. Without it Reddit often blocks GitHub's servers. |

### 2. GitHub
1. Put this folder in a GitHub repo (public, so the free plan includes Pages. The data stays private behind the login).
2. Repo → Settings → Secrets and variables → Actions → **New repository secret** for each key above.
3. Same page, **Variables** tab → `DASHBOARD_URL` = `https://<your-username>.github.io/<repo>/`
4. Settings → Pages → Source: **Deploy from a branch**, Branch `main`, folder `/docs`.
5. Optional, so the analyst can start a scan when it finishes: Supabase SQL Editor →
   `insert into settings values ('github_repo', '"<your-username>/<repo>"');`

### 3. Supabase sign-in
1. Supabase → Authentication → URL Configuration → **Site URL** = your `DASHBOARD_URL`, and add the same URL under Redirect URLs.
2. Supabase → SQL Editor → allow your email to see the data:
   ```sql
   insert into allowed_users values ('you@example.com');
   ```

### 4. First run
1. Repo → Actions → **Meme Hunter scan** → Run workflow (5–15 min). This collects the first batch.
2. The analyst groups and reports at its next scheduled time. To start one now, ask Claude in the Meme Hunter conversation to "run the analyst now".
3. Open your dashboard URL, enter your email, and click the sign-in link.

Growth needs at least two scans, so it shows "not enough history" until the second scan.

## Day-to-day

- **Dashboard → Settings:** alert thresholds, reports per analyst session, subreddits, YouTube searches.
- **Investigate:** type any meme in the search box → Investigate. It's measured on the next scan and reported at the next analyst session.
- **More concepts:** inside a report → "Generate 3 more concepts" (next analyst session).
- **Header chips:** the status of each data source on its last scan (hover for errors), plus when the last analysis ran.
- **Analyst history:** each run's summary appears in the Meme Hunter conversation, and as `analyst_runs` rows (hover "Last analysis" in the dashboard header).

## Limits (be aware)

- **Analysis timing and usage.** Reports arrive twice a day, not every 4 hours. Each session uses your Claude plan's usage; lower "reports per session" in Settings if it eats too much. If you hit your plan limit, that session stops early and the next one continues.
- **TikTok, Instagram Reels and X are not scanned directly.** There is no usable free API. Their trends are picked up when they spill onto Reddit, YouTube, Google or Know Your Meme, and the analyst's web research checks them. Adding them later means an Apify account (~$30–50/mo) and one new function in `sources.py`.
- **Know Your Meme** has no API and uses bot protection, so it may fail from GitHub's servers. The chip shows red if so, and everything else keeps working.
- **YouTube quota:** 10,000 units/day. Each search costs 100. The defaults use about 8,000/day (5 discovery searches + 8 trend checks per scan, 6 scans/day).
- **Google Trends** history is not used (no official API). The Wikipedia daily-view history provides the "when did it break out" measurement instead.
- **Supabase free tier** pauses a project after a week with no activity. The scans keep it active.
- **GitHub disables schedules** in repos with no commits for 60 days. Re-enable them in the Actions tab if that happens.

## Maintenance

- **Scan frequency:** the `cron` line in `.github/workflows/scan.yml`.
- **Analyst schedule or instructions:** ask Claude in the Meme Hunter conversation to change the "Meme Hunter analyst" scheduled task (and keep `ANALYST.md` in sync).
- **Logs:** Actions tab → any run → "Scan" step.
- **Tests:** `python test_pipeline.py` (offline).
