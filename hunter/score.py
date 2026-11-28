"""Scoring. Freshness and momentum come from measured data; the judgment scores come from the AI report.
The weighted total is computed here, so it's reproducible."""
import math
from datetime import date, datetime, timezone
from statistics import median

WEIGHTS = dict(freshness=20, momentum=20, game_potential=20, playability=15, viral=10, competition=10, monetization=5)


def clamp(x):
    return max(0, min(100, round(x)))


def freshness(days):
    """Best at 1-14 days since breakout; decays after."""
    if days is None:
        return 50
    if days <= 3:
        return 100
    if days <= 14:
        return clamp(100 - (days - 3) * 3)   # 67 at day 14
    if days <= 30:
        return clamp(67 - (days - 14) * 2)   # 35 at day 30
    if days <= 90:
        return clamp(35 - (days - 30) * 0.4)
    return 5


# How well known it already is (analyst's lifecycle stage) caps freshness: young but already-everywhere isn't early.
AWARENESS_CAP = {"niche": 100, "rising": 75, "mainstream": 35, "peaked": 15, "fading": 10, "unknown": 100}


def ratio_score(r):
    """Growth ratio -> 0..100. 1x=50, 2x=75, 4x+=100, 0.5x=25."""
    return clamp(50 + 25 * math.log2(max(r, 1e-3)))


def momentum(snaps, wiki):
    """snaps: [(datetime, engagement)] oldest first. wiki: [(date_str, views)].
    Returns (score, ratio, signals). Signals list says which measurements were used."""
    ratios, signals = [], []
    if len(snaps) >= 2:
        latest_t, latest = snaps[-1]
        # snapshot closest to 24h before latest (or the earliest one we have)
        prev_t, prev = min(snaps[:-1], key=lambda s: abs((latest_t - s[0]).total_seconds() - 86400))
        hours = max((latest_t - prev_t).total_seconds() / 3600, 1)
        r = (latest + 1) / (prev + 1)
        r = r ** (24 / hours) if hours < 24 else r  # normalize short gaps to a daily rate
        ratios.append(min(r, 50))
        signals.append(f"engagement x{r:.2f}/day over {hours:.0f}h (measured)")
    if len(wiki) >= 10:
        last3 = sum(v for _, v in wiki[-3:]) / 3
        prev7 = sum(v for _, v in wiki[-10:-3]) / 7
        r = (last3 + 1) / (prev7 + 1)
        ratios.append(r)
        signals.append(f"Wikipedia views 3-day avg {last3:.0f} vs prior week {prev7:.0f} (measured)")
    if not ratios:
        return None, None, ["not enough history yet - needs 2+ scans"]
    r = math.exp(sum(math.log(max(x, 1e-3)) for x in ratios) / len(ratios))  # geometric mean
    return ratio_score(r), r, signals


def trajectory(r):
    if r is None:
        return "new"
    return "accelerating" if r >= 1.5 else "declining" if r < 0.8 else "stable"


def wiki_breakout(wiki, mult=5, floor=500):
    """First day views >= mult x baseline (median of the first 14 days). Measured, if found."""
    if len(wiki) < 21:
        return None
    base = max(median(v for _, v in wiki[:14]), 1)
    for d, v in wiki[14:]:
        if v >= max(mult * base, floor):
            return d
    return None


def days_since(d):
    if not d:
        return None
    if isinstance(d, str):
        d = date.fromisoformat(d[:10])
    return (datetime.now(timezone.utc).date() - d).days


def competition_level(v):
    return None if v is None else "low" if v >= 70 else "medium" if v >= 40 else "high"


def coverage_cap(n_platforms):
    return {0: 40, 1: 60, 2: 80}.get(n_platforms, 100)


def total(sub):
    """sub: {name: 0..100}. Missing momentum counts as neutral 50 (flagged in reasons)."""
    return clamp(sum(w * (sub.get(k) if sub.get(k) is not None else 50) / 100 for k, w in WEIGHTS.items()))


if __name__ == "__main__":
    from datetime import timedelta
    assert sum(WEIGHTS.values()) == 100
    assert freshness(2) == 100 and freshness(14) == 67 and freshness(30) == 35 and freshness(400) == 5
    assert min(freshness(2), AWARENESS_CAP["mainstream"]) == 35 and AWARENESS_CAP["niche"] == 100
    assert ratio_score(1) == 50 and ratio_score(2) == 75 and ratio_score(4) == 100 and ratio_score(0.5) == 25
    t0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
    s, r, _ = momentum([(t0, 99), (t0 + timedelta(hours=24), 399)], [])
    assert round(r, 2) == 4.0 and s == 100 and trajectory(r) == "accelerating"
    s, r, _ = momentum([(t0, 100), (t0 + timedelta(hours=6), 100)], [])
    assert s == 50 and trajectory(r) == "stable"
    assert momentum([], [])[0] is None
    wiki = [(f"2026-01-{i + 1:02d}", 100) for i in range(20)] + [("2026-01-21", 900), ("2026-01-22", 3000)]
    assert wiki_breakout(wiki) == "2026-01-21"
    assert total({k: 100 for k in WEIGHTS}) == 100 and total({}) == 50
    assert competition_level(75) == "low" and competition_level(10) == "high"
    print("score ok")
