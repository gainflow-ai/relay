"""Conservative one-step recovery from public navigation, without search."""

import re
from urllib.parse import urlsplit
from base import address

MISSING = (404, 410)
MOVED = (301, 302, 303, 307, 308)
# Only automatically open ordinary document paths. Reject encoded segments,
# user-specific routes, mutation endpoints, ambiguous or non-public links.
DENY = re.compile(
    r"(?i)(?:^|[/._-])(?:api|auth|oauth|login|logout|signout|signin|register|signup|"
    r"account|user|admin|cart|checkout|pay|buy|delete|remove|update|create|edit|"
    r"cancel|reset|download|unsubscribe|subscribe|confirm|accept|join|callback|"
    r"session|redirect|share|invite|password|token|key|private|internal)(?:$|[/._-])"
)
GENERIC = set(
    "about docs doc documentation help support index html htm articles article page pages en english resources learn guide guides blog with that from this their where what when which have give show each official public".split()
)


def safe_path(path):
    return bool(
        re.fullmatch(r"/[a-zA-Z0-9._/-]{1,299}", path)
        and "//" not in path
        and not any(s.startswith(".") or len(s) > 70 for s in path.split("/"))
        and not DENY.search(path)
        and not re.search(
            r"(?i)\.(?:png|svg|jpe?g|js|css|zip|pdf|json|xml|exe|gz|bin|csv)$", path
        )
    )


def words(text):
    return set(re.findall(r"[a-z0-9]{3,}", text.casefold())) - GENERIC


def destination(doc, requested, hosts, question):
    src = urlsplit(requested)
    if doc["status"] in MOVED:
        try:
            url = address(doc.get("moved"), hosts)
        except (ValueError, TypeError):
            return None
        target = urlsplit(url)
        a, b = src.hostname, target.hostname
        if not (a == "www." + b or b == "www." + a):
            return None
        if target.query or not (target.path == "/" or safe_path(target.path)):
            return None
        return url
    if doc["status"] not in MISSING:
        return None
    guessed = words(src.path)
    subject = words(question)
    end = words(src.path.rstrip("/").rsplit("/", 1)[-1])
    scores = {}
    for path in doc.get("paths", [])[:180]:
        if not safe_path(path) or path == src.path:
            continue
        leaf = words(path.rstrip("/").rsplit("/", 1)[-1])
        overlap = leaf & (subject | end)
        if not overlap or not (leaf & subject or (leaf == end and end)):
            continue
        tokens = words(path)
        # Never choose a different release, plan period or numeric entity by proximity.
        ids = set(re.findall(r"(?<![a-z])\d+(?:\.\d+)*", path.lower()))
        if ids and not ids <= set(
            re.findall(
                r"(?<![a-z])\d+(?:\.\d+)*", src.path.lower() + " " + question.lower()
            )
        ):
            continue
        if (
            len(overlap) < 2
            and leaf != end
            and not (leaf <= subject and len(leaf) == 1)
        ):
            continue
        score = (
            4 * len(overlap)
            + len(tokens & guessed)
            + 2 * len(leaf & subject)
            - len(leaf - (end | subject))
        )
        if score >= 5:
            scores[path] = score
    if not scores:
        # A known parent collection is preferable to a second invented slug.
        # Avoid arbitrary ancestors and home pages. Require an actual child URL.
        parts = src.path.strip("/").split("/")
        indexes = {
            "pricing",
            "plans",
            "releases",
            "changelog",
            "versions",
            "history",
            "reference",
            "features",
            "commands",
            "downloads",
        }
        for n in range(len(parts) - 2, -1, -1):
            # Named collection followed by a slug or numeric item (including
            # language-specific index files below the item).
            plural = (
                re.fullmatch(r"[a-z]{4,}s", parts[n])
                and n > 0
                and re.fullmatch(r"(?:[a-z]+(?:-[a-z]+)+|[0-9]+)", parts[n + 1])
            )
            if parts[n].lower() in indexes or plural:
                prefix = "/" + "/".join(parts[: n + 1])
                if safe_path(prefix):
                    return address("https://" + src.netloc + prefix + "/", hosts)
        return None
    best = max(scores, key=scores.get)
    if sum(s == scores[best] for s in scores.values()) != 1:
        return None
    return address("https://" + src.netloc + best, hosts)
