"""One Meme Hunter scan. Run: python -m hunter.run   (GitHub Actions runs it on a schedule)."""
import json, math, os, re, sys, traceback
from datetime import datetime, timezone, timedelta
import requests

from . import sources as src, score, ai

SB = os.environ.get("SUPABASE_URL", "").rstrip("/") + "/rest/v1"
KEY = os.environ.get("SUPABASE_SERVICE_KEY", "")
H = {"apikey": KEY, "Content-Type": "application/json"}
if KEY.startswith("eyJ"):  # legacy JWT service_role key also goes in Authorization; new sb_secret_ keys must not
    H["Authorization"] = f"Bearer {KEY}"
DASH = os.environ.get("DASHBOARD_URL", "")


def db(method, table, params=None, body=None, prefer="return=representation"):
    r = requests.request(method, f"{SB}/{table}", params=params, json=body, headers={**H, "Prefer": prefer}, timeout=30)
    if r.status_code >= 400:
        raise RuntimeError(f"{method} {table}: {r.status_code} {r.text[:300]}")
    return r.json() if r.text else None


def log(*a):
    print(datetime.now(timezone.utc).strftime("%H:%M:%S"), *a, flush=True)


def slugify(s):
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:80] or "trend"


def iso(dt):
    return dt.isoformat()


def utcnow():
    return datetime.now(timezone.utc)


# ---------------- settings & budget ----------------
def load_settings():
    return {r["key"]: r["value"] for r in db("GET", "settings", {"select": "*"})}


def spent_today():
    rows = db("GET", "ai_spend", {"day": f"eq.{utcnow().date()}"})
    return float(rows[0]["usd"]) if rows else 0.0


def record_spend(before_today):
    db("POST", "ai_spend", body={"day": str(utcnow().date()), "usd": round(before_today + ai.spent, 4)},
       params={"on_conflict": "day"}, prefer="resolution=merge-duplicates")


# ---------------- collection ----------------
def save_items(items):
    for i in range(0, len(items), 200):
        db("POST", "items", {"on_conflict": "source,external_id"}, items[i:i + 200],
           prefer="resolution=merge-duplicates,return=minimal")


def collect(settings):
    for name, fn in src.SOURCES.items():
        try:
            items = fn(settings)
            save_items(items)
            db("POST", "source_runs", body={"source": name, "ok": True, "items": len(items)}, prefer="return=minimal")
            log(f"{name}: {len(items)} items")
        except src.Skip as e:
            db("POST", "source_runs", body={"source": name, "ok": False, "items": 0, "note": f"skipped: {e}"}, prefer="return=minimal")
            log(f"{name}: skipped ({e})")
        except Exception as e:  # one broken source must not stop the scan
            db("POST", "source_runs", body={"source": name, "ok": False, "items": 0, "note": str(e)[:300]}, prefer="return=minimal")
            log(f"{name}: FAILED {e}")


# ---------------- clustering ----------------
def active_trends():
    return db("GET", "trends", {"select": "*", "status": "neq.dead", "order": "updated_at.desc", "limit": "400"})


def cluster(model):
    since = iso(utcnow() - timedelta(days=3))
    items = db("GET", "items", {"select": "id,source,title,metrics", "clustered": "is.false", "last_seen": f"gte.{since}",
                                "order": "last_seen.desc", "limit": "800"})
    if not items:
        return
    trends = active_trends()
    known = {t["id"] for t in trends}
    groups = ai.cluster(items, trends, model)
    for g in groups:
        idx = [i for i in g["item_indexes"] if 0 <= i < len(items)]
        if not idx:
            continue
        tid = g["existing_trend_id"] if g["existing_trend_id"] in known else None
        if not tid:
            slug = slugify(g["name"])
            existing = db("GET", "trends", {"slug": f"eq.{slug}", "select": "id"})
            tid = existing[0]["id"] if existing else db("POST", "trends", body={
                "name": g["name"], "slug": slug, "category": g["category"], "keywords": g["keywords"]})[0]["id"]
            known.add(tid)
        db("PATCH", "items", {"id": f"in.({','.join(str(items[i]['id']) for i in idx)})"}, {"trend_id": tid}, prefer="return=minimal")
        db("PATCH", "trends", {"id": f"eq.{tid}", "status": "eq.dead"}, {"status": "candidate"}, prefer="return=minimal")  # revived
    db("PATCH", "items", {"id": f"in.({','.join(str(i['id']) for i in items)})"}, {"clustered": True}, prefer="return=minimal")
    log(f"clustered {len(items)} items into {len(groups)} groups")


