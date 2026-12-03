#!/usr/bin/env python3
"""Deterministic e-commerce candidate scorer (pure stdlib).

LLM extracts facts; this script computes a reproducible 0-100 score.
No network, no randomness, no fabrication: missing history stays missing.
"""

import argparse
import json
import math
import sys
from typing import Any, Dict, List, Optional

WEIGHTS = {
    "value": 35.0,
    "trust": 20.0,
    "rating": 25.0,
    "spec": 10.0,
}
MAX_DEFECT_PENALTY = 25.0
PRICE_HIKE_PENALTY = 15.0
PRICE_HIKE_RATIO = 1.10
LOW_SAMPLE_THRESHOLD = 50

DEFECT_WEIGHTS = {
    "sizing": 0.25,
    "shedding": 0.30,
    "odor": 0.20,
    "light_leak": 0.30,
    "after_sales": 0.25,
}
DEFAULT_DEFECT_WEIGHT = 0.15

SHOP_TRUST = {
    "self": 1.00,
    "self_operated": 1.00,
    "自营": 1.00,
    "official": 1.00,
    "official_flagship": 1.00,
    "官方旗舰": 1.00,
    "官方旗舰店": 1.00,
    "flagship": 0.85,
    "旗舰": 0.85,
    "旗舰店": 0.85,
    "官方": 0.85,
    "pop": 0.50,
    "third_party": 0.50,
    "专营": 0.50,
    "专卖": 0.50,
    "第三方": 0.50,
}


def _clamp(x: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, x))


def _num(value: Any) -> Optional[float]:
    """Return a finite float or None. Never invent numbers."""
    if value is None or isinstance(value, bool):
        return None
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(f) or math.isinf(f):
        return None
    return f


def normalize_rating(value: Any) -> Optional[float]:
    """Accept 0-1 fraction or 0-100 percent; return percent 0-100 or None."""
    f = _num(value)
    if f is None:
        return None
    if 0.0 <= f <= 1.0:
        f *= 100.0
    return _clamp(f, 0.0, 100.0)


def shop_trust(shop_type: Any) -> float:
    if not shop_type:
        return 0.40
    key = str(shop_type).strip().lower()
    if key in SHOP_TRUST:
        return SHOP_TRUST[key]
    # substring match, longest key first for stable precedence
    for token in sorted(SHOP_TRUST, key=len, reverse=True):
        if token in key:
            return SHOP_TRUST[token]
    return 0.40


def value_score(price: Optional[float], avg_7d: Optional[float],
                lowest: Optional[float], list_price: Optional[float]) -> float:
    """Price competitiveness in 0-1. Prefer 7d average, fall back to list."""
    if price is None or price <= 0:
        return 0.5
    if avg_7d is not None and avg_7d > 0:
        ratio = price / avg_7d
        score = _clamp((PRICE_HIKE_RATIO - ratio) / 0.40)
    elif list_price is not None and list_price > 0:
        ratio = price / list_price
        score = _clamp((1.0 - ratio) / 0.50)
    else:
        score = 0.5
    if lowest is not None and lowest > 0 and price <= lowest * 1.02:
        score = _clamp(score + 0.10)
    return score


def rating_confidence(rating_pct: Optional[float], review_count: Optional[float]) -> float:
    """Rating quality shrunk by sample size, 0-1."""
    if rating_pct is None:
        return 0.0
    quality = _clamp((rating_pct - 80.0) / 20.0)
    rc = review_count if review_count is not None and review_count > 0 else 0.0
    sample_factor = _clamp(math.log10(1.0 + rc) / 3.0)  # ~1000 reviews => 1.0
    return quality * (0.5 + 0.5 * sample_factor)


def defect_penalty(tags: List[str]) -> float:
    if not tags:
        return 0.0
    total = 0.0
    for raw in tags:
        tag = str(raw).strip().lower().replace("-", "_").replace(" ", "_")
        total += DEFECT_WEIGHTS.get(tag, DEFAULT_DEFECT_WEIGHT)
    return min(MAX_DEFECT_PENALTY, MAX_DEFECT_PENALTY * _clamp(total))


