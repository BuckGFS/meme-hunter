"""Collectors. Each returns a list of items in one shared shape (see `item`).
Adding a platform = add one function here and list it in SOURCES."""
import os, re, time, uuid, html, math
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from email.utils import parsedate_to_datetime
from urllib.parse import quote
import requests

UA = {"User-Agent": "MemeHunter/1.0 (trend research; contact via repo)"}


class Skip(Exception):
    """Source not configured (e.g. missing key) - logged, not an error."""


def now():
    return datetime.now(timezone.utc)


def get(url, **kw):
    r = requests.get(url, headers={**UA, **kw.pop("headers", {})}, timeout=25, **kw)
    r.raise_for_status()
    return r


def item(source, eid, title, url, posted_at=None, thumb=None, **metrics):
    return dict(source=source, external_id=str(eid)[:300], title=html.unescape(title or "")[:300], url=url,
                posted_at=posted_at.isoformat() if posted_at else None,
                thumbnail=thumb, metrics={k: v for k, v in metrics.items() if v is not None},
                last_seen=now().isoformat())


def hours_since(dt):
    return max((now() - dt).total_seconds() / 3600, 1) if dt else None


# ---------- Reddit ----------
_reddit_auth = None


def _reddit():
    """Official OAuth API if REDDIT_CLIENT_ID is set, else public .json (often blocked from cloud IPs)."""
    global _reddit_auth
    cid, sec = os.getenv("REDDIT_CLIENT_ID"), os.getenv("REDDIT_CLIENT_SECRET")
    if not cid:
        return "https://www.reddit.com", UA, ".json"
    if not _reddit_auth:
        tok = requests.post("https://www.reddit.com/api/v1/access_token", auth=(cid, sec), headers=UA, timeout=20,
                            data={"grant_type": "client_credentials"}).json()["access_token"]
        _reddit_auth = {"Authorization": f"bearer {tok}"}
    return "https://oauth.reddit.com", _reddit_auth, ""


_json_blocked = False  # set once Reddit refuses the keyless JSON endpoint; RSS is used from then on


def _parse_reddit_rss(xml_bytes):
    """Reddit Atom feed -> items. No vote counts in RSS, so these items only count as mentions."""
    out = []
    for e in ET.fromstring(xml_bytes):
        if e.tag.split("}")[-1] != "entry":
            continue
        f = {c.tag.split("}")[-1]: c for c in e}
        when = f.get("published") if f.get("published") is not None else f.get("updated")
        out.append(item("reddit", (f["id"].text or "").removeprefix("t3_"), f["title"].text or "", f["link"].get("href"),
                        datetime.fromisoformat(when.text) if when is not None else None,
                        f["thumbnail"].get("url") if "thumbnail" in f else None,
                        subreddit=f["category"].get("term") if "category" in f else None, via="rss"))
    return out


def _reddit_rss(path, params):
    r = get(f"https://www.reddit.com{path}.rss", params={k: v for k, v in params.items() if k in ("t", "q", "sort")})
    time.sleep(2.5)
    return _parse_reddit_rss(r.content)


def _reddit_posts(path, params):
    global _json_blocked
    base, h, ext = _reddit()
    if ext and _json_blocked:
        return _reddit_rss(path, params)
    try:
        data = get(f"{base}{path}{ext}", headers=h, params={"limit": 50, "raw_json": 1, **params}).json()
    except requests.HTTPError as e:
        if not ext or e.response.status_code not in (403, 429):
            raise
        out = _reddit_rss(path, params)  # raises too if the sub itself is private/banned
        _json_blocked = True
        return out
    out = []
    for c in data["data"]["children"]:
        d = c["data"]
        if d.get("stickied") or d.get("over_18"):
            continue
        t = datetime.fromtimestamp(d["created_utc"], timezone.utc)
        thumb = (d.get("preview", {}).get("images") or [{}])[0].get("source", {}).get("url") \
            or (d["thumbnail"] if str(d.get("thumbnail", "")).startswith("http") else None)
        out.append(item("reddit", d["id"], d["title"], "https://www.reddit.com" + d["permalink"], t, thumb,
                        score=d["score"], comments=d["num_comments"], subreddit=d["subreddit"],
                        velocity=round(d["score"] / hours_since(t), 1)))
    if not ext:
        time.sleep(0.7)  # OAuth limit is 100 req/min
    else:
        time.sleep(2.5)  # be polite on the unauthenticated endpoint
    return out


