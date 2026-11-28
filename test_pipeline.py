"""Offline end-to-end check of the scan + analyst hand-off: in-memory fake of the Supabase REST API, stub sources,
and the analyst session's database writes simulated by hand.
Test-only data - never written to the real database. Run: python test_pipeline.py"""
import os, itertools
from datetime import datetime, timezone, timedelta

os.environ.update(SUPABASE_SERVICE_KEY="x", DISCORD_WEBHOOK_URL="http://hook")
from hunter import run, sources as src

T = {k: [] for k in ["trends", "items", "trend_snapshots", "source_runs", "requests", "settings"]}
ids = itertools.count(1)
DEFAULTS = {"trends": dict(status="candidate", keywords=[], platforms=[], analyzed_at=None, alerted_at=None, report=None,
                           wiki_title=None, needs_analysis=False, breakout_date=None, breakout_basis=None, origin_date=None, summary=None,
                           first_detected=lambda: run.iso(run.utcnow()), updated_at=lambda: run.iso(run.utcnow())),
            "items": dict(trend_id=None, clustered=False, first_seen=lambda: run.iso(run.utcnow())),
            "trend_snapshots": dict(taken_at=lambda: run.iso(run.utcnow()))}


def match(row, params):
    for k, v in (params or {}).items():
        if k in ("select", "order", "limit", "on_conflict"):
            continue
        op, _, val = v.partition(".")
        x = row.get(k)
        ok = {"eq": lambda: str(x) == val, "neq": lambda: str(x) != val, "gte": lambda: x is not None and x >= val,
              "lt": lambda: x is not None and x < val, "in": lambda: str(x) in val.strip("()").split(","),
              "is": lambda: (x is None if val == "null" else x == (val == "true"))}[op]()
        if not ok:
            return False
    return True


def fake_db(method, table, params=None, body=None, prefer=""):
    rows = T[table]
    if method == "GET":
        out = [dict(r) for r in rows if match(r, params)]
        if params and "order" in params:
            col, d = params["order"].split(".")[:2]
            out.sort(key=lambda r: (r.get(col) is None, r.get(col) or ""), reverse=d == "desc")
        return out[: int(params.get("limit", 10 ** 6))] if params else out
    if method == "PATCH":
        for r in rows:
            if match(r, params):
                r.update(body)
        return None
    body = body if isinstance(body, list) else [body]
    out = []
    for b in body:
        key = (params or {}).get("on_conflict")
        cols = key.split(",") if key else ["key"] if table == "settings" else []
        ex = next((r for r in rows if cols and all(r.get(c) == b.get(c) for c in cols)), None)
        if ex:
            ex.update(b); out.append(ex); continue
        r = {k: (v() if callable(v) else v) for k, v in DEFAULTS.get(table, {}).items()}
        r.update(b, id=next(ids))
        rows.append(r); out.append(r)
    return out


now = src.now()
FIXTURE = {
    "reddit": [src.item("reddit", "a1", "Who is Grimace Lad?? he's everywhere", "https://r/a1", now - timedelta(hours=5), "https://img/a1.jpg", score=4000, comments=300),
               src.item("reddit", "a2", "Local council approves budget", "https://r/a2", now, None, score=50)],
    "youtube": [src.item("youtube", "v1", "GRIMACE LAD compilation", "https://yt/v1", now - timedelta(days=1), None, views=900000, likes=40000)],
    "google_trends": [], "kym": [], "wikipedia": []}