# ---------------- per-trend measurement ----------------
def track_spread(t):
    """Search Reddit (and YouTube when keyed) for the trend's name, so cross-platform spread is measured directly."""
    found = []
    for fn in (lambda: src.reddit_search(t["name"]), lambda: src.youtube_search([t["name"]], days=14, per_query=15)):
        try:
            found += fn()
        except Exception as e:
            log(f"  spread search failed for {t['name']}: {e}")
    if found:
        for f in found:
            f["trend_id"], f["clustered"] = t["id"], True
        save_items(found)


def measure(t):
    items = db("GET", "items", {"trend_id": f"eq.{t['id']}", "select": "*", "order": "posted_at.asc.nullslast"})
    snaps = db("GET", "trend_snapshots", {"trend_id": f"eq.{t['id']}", "select": "*", "order": "taken_at.asc"})
    wiki = src.wiki_daily(t["wiki_title"]) if t.get("wiki_title") else []
    eng = sum(src.engagement(i) for i in items)
    platforms = sorted({i["source"] for i in items})
    return dict(items=items, snaps=snaps, wiki=wiki, engagement=eng, platforms=platforms)


def evidence_text(t, m):
    top = sorted(m["items"], key=src.engagement, reverse=True)[:25]
    lines = [f"- [{i['source']}] {i['title']} | posted {str(i['posted_at'] or '?')[:10]} | "
             f"first seen by us {i['first_seen'][:10]} | {json.dumps(i['metrics'])} | {i['url']}" for i in top]
    hist = [f"{s['taken_at'][:16]} mentions={s['mentions']} engagement={s['engagement']:.0f}" for s in m["snaps"][-8:]]
    wiki = ", ".join(f"{d}:{v}" for d, v in m["wiki"][-21:])
    return (f"First detected by Meme Hunter: {t['first_detected'][:16]} UTC\n"
            f"Platforms with collected items: {', '.join(m['platforms'])}\n"
            f"Total items: {len(m['items'])}; combined engagement index: {m['engagement']:.0f}\n"
            f"Top items:\n" + "\n".join(lines) +
            ("\nScan history:\n" + "\n".join(hist) if hist else "\nScan history: none yet (first scan)") +
            (f"\nWikipedia daily views (last 21 days): {wiki}" if wiki else ""))


def priority(m):
    return len(m["platforms"]) * 2 + math.log10(m["engagement"] + 1)


def worth_analyzing(t, m, settings):
    if t["status"] == "dead":
        return False
    if not t["analyzed_at"]:
        return len(m["items"]) >= 2 or len(m["platforms"]) >= 2 or m["engagement"] >= 2000 or t["status"] == "requested"
    age_h = (utcnow() - datetime.fromisoformat(t["analyzed_at"])).total_seconds() / 3600
    last = m["snaps"][-1]["engagement"] if m["snaps"] else 0
    grew = last and m["engagement"] / max(last, 1) >= 1.5
    return age_h >= 24 or (grew and age_h >= 6)


