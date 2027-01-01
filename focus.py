"""Find short literal source spans, independent of any publisher or answer key."""

import re

# Remove trailing output directions only. Keep the actual subject, even when it
# comes before the last imperative. Never remove the only clause in a query.
TAIL = re.compile(
    r"(?i)(?<=[.?!])\s+(?:(?:give|provide|return|include|use|supply|show|extract|cite)\s+(?:me\s+)?(?:the\s+|a\s+)?(?:short\s+)?(?:exact|literal|verbatim|quotes?|citations?|wording|sources?|evidence|only\s+json)\b|quote\s+(?:the\s+|verbatim\b|exactly\b)|max\s+\d+\s+words\b)"
)
SWITCH = re.compile(r"(?<![\w-])-{1,2}[a-zA-Z][\w-]*")
FULL_DATE = re.compile(
    r"\b(?:\d{4}[-/]\d{1,2}[-/]\d{1,2}|(?:\d{1,2}\s+)?(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(?:\d{1,2}(?:st|nd|rd|th)?[,]?\s+)?(?:19|20)\d\d)\b",
    re.I,
)
LABEL = re.compile(
    r"(?i)\b(?:[a-z][a-z-]+\s+)?(?:number|date|place|limit|period|quota|capacity|rate|size|price|version|status)\b"
)
MONEY = re.compile(r"[$€£¥]\s*\d|\d\s*(?:USD|EUR|GBP)\b", re.I)


def clean_query(query):
    s = TAIL.split(query, maxsplit=1)[0].strip()
    return s if len(s) > 7 else query


def clip(d, lo, hi, heading=""):
    text = d["text"]
    left = max(0, lo)
    right = min(hi, len(text))
    if left and not text[left - 1].isspace():
        space = text.find(" ", left, min(left + 26, right))
        if space >= 0:
            left = space + 1
    if right < len(text) and not text[right].isspace():
        space = text.rfind(" ", max(left, right - 22), right)
        if space > left:
            right = space
    while left < right and text[left].isspace():
        left += 1
    while right > left and text[right - 1].isspace():
        right -= 1
    return dict(
        text=text[left:right],
        heading=heading,
        lo=left,
        hi=right,
        url=d["url"],
        sha=d["sha"],
        received=d["received"],
    )


def terms(q):
    return set(re.findall(r"[a-z]{3,}", q.lower())) - {
        "and",
        "the",
        "for",
        "which",
        "what",
        "with",
        "that",
        "from",
        "give",
        "quote",
        "verbatim",
        "this",
        "option",
        "flag",
        "are",
        "how",
        "does",
        "about",
        "when",
        "options",
        "flags",
    }


