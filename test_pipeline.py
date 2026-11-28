"""Offline end-to-end check of one scan: in-memory fake of the Supabase REST API, stub sources, stub AI.
Test-only data - never written to the real database. Run: python test_pipeline.py"""
import os, itertools
from datetime import datetime, timezone, timedelta

os.environ.update(SUPABASE_SERVICE_KEY="x", ANTHROPIC_API_KEY="x", DISCORD_WEBHOOK_URL="http://hook")
from hunter import run, sources as src, ai

T = {k: [] for k in ["trends", "items", "trend_snapshots", "source_runs", "requests", "settings", "ai_spend"]}
ids = itertools.count(1)
DEFAULTS = {"trends": dict(status="candidate", keywords=[], platforms=[], analyzed_at=None, alerted_at=None, report=None,
                           wiki_title=None, breakout_date=None, breakout_basis=None, origin_date=None, summary=None,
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
                 "ai": {"model": "claude-opus-5-5", "daily_budget_usd": 3, "max_analyses_per_run": 6},
                 "reddit_subs": ["memes"], "youtube_queries": ["meme"]}.items():
        T["settings"].append({"key": k, "value": v})
    src.SOURCES = {k: (lambda v: (lambda s: list(v)))(v) for k, v in FIXTURE.items()}
    src.SOURCES["kym"] = lambda s: (_ for _ in ()).throw(RuntimeError("cloudflare 403"))  # broken source must not stop scan
    src.reddit_search = lambda term: []
    src.youtube_search = lambda q, **kw: (_ for _ in ()).throw(src.Skip("no key"))
    src.wiki_daily = lambda title, days=60: []
    src.roblox_games = lambda terms: [dict(name="Grimace Lad Obby", url="u", visits=1200, playing=3, name_match=True)]

    def fake_cluster(items, trends, model):
        i = next(n for n, it in enumerate(items) if "Grimace" in it["title"])
        j = next(n for n, it in enumerate(items) if "GRIMACE" in it["title"])
        return [{"existing_trend_id": 0, "name": "Grimace Lad", "category": "character", "keywords": ["grimace lad"], "item_indexes": [i, j, 999]}]

    def fake_report(name, kw, evidence, roblox, model):
        assert "Grimace" in evidence and "Grimace Lad Obby" in str(roblox)
        s = lambda v: {"value": v, "reason": "test"}
        return {"is_meme": True, "name": name, "summary": "test meme", "category": "character",
                "origin": {"date": "", "basis": "", "verified": False},
                "breakout": {"date": str((now - timedelta(days=2)).date()), "basis": "test", "verified": False},
                "platforms": ["reddit", "youtube"], "lifecycle": {"stage": "rising", "cross_platform": True, "variations_exist": True, "creators_adopting": False, "note": ""},
                "scores": {"game_potential": s(90), "playability": s(85), "viral": s(90), "monetization": s(70), "competition": s(80), "confidence": s(95)},
                "playability_analysis": "", "competition_analysis": {"summary": "", "execution_gap": "", "known_games": []},
                "genres": ["obby"], "concepts": [], "recommended": {"title": "Escape Grimace Lad", "why": ""},
                "mechanics": [], "monetization": [], "risks": [], "wikipedia_title": "", "sources": []}

    ai.cluster, ai.report = fake_cluster, fake_report
    run.requests.post = lambda url, json=None, timeout=None: sent.append(json["content"])


sent = []
if __name__ == "__main__":
    setup()
    run.main()
    tr = [t for t in T["trends"] if t["name"] == "Grimace Lad"]
    assert len(tr) == 1, T["trends"]
    t = tr[0]
    assert t["status"] == "active" and t["report"] and t["analyzed_at"]
    assert t["scores"]["freshness"]["value"] == 100 and t["scores"]["freshness"]["kind"] == "measured"
    assert t["scores"]["momentum"]["value"] is None  # first scan: no history yet, not faked
    assert t["scores"]["confidence"]["value"] == 80  # capped: only 2 platforms
    # 20 fresh + 10 (momentum unknown=50) + 18 + 12.75 + 9 + 8 + 3.5 = 81
    assert t["opportunity_score"] == 81, t["opportunity_score"]
    assert t["thumbnail"] == "https://img/a1.jpg" and sorted(t["platforms"]) == ["reddit", "youtube"]
    assert any(r["source"] == "kym" and not r["ok"] for r in T["source_runs"])
    assert len(T["trend_snapshots"]) == 1 and all(i["clustered"] for i in T["items"])
    assert len(sent) == 1 and "NEW OPPORTUNITY DETECTED: Grimace Lad" in sent[0]
    # second scan: engagement grows -> momentum measured, no duplicate alert
    FIXTURE["reddit"][0]["metrics"]["score"] = 12000
    FIXTURE["youtube"][0]["metrics"]["views"] = 3000000
    T["trend_snapshots"][0]["taken_at"] = run.iso(run.utcnow() - timedelta(hours=12))
    run.main()
    assert t["scores"]["momentum"]["value"] > 50 and t["trajectory"] == "accelerating", t["scores"]["momentum"]
    assert len(sent) == 1 and len(T["trend_snapshots"]) == 2
    print(f"pipeline ok - score {t['opportunity_score']}, momentum {t['scores']['momentum']}")