# ---------------- scoring + saving ----------------
def finalize(t, m, rep, roblox, settings):
    """Combine measured data and AI judgment into stored scores."""
    trend_upd, sc = {}, {}
    # breakout date: measured Wikipedia spike > AI verified > AI estimate > our first detection
    wb = score.wiki_breakout(m["wiki"])
    if wb:
        trend_upd["breakout_date"], trend_upd["breakout_basis"] = wb, "measured: Wikipedia daily views first exceeded 5x baseline"
    elif rep and rep["breakout"]["date"]:
        trend_upd["breakout_date"] = rep["breakout"]["date"]
        trend_upd["breakout_basis"] = ("verified: " if rep["breakout"]["verified"] else "AI estimate: ") + rep["breakout"]["basis"]
    elif not t.get("breakout_date"):
        trend_upd["breakout_date"], trend_upd["breakout_basis"] = t["first_detected"][:10], "upper bound: date Meme Hunter first detected it"
    earliest = next((i["posted_at"] for i in m["items"] if i["posted_at"]), None)
    if rep and rep["origin"]["date"]:
        trend_upd["origin_date"] = rep["origin"]["date"]
        trend_upd["origin_basis"] = ("verified: " if rep["origin"]["verified"] else "AI estimate: ") + rep["origin"]["basis"]
    elif earliest and not t.get("origin_date"):
        trend_upd["origin_date"], trend_upd["origin_basis"] = earliest[:10], "measured: earliest post Meme Hunter collected (true origin may be earlier)"

    days = score.days_since(trend_upd.get("breakout_date") or t.get("breakout_date"))
    sc["freshness"] = dict(value=score.freshness(days), kind="measured",
                           reason=f"{days} days since breakout ({(trend_upd.get('breakout_basis') or t.get('breakout_basis') or '')[:80]})")
    snaps = [(datetime.fromisoformat(s["taken_at"]), s["engagement"]) for s in m["snaps"]] + [(utcnow(), m["engagement"])]
    mv, ratio, signals = score.momentum(snaps, m["wiki"])
    sc["momentum"] = dict(value=mv, kind="measured", reason="; ".join(signals))
    rep = rep or t.get("report")
    if rep:
        for k, v in rep["scores"].items():
            sc[k] = dict(value=score.clamp(v["value"]), reason=v["reason"], kind="AI judgment")
        cap = score.coverage_cap(len(m["platforms"]))
        if sc["confidence"]["value"] > cap:
            sc["confidence"] = dict(value=cap, kind="AI judgment, capped",
                                    reason=sc["confidence"]["reason"] + f" (capped at {cap}: data from only {len(m['platforms'])} platform(s))")
    total = score.total({k: v["value"] for k, v in sc.items()}) if rep else None

    relevant = [g for g in roblox if g["name_match"]] if roblox is not None else None
    status = t["status"] if t["status"] not in ("requested", "candidate") else ("active" if rep else "candidate")
    if rep and not rep["is_meme"]:
        status = "dead"
    comp = sc.get("competition", {}).get("value")
    if comp is not None and comp < 25 and status == "active":
        status = "saturated"

    trend_upd.update(platforms=m["platforms"], scores=sc, opportunity_score=total, trajectory=score.trajectory(ratio),
                     status=status, updated_at=iso(utcnow()))
    best = max(m["items"], key=lambda i: (bool(i["thumbnail"]), src.engagement(i)), default=None)
    if best and best["thumbnail"]:
        trend_upd["thumbnail"] = best["thumbnail"]
    if roblox is not None:
        trend_upd["competition"] = roblox
    if rep and rep is not t.get("report"):
        trend_upd.update(report=rep, summary=rep["summary"], category=rep["category"], analyzed_at=iso(utcnow()))
        if rep["wikipedia_title"] and not t.get("wiki_title") and src.wiki_daily(rep["wikipedia_title"], 15):
            trend_upd["wiki_title"] = rep["wikipedia_title"]  # only if the article really exists
    db("PATCH", "trends", {"id": f"eq.{t['id']}"}, trend_upd, prefer="return=minimal")
    db("POST", "trend_snapshots", body={
        "trend_id": t["id"], "mentions": len(m["items"]), "engagement": m["engagement"], "platforms": len(m["platforms"]),
        "wiki_views": m["wiki"][-1][1] if m["wiki"] else None,
        "roblox_games": len(relevant) if relevant is not None else None,
        "roblox_visits": sum(g["visits"] for g in relevant) if relevant else None,
        "roblox_playing": sum(g["playing"] for g in relevant) if relevant else None,
        "opportunity_score": total}, prefer="return=minimal")
    return {**t, **trend_upd}


# ---------------- alerts ----------------
LEVELS = {"low": 0, "medium": 1, "high": 2}


def alert(t, cfg, prev_status):
    hook = os.getenv("DISCORD_WEBHOOK_URL")
    if not hook or not cfg.get("enabled", True):
        return
    sc = t["scores"] or {}
    comp = score.competition_level(sc.get("competition", {}).get("value"))
    days = score.days_since(t.get("breakout_date"))
    link = f"{DASH}#trend={t['id']}" if DASH else ""
    msg = None
    if t["status"] == "saturated" and prev_status == "active" and t.get("alerted_at"):
        msg = f"**OPPORTUNITY SATURATING: {t['name']}**\nCompetition is now high - existing Roblox games have taken off. {link}"
    elif (not t.get("alerted_at") and t["status"] == "active" and (t["opportunity_score"] or 0) >= cfg["min_score"]
          and (days is None or days <= cfg["max_days_since_breakout"])
          and LEVELS.get(comp, 2) <= LEVELS[cfg["max_competition_level"]]):
        rec = (t.get("report") or {}).get("recommended", {})
        msg = (f"**NEW OPPORTUNITY DETECTED: {t['name']}**\n"
               f"- First detected: {score.days_since(t['first_detected'])} days ago\n"
               f"- Breakout: {days if days is not None else '?'} days ago\n"
               f"- Growth: {t['trajectory']}\n"
               f"- Roblox Opportunity Score: {t['opportunity_score']}/100\n"
               f"- Competition: {comp}\n"
               f"- Best concept: {rec.get('title', '-')}\n"
               f"- Recommendation: Investigate immediately.\n{link}")
        db("PATCH", "trends", {"id": f"eq.{t['id']}"}, {"alerted_at": iso(utcnow())}, prefer="return=minimal")
    if msg:
        requests.post(hook, json={"content": msg[:1900]}, timeout=15)
        log(f"alert sent: {t['name']}")


