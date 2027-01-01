"""Shared snapshot and evidence selection for public technical documents."""

from pathlib import Path
import fcntl
import os
import json
import re
import stat
import tempfile
from base import digest

ROOT = Path(__file__).resolve().parent
ENGINE = ROOT / "rust/target/release/relay-reader"
VERSION = "3"


def plain(s):
    s = re.sub(r"!\[[^]]*\]\([^)]*\)", " ", s)
    s = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", s)
    s = re.sub(r"<sup>.*?</sup>", "", s, flags=re.I)
    s = re.sub(r"<br\s*/?>", " ", s, flags=re.I)
    return " ".join(
        s.replace("*", "").replace(chr(96), "").replace(chr(92), "").split()
    )


def groups(s):
    # Reconstruct rows where a Markdown table survived flattening. Do not infer missing cells.
    cuts = list(re.finditer(r"\|\s+\|(?=\s|[-:]|$)", s))
    out = []
    prev = 0
    for m in cuts:
        out.append((prev, m.start() + 1))
        prev = m.end() - 1
    out.append((prev, len(s)))
    for i, (left, r) in enumerate(out[:-1]):
        part = s[left:r].strip()
        if not re.fullmatch(r"\|(?:\s*:?-+:?\s*\|)+", part) or not i:
            continue
        n = part.count("|") - 1
        h0, h1 = out[i - 1]
        pipes = [m.start() + h0 for m in re.finditer(r"\|", s[h0:h1])]
        if len(pipes) == n and i > 1:
            pipes.insert(0, out[i - 2][1] - 1)
        if len(pipes) < n + 1:
            continue
        begin = pipes[-n - 1]
        head = plain(s[begin:h1])[:280]
        title = s.rfind("## ", max(0, begin - 1400), begin)
        topic = plain(s[title + 3 : begin]).split(" |")[0][:78] if title >= 0 else ""
        for p, q in out[i + 1 :]:
            cell = s[p:q]
            ps = [m.start() for m in re.finditer(r"\|", cell)]
            if len(ps) < 2 or re.match(r"\|\s*[-:]+ *\|", cell):
                break
            stop = p + (ps[n] + 1 if len(ps) > n else ps[-1] + 1)
            if stop - p > 1900:
                break
            yield p, stop, head, topic
            if len(ps) > n + 1:
                break


def index(s):
    pieces = []
    seen = set()

    def push(left, r, h="", topic=""):
        if (left, r) in seen or left >= r:
            return
        seen.add((left, r))
        text = plain(s[left:r])
        if len(text) < 6:
            return
        pieces.append(dict(l=left, r=r, h=h, topic=topic, body=text))

    for p, q, h, t in groups(s):
        push(p, q, h, t)
    # Overlapping passages keep prose and irregular tables searchable.
    for cut in range(0, len(s), 310):
        left = max(0, cut - 95)
        r = min(len(s), cut + 365)
        p = s.rfind(" ", max(0, left - 25), left)
        q = s.find(" ", r, r + 32)
        push(p + 1 if p >= 0 else left, q if q >= 0 else r)
    return pieces


def store(p):
    p = Path(p).resolve()
    p.mkdir(mode=0o700, parents=True, exist_ok=True)
    if p.stat().st_uid != os.getuid() or stat.S_IMODE(p.stat().st_mode) & 0o077:
        raise ValueError("Private directory required")
    return p


def atomic(p, d):
    with tempfile.NamedTemporaryFile(mode="w", dir=p.parent, delete=False) as f:
        json.dump(d, f, ensure_ascii=False)
    os.replace(f.name, p)


def indexed(root, page, meta):
    idx = root / (digest(VERSION + page["sha"]) + ".idx")
    with idx.with_suffix(".idx.lock").open("a") as f:
        fcntl.flock(f.fileno(), fcntl.LOCK_EX)
        try:
            rows = json.loads(idx.read_text())
            meta["index"] = "hit"
        except (OSError, ValueError):
            rows = index(page["text"])
            atomic(idx, rows)
            meta["index"] = "built"
    return rows
