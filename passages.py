"""Extract literal, addressable passages from locally acquired public documents."""

import re
import json
import collections
import math
from base import digest, validate, norm
from evidence import indexed
from pathlib import Path

SKIP = set(
    """a about additional after all allowed an amount and are as at average be billed by can current default did do does for from give how if in included includes including into is it limit limits many maximum minimum month monthly number of on one or overall per plan plans pricing size that the this tier to unit usd use what when which with without would year your""".split()
)
ALIASES = {}
for group in (
    "email emails messages message",
    "annually annual yearly",
    "max maximum",
    "storage space disk capacity",
    "transfer bandwidth egress outbound",
    "compute computing",
    "action actions",
    "rate rates",
    "attachment attachments attached",
    "domain domains",
    "calls requests",
    "allowance included includes include",
    "retention retain retained history",
    "user users",
    "price pricing costs cost prices",
    "automation automated",
    "team teams",
    "limits limit limited",
    "logs logging log",
    "minutes minute min mins",
    "files file",
    "uploads upload",
    "monthly month mo",
    "memory ram",
    "database databases",
    "contacts contact",
    "workspace workspaces",
    "premium premium",
    "year years",
    "second seconds",
    "collaborator collaborators",
    "days day",
    "gb gib",
    "mb mib",
    "tb tib",
):
    vals = group.split()
    for v in vals:
        ALIASES[v] = vals[0]


def tokens(text):
    return [
        ALIASES.get(w, w[:-1] if w.endswith("s") and len(w) > 4 else w)
        for w in norm(text).split()
        if len(w) > 1 or w.isdigit()
    ]


def meaningful(q):
    keys = set(tokens(" ".join(t for t in norm(q).split() if t not in SKIP)))
    if not keys:
        keys = set(tokens(q)) - set(tokens("the of on in per by monthly amount"))
    return keys


def amount(text):
    return bool(
        re.search(
            r"\d|\bunlimited\b|\bfree\b|\bnone\b|\bno (?:additional|extra) (?:fee|cost)|\bup to\b",
            text,
            re.I,
        )
    )


def source(root, d):
    raw = d["text"]
    rows = indexed(root, d, {})
    # Adjacent w/o middle rows cannot be stitched into a single quote.
    for r in rows:
        start, end = r["l"], r["r"]
        if not 0 <= start < end <= len(raw):
            continue
        label = r["h"]
        body = raw[start:end]
        if len(body) > 950:
            continue
        yield dict(
            text=body,
            heading=label,
            lo=start,
            hi=end,
            url=d["url"],
            sha=d["sha"],
            received=d["received"],
        )


def narrow(x, q, limit=335):
    s = x["text"]
    left = 0
    right = len(s)
    if right > limit:
        matches = [m for m in re.finditer(r"\w+", s) if q.intersection(tokens(m[0]))]
        offsets = [0, max(0, len(s) - limit)] + [
            min(len(s) - limit, max(0, m.start() - 90)) for m in matches
        ]

        def score(i):
            body = s[i : i + limit]
            seq = tokens(body)
            return (
                len(q.intersection(seq)),
                int(amount(body)),
                sum(w in q for w in seq),
                -i,
            )

        left = max(offsets, key=score)
        right = min(len(s), left + limit)
        if left and s[left - 1].isalnum():
            left = max(0, s.rfind(" ", max(0, left - 24), left) + 1 or left)
        if right < len(s) and s[right - 1].isalnum():
            end = s.find(" ", right, right + 25)
            if end >= 0:
                right = end
    return dict(x, text=s[left:right], lo=x["lo"] + left, hi=x["lo"] + right)