def reddit(settings):
    """Skips listings Reddit refuses (private sub, rate limit) and keeps going; fails only if every one failed."""
    out, last_err, rate_limited = [], None, 0
    for sub in settings["reddit_subs"]:
        for listing, extra in (("rising", {}), ("top", {"t": "day"})):
            try:
                out += _reddit_posts(f"/r/{sub}/{listing}", extra)
            except requests.HTTPError as e:
                if e.response.status_code not in (403, 404, 429):
                    raise
                last_err = e
                if e.response.status_code == 429:
                    rate_limited += 1
                    if rate_limited >= 4:  # Reddit is throttling this IP hard - stop, keep what we have
                        return out if out else (_ for _ in ()).throw(e)
                    time.sleep(15)
    if not out and last_err:
        raise last_err
    return out


def reddit_search(term):
    return _reddit_posts("/search", {"q": f'"{term}"', "sort": "top", "t": "week"})


# ---------- YouTube (Data API v3; search = 100 quota units, videos = 1) ----------
def is_outlier(views, subs, min_views=5000, ratio=3):
    """Early signal: a video far outperforming its channel's size. Hidden subscriber counts don't qualify."""
    return subs is not None and views >= min_views and views >= ratio * max(subs, 1000)


def youtube_search(queries, days=4, per_query=25, outliers_only=False):
    key = os.getenv("YOUTUBE_API_KEY")
    if not key:
        raise Skip("YOUTUBE_API_KEY not set")
    after = (now() - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    found = {}
    for q in queries:
        r = get("https://www.googleapis.com/youtube/v3/search", params=dict(
            part="snippet", q=q, type="video", order="viewCount", publishedAfter=after,
            maxResults=per_query, regionCode="US", relevanceLanguage="en", key=key)).json()
        for it in r.get("items", []):
            found[it["id"]["videoId"]] = q
    videos, ids = [], list(found)
    for i in range(0, len(ids), 50):
        videos += get("https://www.googleapis.com/youtube/v3/videos",
                      params=dict(part="snippet,statistics", id=",".join(ids[i:i + 50]), key=key)).json().get("items", [])
    chans = list({v["snippet"]["channelId"] for v in videos})
    subs = {}
    for i in range(0, len(chans), 50):  # 1 quota unit per 50 channels
        for c in get("https://www.googleapis.com/youtube/v3/channels",
                     params=dict(part="statistics", id=",".join(chans[i:i + 50]), key=key)).json().get("items", []):
            st = c.get("statistics", {})
            subs[c["id"]] = None if st.get("hiddenSubscriberCount") else int(st.get("subscriberCount", 0))
    out = []
    for v in videos:
        s, st = v["snippet"], v.get("statistics", {})
        t = datetime.fromisoformat(s["publishedAt"].replace("Z", "+00:00"))
        views, sub = int(st.get("viewCount", 0)), subs.get(s["channelId"])
        if outliers_only and not is_outlier(views, sub):
            continue
        out.append(item("youtube", v["id"], s["title"], f"https://www.youtube.com/watch?v={v['id']}", t,
                        (s.get("thumbnails", {}).get("high") or {}).get("url"),
                        views=views, likes=int(st.get("likeCount", 0)), comments=int(st.get("commentCount", 0)),
                        channel=s.get("channelTitle"), channel_subs=sub, query=found[v["id"]],
                        outlier=round(views / max(sub, 1000), 1) if sub is not None else None,
                        velocity=round(views / hours_since(t), 1)))
    return out


def youtube(settings):
    """Discovery: last 2 days, 50 per query, keep only small-channel breakouts (not what's already big)."""
    return youtube_search(settings["youtube_queries"], days=2, per_query=50, outliers_only=True)


# ---------- Google Trends (public "Trending now" RSS; no official API) ----------
def _traffic(s):
    s = (s or "").replace(",", "").replace("+", "").strip().upper()
    mult = {"K": 1e3, "M": 1e6}.get(s[-1:], 1)
    try:
        return int(float(s.rstrip("KM")) * mult)
    except ValueError:
        return None


def google_trends(settings):
    root = ET.fromstring(get("https://trends.google.com/trending/rss", params={"geo": "US"}).content)
    out = []
    for el in root.iter("item"):
        f = {c.tag.split("}")[-1]: (c.text or "") for c in el}  # namespace-agnostic
        title = f.get("title", "")
        t = parsedate_to_datetime(f["pubDate"]) if f.get("pubDate") else None
        out.append(item("google_trends", title.lower(), title,
                        f"https://trends.google.com/trends/explore?q={quote(title)}&date=now%207-d&geo=US", t,
                        f.get("picture") or None, search_volume=_traffic(f.get("approx_traffic"))))
    return out


# ---------- Know Your Meme (no API; reads public listing pages) ----------
_KYM_SKIP = {"submissions", "popular", "trending", "researching", "confirmed", "all", "page", "new", "deadpool",
             "sort", "random", "types", "cultures", "events", "people", "sites", "subcultures"}


def kym(settings):
    """Newest submissions only (pages 1-2): memes just being documented, not the homepage's already-popular picks."""
    out, seen = [], set()
    for n, page in enumerate(("https://knowyourmeme.com/memes/submissions", "https://knowyourmeme.com/memes/submissions/page/2")):
        try:
            text = get(page).text
        except requests.HTTPError:
            if n == 0:
                raise
            break
        for m in re.finditer(r'href="/memes/([a-z0-9][a-z0-9\-]+)"', text):
            slug = m.group(1)
            if slug in seen or slug in _KYM_SKIP:
                continue
            seen.add(slug)
            window = text[max(0, m.start() - 600): m.end() + 600]
            img = re.search(r'(?:data-src|src)="(https://i\.kym-cdn\.com/[^"]+)"', window)
            title = re.search(r'(?:alt|title)="([^"]{3,120})"', window)
            name = re.sub(r"\s*(meme and image examples?|meme examples? image|image examples?|meme examples?|image and|term and|image from the)\.?\s*$", "",
                          title.group(1), flags=re.I).strip() if title else ""
            out.append(item("kym", slug, name or slug.replace("-", " ").title(),
                            f"https://knowyourmeme.com/memes/{slug}", None, img.group(1) if img else None,
                            listing="new submission"))
        time.sleep(2)
    return out


# ---------- Wikipedia (official pageview API) ----------
WIKI = "https://wikimedia.org/api/rest_v1/metrics/pageviews"


def _wiki_top(day):
    r = get(f"{WIKI}/top/en.wikipedia/all-access/{day:%Y/%m/%d}").json()
    return r["items"][0]["articles"]


def wikipedia(settings):
    """Articles in yesterday's top 1000 that were NOT there a week earlier = new attention spikes."""
    for back in (1, 2):
        try:
            day = now() - timedelta(days=back)
            today = _wiki_top(day)
            break
        except requests.HTTPError:
            continue
    else:
        raise RuntimeError("no recent Wikipedia top list")
    before = {a["article"] for a in _wiki_top(day - timedelta(days=7))}
    fresh = [a for a in today if a["article"] not in before and ":" not in a["article"] and a["article"] != "Main_Page"]
    return [item("wikipedia", a["article"], a["article"].replace("_", " "),
                 f"https://en.wikipedia.org/wiki/{quote(a['article'])}", None, None,
                 views=a["views"], rank=a["rank"], day=f"{day:%Y-%m-%d}")
            for a in fresh[:80]]


def wiki_daily(title, days=60):
    """[(YYYY-MM-DD, views)] for one article; empty list if not found."""
    end, start = now() - timedelta(days=1), now() - timedelta(days=days)
    try:
        r = get(f"{WIKI}/per-article/en.wikipedia/all-access/user/{quote(title.replace(' ', '_'), safe='')}"
                f"/daily/{start:%Y%m%d}00/{end:%Y%m%d}00").json()
    except requests.HTTPError:
        return []
    return [(x["timestamp"][:4] + "-" + x["timestamp"][4:6] + "-" + x["timestamp"][6:8], x["views"]) for x in r["items"]]


# ---------- Roblox (public endpoints used by roblox.com itself) ----------
def roblox_games(terms, limit=12):
    """Search Roblox for games matching any term; returns measured stats. `name_match` = term appears in name/desc."""
    uids = []
    for term in terms[:2]:
        params = dict(searchQuery=term, pageType="all", sessionId=str(uuid.uuid4()))
        try:
            r = get("https://apis.roblox.com/search-api/omni-search", params=params).json()
        except requests.HTTPError as e:
            if e.response.status_code != 429:
                raise
            time.sleep(20)  # Roblox rate limit: wait once, then retry
            r = get("https://apis.roblox.com/search-api/omni-search", params=params).json()
        time.sleep(3)
        for group in r.get("searchResults", []):
            for c in group.get("contents", []):
                if c.get("universeId") and c["universeId"] not in uids:
                    uids.append(c["universeId"])
    uids = uids[:limit * 2]
    if not uids:
        return []
    ids = ",".join(map(str, uids))
    games = get("https://games.roblox.com/v1/games", params={"universeIds": ids}).json().get("data", [])
    votes = {v["id"]: v for v in get("https://games.roblox.com/v1/games/votes", params={"universeIds": ids}).json().get("data", [])}
    icons = {i["targetId"]: i.get("imageUrl") for i in get(
        "https://thumbnails.roblox.com/v1/games/icons",
        params=dict(universeIds=ids, size="150x150", format="Png", returnPolicy="PlaceHolder")).json().get("data", [])}
    words = [t.lower() for t in terms if len(t) > 2]
    out = []
    for g in games:
        text = f"{g.get('name', '')} {g.get('description') or ''}".lower()
        v = votes.get(g["id"], {})
        up, down = v.get("upVotes", 0), v.get("downVotes", 0)
        out.append(dict(name=g["name"], url=f"https://www.roblox.com/games/{g['rootPlaceId']}",
                        creator=(g.get("creator") or {}).get("name"), visits=g.get("visits", 0),
                        playing=g.get("playing", 0), favorites=g.get("favoritedCount", 0),
                        like_ratio=round(up / (up + down), 2) if up + down else None,
                        created=g.get("created", "")[:10], updated=g.get("updated", "")[:10],
                        icon=icons.get(g["id"]), name_match=any(w in text for w in words)))
    out.sort(key=lambda g: (not g["name_match"], -g["visits"]))
    return out[:limit]


SOURCES = {"reddit": reddit, "youtube": youtube, "google_trends": google_trends, "kym": kym, "wikipedia": wikipedia}


def engagement(it):
    """One comparable number per item. ponytail: hand-tuned unit weights; only ratios over time matter."""
    m = it.get("metrics", {})
    return (m.get("score", 0) + 2 * m.get("comments", 0) + m.get("views", 0) / 100 + m.get("likes", 0)
            + m.get("search_volume", 0) / 10 + (20 if it["source"] == "kym" else 0) + (10 if m.get("via") == "rss" else 0))


if __name__ == "__main__":  # offline self-check of parsers that don't need the network
    assert _traffic("200+") == 200 and _traffic("2,000+") == 2000 and _traffic("20K+") == 20000 and _traffic("") is None
    assert engagement({"source": "youtube", "metrics": {"views": 1000, "likes": 5}}) == 15
    i = item("x", 1, "a &amp; b", "u", now(), None, score=3, nothing=None)
    assert i["title"] == "a & b" and "nothing" not in i["metrics"]
    rss = b'''<feed xmlns="http://www.w3.org/2005/Atom" xmlns:media="http://search.yahoo.com/mrss/"><title>rising</title>
      <entry><category term="memes" label="r/memes"/><id>t3_abc123</id><link href="https://www.reddit.com/r/memes/comments/abc123/x/"/>
      <updated>2026-11-28T10:00:00+00:00</updated><published>2026-11-28T09:00:00+00:00</published><title>Grimace Lad is back</title>
      <media:thumbnail url="https://b.thumbs.redditmedia.com/x.jpg"/></entry></feed>'''
    (r,) = _parse_reddit_rss(rss)
    assert r["external_id"] == "abc123" and r["title"] == "Grimace Lad is back" and r["metrics"] == {"subreddit": "memes", "via": "rss"}
    assert r["posted_at"].startswith("2026-11-28T09") and r["thumbnail"].endswith("x.jpg") and engagement(r) == 10
    print("sources ok")