def windows(d, q):
    """Anchor a window at each requested switch, code or field before ranking prose."""
    raw = d["text"]
    result = []
    keys = terms(q)

    def add(a, b):
        row = clip(d, a, b)
        if len(row["text"]) > 3 and not any(
            min(row["hi"], x["hi"]) - max(row["lo"], x["lo"])
            > 0.48 * min(len(row["text"]), len(x["text"]))
            for x in result
        ):
            result.append(row)

    def hits(s):
        return len(keys.intersection(re.findall(r"[a-z]{3,}", s.lower())))

    flags = list(dict.fromkeys(SWITCH.findall(q)))[:6]
    if flags:
        options = {k: [] for k in flags}
        for m in SWITCH.finditer(raw):
            if m[0] not in options:
                continue
            i = m.start()
            words = raw[i : m.end() + 118]
            # Definitions and alias lists are better evidence than shell examples.
            match = hits(words) + 0.4 * hits(raw[max(0, i - 42) : i])
            if re.match(
                r"^(?:\S+)(?:\s*[,/]\s*-|\s*=?\s*<|\s+\[|\s+¶|\s+[A-Z][a-z])", words
            ):
                match += 2
            if re.search(r"[,/]\s*$", raw[max(0, i - 4) : i]):
                match += 1
            if re.search(r"\s\$\s+\S+\s+$", raw[max(0, i - 22) : i]):
                match -= 2
            if re.match(r"^\S+[^¶]{0,34}¶", words):
                match += 5
            if re.match(
                r"^\S+\s+(?:[A-Z][a-z]+|enable|disable|remove|specify|print)\b", words
            ):
                match += 2.5
            if re.search(r"-\w\s*,\s*$", raw[max(0, i - 8) : i]):
                match += 3
            if len(SWITCH.findall(words)) >= 5:
                match -= 8
            options[m[0]].append((match, -i))
        for flag, choices in options.items():
            if choices:
                i = -max(choices)[1]
                if not any(flag in SWITCH.findall(row["text"]) for row in result):
                    result.append(clip(d, i - 32, i + len(flag) + 135))
        if result:
            return result
    if not flags and re.search(r"(?i)\b(?:flags?|options?|switches?)\b", q):
        for part in re.split(r"(?i)\s+and\s+", q)[:3]:
            wanted = terms(part)
            candidates = []
            for m in SWITCH.finditer(raw):
                body = raw[m.end() : m.end() + 110]
                count = len(wanted.intersection(re.findall(r"[a-z]{3,}", body.lower())))
                alias = terms(m[0]) & wanted
                count += 2 * len(alias)
                if count >= 2:
                    candidates.append(
                        (
                            count
                            + bool(
                                re.match(
                                    r"\s+(?:[A-Z][a-z]+|enable|remove|disable|print)\b",
                                    body,
                                )
                            ),
                            -m.start(),
                        )
                    )
            if candidates:
                pos = -max(candidates)[1]
                add(pos - 18, pos + 153)
        if result:
            return result
    for code in list(dict.fromkeys(re.findall(r"(?<![\w.,])\d{3}(?![\w]|[.,]\d)", q)))[
        :5
    ]:
        choices = [
            (hits(raw[max(0, m.start() - 25) : m.end() + 52]), -m.start())
            for m in re.finditer(r"(?<![\w.])" + code + r"(?![\w.])", raw)
        ]
        if choices:
            i = -max(choices)[1]
            add(i - 20, i + 105)
    if result:
        return result
    if re.search(
        r"(?i)\b(date|when|born|released|published|announced|died|birthday)\b", q
    ):
        versions = set(re.findall(r"\b\d+(?:\.\d+)+\b", q))

        if len(versions) > 1:
            return []

        def rate(m):
            prev = raw[max(0, m.start() - 110) : m.start()]
            s = prev + raw[m.start() : m.end() + 100]
            score = hits(s) + 1.4 * hits(prev[-40:])
            if versions & set(re.findall(r"\b\d+(?:\.\d+)+\b", s)):
                score += 5
            if re.search(
                r"(?i)(posted|published|announced|released|date)\b.{0,30}$", prev
            ):
                score += 2
            if re.search(r"(?i)(last updated|modified|copyright)", s):
                score -= 4
            if re.search(r"(?i)\b(born|birth|birthday)\b", q) and re.search(
                r"(?i)\b(born|birth)\b.{0,20}$", prev
            ):
                score += 5
            return score

        best = max(FULL_DATE.finditer(raw), key=rate, default=None)
        if best and rate(best) >= 2:
            add(best.start() - 82, best.end() + 82)
    for label in dict.fromkeys(x[0].lower() for x in LABEL.finditer(q)):
        if " " not in label or not terms(label.split()[0]):
            continue
        matched = list(re.finditer(r"\b" + re.escape(label) + r"\b", raw, re.I))
        if matched:
            best = max(
                matched,
                key=lambda m: hits(raw[max(0, m.start() - 55) : m.end() + 100])
                + 3
                * bool(
                    re.match(
                        r"\s*[:|]?\s*(?:[$€£]?\d|[A-Z])", raw[m.end() : m.end() + 20]
                    )
                ),
            )
            add(best.start() - 37, best.end() + 128)
    return result[:3]
