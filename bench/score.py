"""Evaluate all assigned sessions after human review, never just completed answers."""

from collections import Counter
import json
import math
from pathlib import Path
import statistics
import sys
from base import digest, address
import re
from bench.run import catalog, CATALOG, ARMS, schedule


def load(path):
    return json.loads(path.read_text())


def citation_shape(answer, task):
    """Minimum structure only. A reviewer still checks truth and provenance."""
    if not isinstance(answer, str):
        return False
    wrapped = re.fullmatch(r"`{3}(?:json)?\s*(.*?)\s*`{3}", answer.strip(), re.S | re.I)
    try:
        fields = json.loads(wrapped[1] if wrapped else answer)
        if not isinstance(fields, list) or len(fields) != 2:
            return False
        sources = set()
        for item in fields:
            if not isinstance(item, dict) or item.get("value") is None:
                return False
            if (
                not isinstance(item.get("quote"), str)
                or not 1 <= len(item["quote"].split()) <= 16
            ):
                return False
            url = address(item["url"], task["hosts"])
            sources.add(url.partition("?")[0].rstrip("/"))
        return task["category"] != "research" or len(sources) == 2
    except (ValueError, TypeError, KeyError):
        return False


def metric(rows, baseline):
    n = len(rows)
    ok = sum(r["pass"] for r in rows)
    costs = math.fsum(r["usd"] for r in rows)
    times = sorted(r["seconds"] for r in rows)
    diffs = Counter(int(r["pass"]) - int(baseline[r["id"]]["pass"]) for r in rows)
    return dict(
        sessions=n,
        correct=sum(r["correct"] for r in rows),
        grounded=ok,
        grounded_pct=round(100 * ok / n, 2),
        wins_vs_webfetch=diffs[1],
        losses_vs_webfetch=diffs[-1],
        errors=sum(r["error"] for r in rows),
        no_tool=sum(r["calls"] == 0 for r in rows),
        above_requested_calls=sum(r["calls"] > 4 for r in rows),
        webfetch_calls=sum(r["webfetch"] for r in rows),
        relay_calls=sum(r["calls"] - r["webfetch"] for r in rows),
        permission_denials=sum(r["denials"] for r in rows),
        tokens=sum(r["tokens"] for r in rows),
        estimated_usd=round(costs, 8),
        estimated_usd_per_grounded=round(costs / ok, 8) if ok else None,
        p50_seconds=round(statistics.median(times), 4),
        p95_seconds=round(times[math.ceil(0.95 * n) - 1], 4),
    )


def score(base):
    manifest = load(base / "plan.json")
    tasks = catalog()
    if manifest["catalog"] != digest(CATALOG.read_text()):
        raise ValueError("Restore the exact task catalog used in this run")
    waves = list(schedule(tasks, int(manifest["seed"]), manifest["mode"]))
    if manifest["waves"] != json.loads(json.dumps(waves)):
        raise ValueError("Assignment mismatch")
    expected = {(tid, a): i for i, w in enumerate(waves) for tid, a in w}
    labels = load(base / "grades.json")
    rows = {}
    categories = {t["id"]: t["category"] for t in tasks}
    byid = {t["id"]: t for t in tasks}
    for path in (base / "accounting").glob("*.json"):
        r = load(path)
        key = path.stem
        pair = (r["id"], r["arm"])
        if (
            pair in rows
            or pair not in expected
            or r["wave"] != expected[pair]
            or r["key"] != key
        ):
            raise ValueError("Duplicate or unexpected session")
        response = load(base / "responses" / path.name)
        if r.get("missing_usage") or response["id"] != r["id"]:
            raise ValueError("Incomplete accounting or wrong response")
        if any(
            not math.isfinite(r[k]) or r[k] < 0 for k in ("usd", "seconds", "tokens")
        ):
            raise ValueError("Invalid measurements")
        grade = labels[key]
        if any(type(grade.get(k)) is not bool for k in ("values", "evidence")):
            raise ValueError("Review every response before scoring")
        if grade["evidence"] and not grade["values"]:
            raise ValueError("Evidence requires correct facts")
        r["correct"] = grade["values"] and not r["error"]
        r["pass"] = (
            r["correct"]
            and grade["evidence"]
            and r["calls"] > 0
            and citation_shape(response["answer"], byid[r["id"]])
        )
        rows[pair] = r
    if set(expected) != set(rows) or set(labels) != {v["key"] for v in rows.values()}:
        raise ValueError("Missing sessions or extra grades")
    models = {v["main_model"] for v in rows.values()}
    if len(models) != 1:
        raise ValueError("Main model changed during run")
    results = {}
    for group in ["all", *sorted(set(categories.values()))]:
        ids = [t for t, c in categories.items() if group == "all" or group == c]
        baseline = {t: rows[t, "webfetch"] for t in ids}
        results[group] = {a: metric([rows[t, a] for t in ids], baseline) for a in ARMS}
    return dict(
        model=models.pop(), mode=manifest["mode"], cli=manifest["cli"], groups=results
    )


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Pass a run directory with completed grades")
    print(json.dumps(score(Path(sys.argv[1])), indent=2, allow_nan=False))
