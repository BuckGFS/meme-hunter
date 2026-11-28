# 🎯 Meme Hunter

Finds internet memes early and ranks them as Roblox game opportunities.

## How it works

Every 4 hours a GitHub Action runs one **scan**:

1. **Collect.** Pulls fresh items from Reddit (rising + top-of-day in meme subs, r/OutOfTheLoop and others), YouTube (recent uploads sorted by views), Google Trends ("Trending now"), Know Your Meme (newest submissions + homepage) and Wikipedia (articles that suddenly entered the daily top 1000).
2. **Group.** Claude groups items that refer to the same meme across platforms and drops non-memes (news, sports and so on).
3. **Measure.** For the top trends it also searches Reddit and YouTube by name (cross-platform spread), Wikipedia daily views, and **Roblox's own game search** (visits, players online, likes, creation date of every matching game).
4. **Analyze.** New or fast-changing trends get a deep report. Claude researches the meme on the live web, checks Roblox competition, scores it and writes three game concepts. This stops at your daily AI budget.
5. **Score.** Freshness and momentum are *calculated from measured data*. Game potential, playability, viral, monetization, competition and confidence are *Claude's judgment*, each with a written reason. The 100-point total uses your weights: freshness 20, momentum 20, game potential 20, playability 15, viral 10, competition 10, monetization 5.
6. **Alert.** Trends that pass your thresholds trigger a Discord message. A second message goes out if an opportunity later becomes saturated.
7. **History.** Every scan saves a snapshot, so each report shows how the trend developed.

Labels in the dashboard: **measured** = collected from a platform · **verified** = a source states it · **AI estimate** = inferred · **AI judgment** = Claude's assessment.

## What's in this repo

| Path | What it is |
|---|---|
| `hunter/sources.py` | One function per data source. Add a platform = add a function + list it in `SOURCES`. |
| `hunter/ai.py` | Claude prompts: grouping, deep report (with web search), extra concepts |
| `hunter/score.py` | Freshness, momentum, breakout detection, weighted total |
| `hunter/run.py` | The scan pipeline, database writes, Discord alerts |
| `docs/index.html` | The dashboard (served by GitHub Pages) |
| `schema.sql` | Database schema (already applied to your Supabase project) |
| `test_pipeline.py` | Offline end-to-end test (runs before every scan) |

## Setup (one time, ~20 minutes)

The Supabase project **meme-hunter** (organization NikkosCode) already exists with the schema applied.

### 1. Keys to collect

| Secret name | Where to get it | Required? |
|---|---|---|
| `SUPABASE_URL` | `https://qslqozciixqoapkcnvmg.supabase.co` | yes |
| `SUPABASE_SERVICE_KEY` | Supabase → project meme-hunter → Project Settings → API Keys → **Secret key** (`sb_secret_…`). Never put this in the dashboard. | yes |
| `ANTHROPIC_API_KEY` | console.anthropic.com → API Keys. Add a little credit; spend is capped by the dashboard's daily budget (default $3). | yes |
| `DISCORD_WEBHOOK_URL` | Discord → your server → channel ⚙ → Integrations → Webhooks → New Webhook → Copy URL | for alerts |
| `YOUTUBE_API_KEY` | console.cloud.google.com → create project → enable **YouTube Data API v3** → Credentials → Create API key | strongly recommended (free) |
| `REDDIT_CLIENT_ID` / `REDDIT_CLIENT_SECRET` | reddit.com/prefs/apps → "create another app" → type **script** → redirect `http://localhost` → the ID is under the app name, plus the secret | strongly recommended (free). Without it Reddit often blocks GitHub's servers. |

### 2. GitHub
1. Put this folder in a GitHub repo (public, so the free plan includes Pages. The data stays private behind the login).
2. Repo → Settings → Secrets and variables → Actions → **New repository secret** for each key above.
3. Same page, **Variables** tab → `DASHBOARD_URL` = `https://<your-username>.github.io/<repo>/`
4. Settings → Pages → Source: **Deploy from a branch**, Branch `main`, folder `/docs`.

### 3. Supabase sign-in
1. Supabase → Authentication → URL Configuration → **Site URL** = your `DASHBOARD_URL`, and add the same URL under Redirect URLs.
2. Supabase → SQL Editor → allow your email to see the data:
   ```sql
   insert into allowed_users values ('you@example.com');
   ```

### 4. First scan
Repo → Actions → **Meme Hunter scan** → Run workflow. After it finishes (5–15 min), open your dashboard URL, enter your email, and click the sign-in link.

The first scan builds the baseline. Momentum ("growth") needs at least two scans, so it shows "not enough history" until the second run 4 hours later. Trends get sharper over the first day or two.

## Day-to-day

- **Dashboard → Settings:** alert thresholds, AI model and daily budget, subreddits and YouTube searches. Takes effect on the next scan.
- **Investigate:** type any meme in the search box → Investigate. It gets a full report on the next scan. For an immediate result, run the workflow manually.
- **More concepts:** inside a report → "Generate 3 more concepts".
- **Source status:** the colored chips in the header show whether each source worked on its last scan. Hover to see the error.

## Limits (be aware)

- **TikTok, Instagram Reels and X are not scanned directly.** They have no usable free API. Their trends are picked up when they spill onto Reddit, YouTube, Google and Know Your Meme, and Claude's web research checks them during analysis. To add them later, use an Apify account (~$30–50/mo): one new function in `sources.py`.
- **Know Your Meme** has no API and uses bot protection, so it may fail from GitHub's servers. It shows red in the source chips if so, and everything else keeps working.
- **YouTube quota:** 10,000 units/day. Each search costs 100. The defaults use about 8,000/day (5 discovery searches + 8 trend checks per scan, 6 scans/day).
- **Google Trends** history is not used (no official API). The Wikipedia daily-view history provides the "when did it break out" measurement instead.
- **Supabase free tier** pauses a project after a week with no activity. The scans keep it active.
- **GitHub disables schedules** in repos with no commits for 60 days. Re-enable them in the Actions tab if that happens.

## Maintenance

- Change the scan frequency: edit the `cron` line in `.github/workflows/scan.yml` (more frequent scans use more YouTube quota and AI budget).
- Logs: Actions tab → any run → "Scan" step shows every source, every analysis and the AI cost.
- Tests: `python test_pipeline.py` (offline).
