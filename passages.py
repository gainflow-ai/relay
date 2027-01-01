"""Extract literal, addressable passages from locally acquired public documents."""

import re
import json
import collections
import math
from base import digest, validate, norm
from evidence import indexed, plain
from pathlib import Path
from focus import clean_query, windows, FULL_DATE, MONEY

SKIP = set(
    """a about additional after all allowed an amount and are as at average be billed by can current default did do does for from give how if in included includes including into is it limit limits many maximum minimum month monthly number of on one or overall per plan plans pricing size that the this tier to unit usd use what when which with without would year your""".split()
)
ALIASES = {}
for group in (
    "release releases released ship shipped",
    "launch launches launched",
    "retire retired retirement retiring",
    "final last",
    "group groups batch batches",
    "quota quotas limit limits",
    "status statuses",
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
    "quota limits limit limited",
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


VERSION_TOKEN = re.compile(r"(?<![\w.])v?(\d+(?:\.\d+){1,4})(?!\w|\.\d)", re.I)
PRICE = re.compile(
    r"(?:[$€£¥]|\b(?:USD|EUR|GBP|PLN))\s*[\d.,]+|\b\d+(?:[.,]\d+)?\s*(?:USD|EUR|GBP|PLN|zł|€|£)",
    re.I,
)
FLAG = re.compile(r"(?<![\w-])-{1,2}[a-zA-Z][\w-]*")
PRICE_QUERY = re.compile(
    r"\b(?:monthly|annual|annually|billed|rates?|fee|usd|costs?|pric(?:e|ing))\b", re.I
)


def anchors(text, query):
    """Reward literal release numbers, nearby prices and named CLI switches."""
    score = 0.0
    versions = set(VERSION_TOKEN.findall(query))
    if versions:
        exact = versions.intersection(VERSION_TOKEN.findall(text))
        score += 2.6 if exact else -1.6
    if PRICE_QUERY.search(query) and PRICE.search(text):
        score += 0.95
    if re.search(r"\b(?:option|flags?|switch|command)\b", query, re.I) and FLAG.search(
        text
    ):
        score += 0.75
    return score


def compactness(seq, terms):
    """Count distinct requested terms in the densest short passage."""
    if len(terms) < 2:
        return 0
    best = 0
    for j, w in enumerate(seq):
        if w in terms:
            best = max(best, len(terms.intersection(seq[j : j + 14])))
            if best == len(terms):
                break
    return (best - 1) / max(1, len(terms) - 1)


def narrow(x, q, limit=335, query=""):
    s = x["text"]
    left = 0
    right = len(s)
    if right > limit:
        matches = [m for m in re.finditer(r"\w+", s) if q.intersection(tokens(m[0]))]
        offsets = [0, max(0, len(s) - limit)] + [
            min(len(s) - limit, max(0, m.start() - 90)) for m in matches
        ]

        dates = bool(
            re.search(
                r"\b(?:date|launch|launched|ship|released|when|year)\b", query, re.I
            )
        )

        def score(i):
            body = s[i : i + limit]
            seq = tokens(body)
            return (
                len(q.intersection(seq))
                + 1.4 * (dates and bool(DATE.search(body)))
                + anchors(body, query)
                + 0.6 * compactness(seq, q),
                int("status" in q and bool(STATUS.search(body))),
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


DATE = re.compile(
    r"\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.? +\d{1,2}\b|\b(?:19|20)\d{2}[-/]\d{1,2}\b",
    re.I,
)
STATUS = re.compile(
    r"\b(?:experimental|stable|alpha|beta|preview|deprecated|obsolete|unsupported|generally available|end of life)\b",
    re.I,
)
BOILERPLATE = re.compile(
    r"\b(?:all rights reserved|privacy policy|site map|sitemap|accessibility statement|follow us|terms of use|last updated)\b",
    re.I,
)


def facets(question):
    question = clean_query(question)
    numbered = re.split(r"(?:^|\s)(?:\(\d{1,2}\)|\d{1,2}[.)])\s+", question)
    if 3 <= len(numbered) <= 4 and all(s.strip() for s in numbered[1:]):
        return [s.strip() for s in numbered[1:]]
    versions = list(dict.fromkeys(VERSION_TOKEN.findall(question)))
    if 2 <= len(versions) <= 3 and re.search(
        r"\b(dates?|released?|when|published)\b", question, re.I
    ):
        return ["release date " + v for v in versions]
    # Score each requested fact before filling spare space with alternatives.
    # In a multi-sentence request the last sentence often names the fields.
    sentences = re.split(r"(?<=[.!?])\s+(?=[A-Z])", question)
    if len(sentences) > 1 and re.search(
        r"^(give|state|find|report|what|when|how|which)\b", sentences[-1], re.I
    ):
        if not re.search(
            r"(?i)\b(?:verbatim|quote|exact wording|citation)\b", sentences[-1]
        ):
            question = sentences[-1]
    parts = re.split(r"(?i)\s*(?:[?;]|\band\b|\bversus\b)\s*", question)
    parts = [s for s in parts if meaningful(s.strip())]
    return parts[:3] if len(parts) > 1 else [question]


def context_score(row, query, terms, common):
    text = row["text"]
    visible = plain(text) if row["heading"] else text
    value = -2.4 if BOILERPLATE.search(visible) else 0
    if row["heading"] and "|" in visible:
        # A short keyed row is more reliable than an unrelated example with many numbers.
        label = set(tokens(visible.split("|")[1]))
        local = terms - common
        if label & (local or terms):
            value += 1.15 + 1.05 * (len(visible) < 125) + 0.6 * (len(label & terms) > 1)
        if len(visible) > 330:
            value -= 0.5
    if "status" in terms and STATUS.search(visible):
        value += 2.2
    if DATE.search(visible) and re.search(
        r"\b(?:when|date|month|year|launched|ship|released)\b", query, re.I
    ):
        value += 1.9
        if re.search(
            r"\b(?:launch|released?|published|shipped|announced)\b.{0,30}"
            + "(?:"
            + DATE.pattern
            + ")",
            visible,
            re.I,
        ):
            value += 0.7
    if re.search(r"\b(?:reason|why|cause)\b", query, re.I):
        if re.search(
            r"\b(?:caused|due to|because|after|lack of|ran out|run out|result of|led to)\b",
            visible,
            re.I,
        ):
            value += 1.75
    if re.search(r"\b(?:what|when|how|why|which)\b", query, re.I) and re.search(
        r"(?:\s[:=]\s|\s+if\s+|\s+will\s+|¶)", visible
    ):
        value += 0.24
    if row["heading"] and "|" in visible:
        cells = [c.strip() for c in visible.split("|") if c.strip()]
        if cells:
            if terms.intersection(tokens(cells[0])):
                value += 1.8
                if len(cells[0]) < 35 and re.search(r"\d", visible):
                    value += 1.1
            if any(
                w in terms for w in ("price", "overage", "base", "cost")
            ) and MONEY.search(visible):
                value += 1
    if FULL_DATE.search(visible) and re.search(
        r"(?i)\b(?:date|born|release|released|published|when)\b", query
    ):
        value += 1.3
    if re.search(r"(?i)\b(?:flags?|options?|switches)\b", query) and FLAG.search(
        visible
    ):
        value += 2.4
    return value


def choose(root, docs, qs, strict=False, budget=2100):
    focus = []
    if not strict and len(docs) == 1 and len(qs) == 1:
        question = clean_query(qs[0])
        focus = windows(docs[0], question)
        # When every named flag is covered, emitting unrelated alternatives
        # only fills the context window. Keep the exact source spans.
        flags = set(FLAG.findall(question))
        if (
            focus
            and flags
            and flags.issubset({v for r in focus for v in FLAG.findall(r["text"])})
            and sum(len(r["text"]) for r in focus) <= budget
        ):
            return focus, "use"
        codes = set(re.findall(r"(?<![\w.,])\d{3}(?![\w]|[.,]\d)", question))
        if (
            focus
            and len(codes) > 1
            and all(any(code in r["text"] for r in focus) for code in codes)
            and sum(len(r["text"]) for r in focus) <= budget
        ):
            return focus, "use"
    rows = [x for d in docs for x in source(root, d)]
    if not strict and len(qs) == 1:
        qs = facets(qs[0])
    keys = [meaningful(q) for q in qs]
    common = set.intersection(*keys) if len(keys) > 1 else set()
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
            if h and not strict:
                val += 1.2 * len(h & f)
            if (
                not strict
                and re.search(r"[a-fA-F0-9]{32,}", row["text"])
                and not re.search(r"(?i)hash|digest|checksum", q)
            ):
                val -= 10
            val -= len(row["text"]) / 900
            val += context_score(row, q, f, common)
            val += anchors(row["text"], q) + 1.1 * compactness(t, f)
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
                order.append((-neg, i))
    if not order and not strict:
        order = [(j, 0) for j in range(min(2, len(rows)))]
    selected = []
    cost = 0
    for y in focus:
        if cost + len(y["text"]) <= budget:
            selected.append(y)
            cost += len(y["text"])
    for n, i in dict.fromkeys(order):
        y = narrow(
            rows[n], keys[i], 260 if strict else 263 if len(qs) > 1 else 282, qs[i]
        )
        if any(
            t["sha"] == y["sha"]
            and min(t["hi"], y["hi"]) - max(t["lo"], y["lo"])
            > 0.38 * min(len(t["text"]), len(y["text"]))
            for t in selected
        ):
            continue
        if any(
            y["text"] == t["text"] and y["heading"] == t["heading"] for t in selected
        ):
            continue
        size = len(y["text"]) + (
            len(y["heading"])
            if not selected or y["heading"] != selected[-1]["heading"]
            else 0
        )
        if not strict and selected and cost >= 525 and len(selected) >= len(qs):
            break
        if (
            focus
            and not strict
            and selected
            and cost >= 340
            and len(selected) >= len(qs)
        ):
            break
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
