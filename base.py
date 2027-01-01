"""Shared public reader, POSIX only."""

import json
import os
import time
import hashlib
import subprocess
import tempfile
import fcntl
from urllib.parse import urlsplit, urlunsplit
from pathlib import Path
import re
import unicodedata


def norm(s):
    return " ".join(re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", s).casefold()))


def validate(raw, domains):
    if (
        not isinstance(raw, str)
        or len(raw) > 1800
        or any(c.isspace() or c in "\\\x00" for c in raw)
    ):
        raise ValueError("Invalid address")
    u = urlsplit(raw)
    host = (u.hostname or "").lower()
    if not any(host == d or host.endswith("." + d) for d in domains):
        raise ValueError("Use the official vendor domain only")
    if (
        u.scheme != "https"
        or u.port not in (443, None)
        or u.username is not None
        or u.password is not None
    ):
        raise ValueError("Only public HTTPS sources")
    if u.query and re.search(
        r"(?i)auth|token|key|session|bearer|signature|secret|password|credential|sid=|email=",
        u.query,
    ):
        raise ValueError("No credentials")
    if re.match(r"^api[.]", host) or re.match(
        r"^/(?:api/|login|logout|oauth/|auth/)", u.path
    ):
        raise ValueError("Public pages only")
    return urlunsplit(("https", host, u.path or "/", u.query, ""))


def digest(s):
    return hashlib.sha256(s.encode()).hexdigest()


def get_doc(folder, exe, url):
    with tempfile.TemporaryDirectory(dir=folder) as td:
        path = Path(td) / "page.json"
        # This reader only uses the URL. No agent question or answer is shared.
        path.write_text(json.dumps([{"id": 1, "url": url}]))
        started = time.time()
        p = subprocess.run(
            [exe, str(path), "js" if os.environ.get("RELAY_JS") == "1" else "static"],
            capture_output=True,
            stdin=subprocess.DEVNULL,
            timeout=14,
            env={"TMPDIR": td, "PATH": "/usr/bin:/bin", "JOBS": "1"},
            cwd=td,
            check=True,
        )
        record = json.loads(p.stdout)
        body = record.get("text", "") if record["status"] == 200 else ""
        return dict(
            text=body,
            url=url,
            started=started,
            received=time.time(),
            status=record["status"],
            **{k: record[k] for k in ("paths", "moved") if k in record},
            size=record["bytes"],
            engine_ms=record["ms"],
            provider="local",
            sha=digest(body),
        )


def cached(folder, url, actor, fetch, ttl=1800):
    # File lock coalesces in-flight requests across independent Claude Code processes.
    tick = time.time()
    key = digest("relay-public-v1 " + url)
    path = folder / (key + ".json")
    with (folder / (key + ".lock")).open("a") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        now = time.time()
        if path.is_file():
            try:
                d = json.loads(path.read_text())
                if (
                    d["url"] == url
                    and 0 <= now - d["received"] < ttl
                    and d["sha"] == digest(d["text"])
                    and d["status"] == 200
                    and d["text"]
                ):
                    return d, ("join" if d["received"] > tick else "hit"), now - tick
            except (ValueError, KeyError, TypeError):
                pass
        d = fetch()
        d["actor"] = actor
        if d["status"] == 200 and d["text"].strip():
            with tempfile.NamedTemporaryFile(mode="w", dir=folder, delete=False) as tmp:
                json.dump(d, tmp)
            os.replace(tmp.name, path)
        return d, "miss", now - tick


def address(raw, domains=None):
    if not isinstance(raw, str):
        raise ValueError("URL required")
    h = urlsplit(raw).hostname or ""
    if raw != raw.strip() or urlsplit(raw).netloc.lower() not in (h, h + ":443"):
        raise ValueError("Invalid host")
    if not re.fullmatch(r"(?:[a-z0-9][a-z0-9-]*\.)+[a-z]{2,63}", h):
        raise ValueError("Public domain required")
    if domains is not None and h not in domains:
        raise ValueError("Host outside team scope")
    if h.endswith((".internal", ".local", ".localhost", ".home", ".lan", ".onion")):
        raise ValueError("Public HTTPS only")
    if re.search(r"[\x00-\x20\x7f]", raw):
        raise ValueError("Invalid link")
    return validate(raw, [h])