def choose(root, docs, qs, strict=False, budget=2100):
    rows = [x for d in docs for x in source(root, d)]
    keys = [meaningful(q) for q in qs]
    if not rows:
        return [], "no_material"
    texts = [tokens(x["text"]) for x in rows]
    hdr = [set(tokens(x["heading"])) for x in rows]
    df = collections.Counter(w for s in texts for w in set(s))
    ranks = []
    for q, f in zip(qs, keys):
        seq = tokens(q)
        bigrams = set(zip(seq, seq[1:]))
        targets = set(seq) - set(
            tokens("the that and per in of for plans included a at what is")
        )
        weight = {w: (1.3 + min(2, math.log((len(rows) + 2) / (df[w] + 1)))) for w in f}
        wmax = sum(weight.values()) or 1
        top = []
        for j, (row, t) in enumerate(zip(rows, texts)):
            b = set(t)
            h = hdr[j]
            hits = (b | h) & f
            words = b & f
            if not words:
                continue
            cov = sum(weight[w] for w in sorted(hits)) / wmax
            overlap = len(bigrams.intersection(zip(t, t[1:])))
            cash = amount(row["text"])
            val = (
                4 * cov
                + 0.32 * len(words)
                + 0.68 * min(4, overlap)
                + 0.28 * len(targets & (b | h))
                + 0.44 * bool(h)
                + 0.8 * cash
            )
            if (
                h
                and "|" in row["text"]
                and f.intersection(tokens(row["text"].split("|")[1]))
            ):
                val += 0.45
            val -= len(row["text"]) / 900
            key = (cov >= 0.72 and cash and len(words) >= min(2, len(f))) or (
                cov >= 0.99 and cash and len(words) > 0
            )
            top.append((round(val, 6), int(key), -j))
        ranks.append(sorted(top, reverse=True))
    if strict and not all(s and s[0][1] for s in ranks):
        return [], "partial_match"
    if strict:
        for i, q in enumerate(qs):
            x = rows[-ranks[i][0][2]]
            full = set(tokens(x["heading"] + " " + x["text"]))
            specific = (
                keys[i] - set.union(*(k for j, k in enumerate(keys) if i != j))
                if len(keys) > 1
                else keys[i]
            )
            if specific and not specific.intersection(full):
                return [], "missing_field"
    order = []
    for rank in range(2 if strict else 5):
        for i, s in enumerate(ranks):
            if len(s) > rank:
                score, good, neg = s[rank]
                if strict and not good:
                    continue
                order.append(-neg)
    if not order and not strict:
        order = [0, 1] if len(rows) > 1 else [0]
    selected = []
    cost = 0
    for n in dict.fromkeys(order):
        y = narrow(rows[n], set.union(*keys), 260 if strict else 310)
        if any(
            t["sha"] == y["sha"]
            and min(t["hi"], y["hi"]) - max(t["lo"], y["lo"])
            > 0.52 * min(len(t["text"]), len(y["text"]))
            for t in selected
        ):
            continue
        if any(y["text"] == t["text"] for t in selected):
            continue
        size = len(y["text"]) + (
            len(y["heading"])
            if not selected or y["heading"] != selected[-1]["heading"]
            else 0
        )
        if cost + size > budget:
            continue
        selected.append(y)
        cost += size
    if strict:
        for i in range(len(qs)):
            r = rows[-ranks[i][0][2]]
            if not any(
                t["sha"] == r["sha"]
                and (
                    t["lo"] >= r["lo"]
                    and t["hi"] <= r["hi"]
                    or min(t["hi"], r["hi"]) - max(t["lo"], r["lo"]) > 130
                )
                for t in selected
            ):
                return [], "over_budget"
    return selected, ("use" if selected else "empty")


def previous(root, domains, qs, cutoff, ttl=1800):
    docs = []
    for p in sorted(Path(root).glob("*.json")):
        if not re.fullmatch("[a-f0-9]{64}", p.stem):
            continue
        try:
            d = json.loads(p.read_text())
            u = validate(d["url"], domains)
            if p.stem != digest("relay-public-v1 " + u) or d["status"] != 200:
                continue
            if (
                0 <= cutoff - d["received"] < ttl
                and digest(d["text"]) == d["sha"]
                and d["text"]
            ):
                docs.append(d)
        except (OSError, ValueError, TypeError, KeyError):
            continue
    chosen, decision = choose(root, docs, qs, strict=True, budget=800)
    for n, r in enumerate(chosen, 1):
        r["id"] = "P" + str(n)
    return chosen, decision, len(docs)