# ---------------- dashboard requests ----------------
def handle_requests(model):
    for rq in db("GET", "requests", {"status": "eq.queued", "order": "created_at.asc", "limit": "5"}):
        try:
            if rq["kind"] == "investigate":
                slug = slugify(rq["query"])
                ex = db("GET", "trends", {"slug": f"eq.{slug}", "select": "id"})
                if ex:
                    db("PATCH", "trends", {"id": f"eq.{ex[0]['id']}"}, {"analyzed_at": None, "status": "requested"}, prefer="return=minimal")
                else:
                    db("POST", "trends", body={"name": rq["query"], "slug": slug, "keywords": [rq["query"]], "status": "requested"})
                result = "queued for analysis in this scan"
            else:
                t = db("GET", "trends", {"id": f"eq.{rq['trend_id']}", "select": "*"})[0]
                rep = t["report"]
                rep["extra_concepts"] = rep.get("extra_concepts", []) + ai.more_concepts(
                    t["name"], t["summary"] or "", [c["title"] for c in rep["concepts"] + rep.get("extra_concepts", [])], model)
                db("PATCH", "trends", {"id": f"eq.{t['id']}"}, {"report": rep}, prefer="return=minimal")
                result = "3 new concepts added"
            db("PATCH", "requests", {"id": f"eq.{rq['id']}"}, {"status": "done", "result": result}, prefer="return=minimal")
        except Exception as e:
            db("PATCH", "requests", {"id": f"eq.{rq['id']}"}, {"status": "failed", "result": str(e)[:300]}, prefer="return=minimal")


# ---------------- main ----------------
def main():
    if not KEY or not os.getenv("ANTHROPIC_API_KEY"):
        sys.exit("Set SUPABASE_URL, SUPABASE_SERVICE_KEY and ANTHROPIC_API_KEY (see README).")
    settings = load_settings()
    model, budget = settings["ai"]["model"], float(settings["ai"]["daily_budget_usd"])
    before = spent_today()
    over = lambda: before + ai.spent >= budget
    try:
        handle_requests(model)
        collect(settings)
        if not over():
            cluster(model)
        trends = [t for t in active_trends() if t["status"] != "dead"]
        measured = []
        for t in trends:
            m = measure(t)
            newest = max((i["last_seen"] for i in m["items"]), default=None)
            if newest and newest < iso(utcnow() - timedelta(days=21)):  # nothing new for 3 weeks: retire
                db("PATCH", "trends", {"id": f"eq.{t['id']}"}, {"status": "dead"}, prefer="return=minimal")
                continue
            if m["items"] or t["status"] == "requested":
                measured.append((priority(m) + (100 if t["status"] == "requested" else 0), t, m))
        measured.sort(key=lambda x: -x[0])
        # cross-platform spread + Roblox checks for the top trends only (API quotas)
        analyses = 0
        for rank, (_, t, m) in enumerate(measured):
            roblox, rep = None, None
            if rank < 25:
                if rank < 8:
                    track_spread(t)
                    m = measure(t)
                try:
                    roblox = src.roblox_games(t["keywords"] or [t["name"]])
                except Exception as e:
                    log(f"  roblox search failed for {t['name']}: {e}")
            if analyses < settings["ai"]["max_analyses_per_run"] and worth_analyzing(t, m, settings) and not over():
                log(f"analyzing: {t['name']}")
                try:
                    rep = ai.report(t["name"], t["keywords"] or [t["name"]], evidence_text(t, m), roblox, model)
                    analyses += 1
                except Exception as e:
                    log(f"  analysis failed: {e}")
            prev = t["status"]
            t = finalize(t, m, rep, roblox, settings)
            if t.get("report"):
                alert(t, settings["alerts"], prev)
    except Exception:
        traceback.print_exc()
        raise
    finally:
        record_spend(before)
        log(f"AI spend this run: ${ai.spent:.2f} (today ${before + ai.spent:.2f} / ${budget})")


if __name__ == "__main__":
    main()
