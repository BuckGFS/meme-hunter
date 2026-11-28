"""Claude calls: cluster items into trends, write deep reports (with live web research), generate concepts.
Every call's cost is tracked so the daily budget cap holds."""
import json
import anthropic

client = anthropic.Anthropic()
PRICES = {"claude-opus-5-5": (4, 20), "claude-sonnet-5-5": (2, 10), "claude-haiku-5-5": (0.10, 0.50)}  # $/MTok
WEB_SEARCH_USD = 0.01
spent = 0.0  # USD this process


class Refused(Exception):
    pass


def _track(model, usage):
    global spent
    pin, pout = PRICES.get(model, (4, 20))
    tokens_in = usage.input_tokens + (usage.cache_creation_input_tokens or 0) * 1.25 + (usage.cache_read_input_tokens or 0) * 0.1
    searches = getattr(getattr(usage, "server_tool_use", None), "web_search_requests", 0) or 0
    spent += tokens_in * pin / 1e6 + usage.output_tokens * pout / 1e6 + searches * WEB_SEARCH_USD


def _call(model, effort, **kw):
    r = client.beta.messages.create(model=model, max_tokens=16000, thinking={"type": "adaptive"},
                                    output_config={"effort": effort, **kw.pop("output_config", {})},
                                    betas=["server-side-fallback-2026-07-01"], fallbacks="default", **kw)
    _track(model, r.usage)
    if r.stop_reason == "refusal":
        raise Refused(str(getattr(r, "stop_details", "")))
    return r


def _obj(props, required=None):
    return {"type": "object", "properties": props, "required": required or list(props), "additionalProperties": False}


S, I, B = {"type": "string"}, {"type": "integer"}, {"type": "boolean"}


def _arr(x):
    return {"type": "array", "items": x}


CATEGORIES = ["character", "phrase/sound", "format/challenge", "viral clip", "phenomenon/lore", "visual style",
              "brainrot/absurdist", "game/gaming meme", "other"]

# ---------------- clustering ----------------
CLUSTER_SCHEMA = _obj({"groups": _arr(_obj({
    "existing_trend_id": {**I, "description": "id of an existing trend, or 0 for a new one"},
    "name": {**S, "description": "short canonical meme name, as people search for it"},
    "category": {"type": "string", "enum": CATEGORIES},
    "keywords": _arr(S),
    "item_indexes": _arr(I)}))})

CLUSTER_PROMPT = """You are the triage stage of Meme Hunter, which finds internet memes and viral phenomena early enough to build Roblox games around them.

Below are raw items collected from Reddit, YouTube, Google Trends, Know Your Meme and Wikipedia, plus a list of trends we already track.
Group the items that refer to the same meme, viral character, phrase, sound, challenge, format, or internet phenomenon.
- Assign an item to an existing trend when it clearly refers to it (use its id). Otherwise create a new group (existing_trend_id 0).
- Only keep things that could be meme culture: viral clips, characters, catchphrases, brainrot, internet lore/mysteries, challenges, absurd or surreal humor, gaming memes.
- Leave out ordinary news, politics, sports results, celebrity gossip, product launches, generic jokes and items you can't place. Leaving an item out is fine.
- A group can have a single item if it looks like a distinctive emerging meme.
- keywords: 2-5 search terms people would actually type (include the name).

EXISTING TRENDS:
{trends}

ITEMS (index | source | title | extra):
{items}"""


def cluster(items, trends, model):
    groups = []
    for start in range(0, len(items), 200):
        batch = items[start:start + 200]
        lines = "\n".join(f"{start + i} | {it['source']} | {it['title']} | "
                          f"{it['metrics'].get('subreddit') or it['metrics'].get('channel') or ''}"
                          for i, it in enumerate(batch))
        known = "\n".join(f"{t['id']}: {t['name']} ({', '.join(t['keywords'] or [])})" for t in trends) or "(none yet)"
        r = _call(model, "low", messages=[{"role": "user", "content": CLUSTER_PROMPT.format(trends=known, items=lines)}],
                  output_config={"format": {"type": "json_schema", "schema": CLUSTER_SCHEMA}})
        groups += json.loads(next(b.text for b in r.content if b.type == "text"))["groups"]
    return groups


# ---------------- deep report ----------------
SCORE = _obj({"value": {**I, "description": "0-100"}, "reason": {**S, "description": "1-2 sentences citing evidence"}})
CONCEPT = _obj({k: S for k in ["title", "core_loop", "objective", "progression", "multiplayer", "unique_mechanics",
                               "replayability", "monetization", "why_play", "viral_content"]})
DATED = _obj({"date": {**S, "description": "YYYY-MM-DD, or empty if unknown"},
              "basis": {**S, "description": "how you know: source + whether it is verified or estimated"},
              "verified": B})