def score_candidate(c: Dict[str, Any]) -> Dict[str, Any]:
    price = _num(c.get("price"))
    list_price = _num(c.get("list_price"))
    avg_7d = _num(c.get("avg_7d_price"))
    lowest = _num(c.get("lowest_price"))
    rating_pct = normalize_rating(c.get("rating_pct"))
    review_count = _num(c.get("review_count"))
    spec_verified = bool(c.get("spec_verified"))
    raw_tags = c.get("negative_tags") or []
    if isinstance(raw_tags, str):
        raw_tags = [t for t in raw_tags.split(",") if t.strip()]
    tags = [str(t).strip() for t in raw_tags if str(t).strip()]

    flags: List[str] = []

    history_na = avg_7d is None or avg_7d <= 0
    if history_na:
        flags.append("HISTORY_NA")

    price_hike = (
        not history_na and price is not None
        and (price / avg_7d) >= PRICE_HIKE_RATIO - 1e-9
    )
    if price_hike:
        flags.append("PRICE_HIKE_TRAP")

    if review_count is not None and review_count < LOW_SAMPLE_THRESHOLD:
        flags.append("LOW_SAMPLE")

    if not spec_verified:
        flags.append("SPEC_UNVERIFIED")

    if tags:
        flags.append("DEFECT_WARNING")

    v = value_score(price, avg_7d, lowest, list_price)
    t = shop_trust(c.get("shop_type"))
    r = rating_confidence(rating_pct, review_count)
    s = 1.0 if spec_verified else 0.0

    defect_pts = defect_penalty(tags)
    hike_pts = PRICE_HIKE_PENALTY if price_hike else 0.0

    raw = (
        WEIGHTS["value"] * v
        + WEIGHTS["trust"] * t
        + WEIGHTS["rating"] * r
        + WEIGHTS["spec"] * s
        - defect_pts
        - hike_pts
    )
    score = round(_clamp(raw, 0.0, 100.0), 1)

    return {
        "title": c.get("title", ""),
        "sku": c.get("sku", ""),
        "platform": c.get("platform", ""),
        "url": c.get("url", ""),
        "price": price,
        "list_price": list_price,
        "avg_7d_price": avg_7d,
        "lowest_price": lowest,
        "shop_type": c.get("shop_type", ""),
        "rating_pct": rating_pct,
        "review_count": review_count,
        "spec_verified": spec_verified,
        "negative_tags": tags,
        "score": score,
        "flags": flags,
        "breakdown": {
            "value": round(WEIGHTS["value"] * v, 2),
            "trust": round(WEIGHTS["trust"] * t, 2),
            "rating": round(WEIGHTS["rating"] * r, 2),
            "spec": round(WEIGHTS["spec"] * s, 2),
            "defect_penalty": round(-defect_pts, 2),
            "price_hike_penalty": round(-hike_pts, 2),
        },
    }


def rank_candidates(candidates: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    scored = [score_candidate(c) for c in candidates]
    # deterministic: score desc, then price asc (missing last), then sku/title
    scored.sort(key=lambda x: (
        -x["score"],
        x["price"] if x["price"] is not None else float("inf"),
        str(x.get("sku") or ""),
        str(x.get("title") or ""),
    ))
    for i, item in enumerate(scored, 1):
        item["rank"] = i
    return scored


def _fmt_money(v: Optional[float]) -> str:
    if v is None:
        return "N/A"
    return ("%.2f" % v).rstrip("0").rstrip(".")


def _esc(s: Any) -> str:
    return str(s).replace("|", "\\|").replace("\n", " ")


def to_markdown(results: List[Dict[str, Any]]) -> str:
    lines = [
        "| Rank | Score | Title | Platform | Price | Shop | Rating | Reviews | Flags |",
        "| ---: | ---: | :--- | :--- | ---: | :--- | ---: | ---: | :--- |",
    ]
    for r in results:
        title = _esc(r["title"])
        if len(title) > 40:
            title = title[:37] + "..."
        rating = "N/A" if r["rating_pct"] is None else "%.1f%%" % r["rating_pct"]
        reviews = "N/A" if r["review_count"] is None else str(int(r["review_count"]))
        flags = ", ".join(r["flags"]) if r["flags"] else "-"
        lines.append(
            "| %d | %.1f | %s | %s | %s | %s | %s | %s | %s |"
            % (
                r["rank"], r["score"], title, _esc(r["platform"]),
                _fmt_money(r["price"]), _esc(r["shop_type"]),
                rating, reviews, _esc(flags),
            )
        )
    return "\n".join(lines)


def load_candidates(source: str) -> List[Dict[str, Any]]:
    if source == "-" or source is None:
        data = json.load(sys.stdin)
    else:
        with open(source, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    if isinstance(data, dict):
        if "candidates" in data and isinstance(data["candidates"], list):
            data = data["candidates"]
        else:
            data = [data]
    if not isinstance(data, list):
        raise ValueError("input must be a JSON object, list, or {candidates:[...]}")
    return [c for c in data if isinstance(c, dict)]


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Deterministic shopping candidate scorer")
    parser.add_argument("input", nargs="?", default="-",
                        help="JSON file path, or '-'/omitted for stdin")
    parser.add_argument("--format", choices=["md", "json"], default="json",
                        help="output format (default: json)")
    args = parser.parse_args(argv)

    try:
        candidates = load_candidates(args.input)
    except (OSError, ValueError) as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2

    results = rank_candidates(candidates)

    if args.format == "md":
        print(to_markdown(results))
    else:
        print(json.dumps(results, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
