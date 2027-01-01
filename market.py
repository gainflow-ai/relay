"""Opt-in public Gainflow API adapter for regional price pages."""

from dataclasses import dataclass
import fcntl
import http.client
import json
import os
import re
import time
from urllib.parse import urlsplit
from base import address, digest
from evidence import atomic


@dataclass(frozen=True)
class Market:
    country: str
    currency: str
    limit: int

    def __post_init__(self):
        if not (
            re.fullmatch("[A-Z]{2}", self.country)
            and re.fullmatch("[A-Z]{3}", self.currency)
            and isinstance(self.limit, int)
            and 1 <= self.limit <= 100
        ):
            raise ValueError("Expected country, currency, and a call limit of 1 to 100")


_AMOUNT = r"\d+(?:[.,]\d+)*"
_SPACE = r"[\s*\x60\\]{0,8}"
_SYMBOLS = {"EUR": "€", "GBP": "£", "PLN": "zł", "JPY": "¥"}
_FOREIGN = re.compile(
    r"(?:\b(?:CAD|AUD|NZD|HKD|SGD|BRL|MXN|INR|PLN|EUR|GBP|JPY|CHF)\b"
    r"|(?:CA|AU|NZ|HK|S|C|A|R|MX)\$|zł|€|£|¥|₹)",
    re.I,
)


def currency_seen(text, currency):
    """Match money next to an amount, not a currency menu or metadata token."""
    code = currency.upper()
    if not re.fullmatch(r"[A-Z]{3}", code):
        return False
    marker = rf"(?<![A-Za-z]){code}(?![A-Za-z])"
    if code in _SYMBOLS:
        marker = rf"(?:{marker}|{_SYMBOLS[code]})"
    if code == "USD":
        marker = rf"(?:{marker}|(?<![A-Za-z])US\$)"
    if re.search(
        rf"(?:{marker}{_SPACE}{_AMOUNT}|{_AMOUNT}{_SPACE}{marker})", text, re.I
    ):
        return True
    if code != "USD":
        return False
    # A bare dollar sign is ambiguous on mixed-currency pages. Require an
    # explicit US marker there, but ignore unrelated currency menu entries.
    for match in re.finditer(rf"(?<![a-zA-Z])\${_SPACE}{_AMOUNT}", text):
        start, end = match.span()
        if not _FOREIGN.search(text[max(start - 12, 0) : end + 8]):
            # Ignore generic currency metadata attached to a different price.
            return True
    return False


def reserve(root, limit):
    with (root / "quota.lock").open("a") as f:
        fcntl.flock(f.fileno(), fcntl.LOCK_EX)
        path = root / "quota"
        used = json.loads(path.read_text()) if path.exists() else 0
        if used >= limit:
            raise ValueError("Call limit reached")
        # Count failed attempts too. Safe on crash, and across processes.
        atomic(path, used + 1)


def request_page(url, country, token):
    conn = http.client.HTTPSConnection("api.gainflow.ai", timeout=20)
    try:
        body = json.dumps(
            {"url": url, "formats": ["markdown"], "country": country, "max_age_sec": 0}
        )
        conn.request(
            "POST",
            "/v1/scrape",
            body,
            {"Authorization": "Bearer " + token, "Content-Type": "application/json"},
        )
        response = conn.getresponse()
        if response.status != 200:
            raise ValueError("Provider unavailable")
        raw = response.read(4_000_001)
        if len(raw) > 4_000_000:
            raise ValueError("Document too large")
        return json.loads(raw)
    finally:
        conn.close()


def select(root, url, local, market):
    if not market:
        return local
    if local["status"] == 200 and currency_seen(local["text"], market.currency):
        return dict(local, currency_hint=market.currency)
    token = os.environ.get("GAINFLOW_API_KEY")
    if not token:
        raise ValueError("Regional fallback needs a key")
    if address(url) != url or urlsplit(url).query:
        raise ValueError("Public document required")
    reserve(root, market.limit)
    payload = request_page(url, market.country, token)
    data, meta = payload["data"], payload["meta"]
    final = urlsplit(data.get("final_url") or url)
    text = data["markdown"]
    if (
        meta["status_code"] != 200
        or meta.get("country") != market.country
        or meta.get("partial")
        or meta.get("truncated")
        or final.scheme != "https"
        or final.netloc != urlsplit(url).netloc
        or not text.strip()
        or not currency_seen(text, market.currency)
    ):
        raise ValueError("No matching regional evidence")
    return dict(
        text=text,
        url=url,
        sha=digest(text),
        status=200,
        received=time.time(),
        provider="gainflow",
        country=market.country,
        currency_hint=market.currency,
    )