def setup():
    run.db = fake_db
    for k, v in {"alerts": {"min_score": 60, "max_days_since_breakout": 14, "max_competition_level": "medium", "enabled": True},
                 "analyst": {"max_reports_per_session": 6},
                 "reddit_subs": ["memes"], "youtube_queries": ["meme"]}.items():
        T["settings"].append({"key": k, "value": v})
    src.SOURCES = {k: (lambda v: (lambda s: list(v)))(v) for k, v in FIXTURE.items()}
    src.SOURCES["kym"] = lambda s: (_ for _ in ()).throw(RuntimeError("cloudflare 403"))  # broken source must not stop scan
    src.reddit_search = lambda term: []
    src.youtube_search = lambda q, **kw: (_ for _ in ()).throw(src.Skip("no key"))
    src.wiki_daily = lambda title, days=60: []
    src.roblox_games = lambda terms: [dict(name="Grimace Lad Obby", url="u", visits=1200, playing=3, name_match=True)]

    class Ok:  # what Discord returns for a successful webhook post
        ok, status_code, text = True, 204, ""
    run.requests.post = lambda url, json=None, timeout=None: (sent.append(json["content"]), Ok())[1]


def analyst_groups():  # what the analyst session does via SQL
    items = [i for i in T["items"] if "rimace" in i["title"].lower()]
    t = fake_db("POST", "trends", body={"name": "Grimace Lad", "slug": "grimace-lad", "category": "character", "keywords": ["grimace lad"]})[0]
    for i in T["items"]:
        i["clustered"] = True
        if i in items:
            i["trend_id"] = t["id"]
    return t


def analyst_reports(t):
    assert t["needs_analysis"] and "Grimace" in t["evidence"] and "Grimace Lad Obby" in str(t["competition"])
    s = lambda v: {"value": v, "reason": "test"}
    t.update(analyzed_at=run.iso(run.utcnow()), needs_analysis=False, summary="test meme", report={
        "is_meme": True, "name": t["name"], "summary": "test meme", "category": "character",
        "origin": {"date": "", "basis": "", "verified": False},
        "breakout": {"date": str((now - timedelta(days=2)).date()), "basis": "test", "verified": False},
        "platforms": ["reddit", "youtube"], "lifecycle": {"stage": "rising", "cross_platform": True, "variations_exist": True, "creators_adopting": False, "note": ""},
        "scores": {"game_potential": s(90), "playability": s(85), "viral": s(90), "monetization": s(70), "competition": s(80), "confidence": s(95)},
        "playability_analysis": "", "competition_analysis": {"summary": "", "execution_gap": "", "known_games": []},
        "genres": ["obby"], "concepts": [], "recommended": {"title": "Escape Grimace Lad", "why": ""},
        "mechanics": [], "monetization": [], "risks": [], "wikipedia_title": "", "sources": []})


sent = []
if __name__ == "__main__":
    setup()
    run.main()                       # scan 1: collect only, nothing grouped yet
    assert all(not i["clustered"] for i in T["items"]) and any(r["source"] == "kym" and not r["ok"] for r in T["source_runs"])
    t = analyst_groups()             # analyst session groups items into a trend
    run.main()                       # scan 2: measures it, checks Roblox, queues it for analysis
    assert t["status"] == "candidate" and t["opportunity_score"] is None and not sent
    analyst_reports(t)               # analyst session writes the report
    run.main()                       # scan 3: scores it and alerts
    assert t["status"] == "active"
    assert t["scores"]["freshness"]["value"] == 100 and t["scores"]["freshness"]["kind"] == "measured"
    assert t["scores"]["confidence"]["value"] == 80  # capped: only 2 platforms
    assert t["thumbnail"] == "https://img/a1.jpg" and sorted(t["platforms"]) == ["reddit", "youtube"]
    assert t["opportunity_score"] >= 80 and not t["needs_analysis"]
    assert len(sent) == 1 and "NEW OPPORTUNITY DETECTED: Grimace Lad" in sent[0]
    # scan 4: engagement grows -> momentum measured, no duplicate alert
    FIXTURE["reddit"][0]["metrics"]["score"] = 12000
    FIXTURE["youtube"][0]["metrics"]["views"] = 3000000
    for snap in T["trend_snapshots"]:
        snap["taken_at"] = run.iso(run.utcnow() - timedelta(hours=12))
    run.main()
    assert t["scores"]["momentum"]["value"] > 50 and t["trajectory"] == "accelerating", t["scores"]["momentum"]
    assert len(sent) == 1
    print(f"pipeline ok - score {t['opportunity_score']}, momentum {t['scores']['momentum']}")