REPORT_TOOL = {
    "name": "submit_report", "strict": True,
    "description": "Submit the finished Meme Hunter report. Call exactly once, after researching.",
    "input_schema": _obj({
        "is_meme": {**B, "description": "false if this turns out not to be a meme/viral phenomenon at all"},
        "name": S, "summary": {**S, "description": "2-3 sentences: what the meme is"},
        "category": {"type": "string", "enum": CATEGORIES},
        "origin": DATED, "breakout": DATED,
        "platforms": _arr(S),
        "lifecycle": _obj({"stage": {"type": "string", "enum": ["unknown", "niche", "rising", "mainstream", "peaked", "fading"]},
                           "cross_platform": B, "variations_exist": B, "creators_adopting": B,
                           "note": S}),
        "scores": _obj({k: SCORE for k in ["game_potential", "playability", "viral", "monetization", "competition", "confidence"]}),
        "playability_analysis": S,
        "competition_analysis": _obj({"summary": S, "execution_gap": {**S, "description": "is there room for a better version, and why"},
                                      "known_games": _arr(_obj({"name": S, "url": S, "note": S}))}),
        "genres": _arr(S),
        "concepts": _arr(CONCEPT),
        "recommended": _obj({"title": S, "why": S}),
        "mechanics": _arr(S), "monetization": _arr(S), "risks": _arr(S),
        "wikipedia_title": {**S, "description": "exact English Wikipedia article title about this meme, or empty"},
        "sources": _arr(_obj({"title": S, "url": S}))})}

REPORT_PROMPT = """You are Meme Hunter's analyst. Decide whether this internet trend is a good opportunity for a NEW Roblox game, and write the report.

TREND: {name}
Keywords: {keywords}

MEASURED DATA (collected by Meme Hunter's scanners - treat as fact, cite it):
{evidence}

ROBLOX SEARCH RESULTS (measured, from Roblox's own search; name_match = term found in title/description):
{roblox}

Do this:
1. Use web search to verify what the meme is, its earliest known appearance, when it started taking off, which platforms it is on, and whether creators are making variations. Check Know Your Meme, TikTok/YouTube/X coverage, news write-ups.
2. Research Roblox competition: search for Roblox games using this meme (roblox.com, YouTube "roblox <meme>" videos, rolimons/romonitor-type trackers). Judge whether existing games are polished or low-effort cash-ins that leave room for a better version.
3. Score each 0-100 with a short evidence-based reason:
   game_potential (enough characters/settings/situations to build a whole game), playability (fun, replayable, multiplayer, instantly understood),
   viral (Roblox audience recognizes it; produces clip-worthy moments; friends invite friends), monetization (natural passes/cosmetics/progression),
   competition (100 = no Roblox games; low if strong popular games exist; give back some points when existing games are weak),
   confidence (how solid the evidence is).
4. Write THREE distinct game concepts that use the meme's actual characters, lore, sounds or situations - not a generic simulator with a skin. Keep them simple enough to build in 1-3 weeks. Pick one as recommended.
5. Never invent numbers, dates or links. If something is unknown say so. In origin/breakout, set verified=true only when a source you saw states the date.

Finish by calling submit_report."""


def report(name, keywords, evidence, roblox, model):
    tools = [{"type": "web_search_20260209", "name": "web_search", "max_uses": 8}, REPORT_TOOL]
    messages = [{"role": "user", "content": REPORT_PROMPT.format(
        name=name, keywords=", ".join(keywords), evidence=evidence,
        roblox=json.dumps(roblox, indent=0)[:6000] if roblox else "No games found by Roblox search (or search unavailable).")}]
    for _ in range(6):
        r = _call(model, "medium", messages=messages, tools=tools)
        for b in r.content:
            if b.type == "tool_use" and b.name == "submit_report":
                return b.input
        messages.append({"role": "assistant", "content": r.content})
        if r.stop_reason != "pause_turn":  # model stopped without the tool: nudge once more
            messages.append({"role": "user", "content": "Call submit_report now with your findings."})
    raise RuntimeError(f"no report produced for {name}")


def more_concepts(name, summary, existing_titles, model):
    r = _call(model, "medium", messages=[{"role": "user", "content":
        f"Meme: {name}\n{summary}\n\nWrite THREE new, distinct Roblox game concepts built on this meme's actual "
        f"characters, lore and situations. Simple enough to build in 1-3 weeks, with strong replay and clip potential. "
        f"Avoid repeating these existing concepts: {', '.join(existing_titles)}."}],
              output_config={"format": {"type": "json_schema", "schema": _obj({"concepts": _arr(CONCEPT)})}})
    return json.loads(next(b.text for b in r.content if b.type == "text"))["concepts"]
