"""One-call reads, literal quotes and market hints on synthetic documents."""

from pathlib import Path
from unittest.mock import patch
import unittest
import tempfile
import time
from base import digest
from market import currency_seen
from passages import choose, facets
from swarm import scope, browse, stats


def page(u, text, status=200):
    return dict(text=text, url=u, sha=digest(text), status=status, received=time.time())


class AutoRead(unittest.TestCase):
    def test_currency_context(self):
        for text in [
            "Prices 12 € per month. currency USD",
            "USD is available, PLN 45 a month",
            "CAD $19",
            "49 AUD",
            "GBP 26.00. Currencies USD",
            "USD",
            "USD CAD EUR",
            "A$12",
            "CA$29",
            "USD is listed in the menu",
        ]:
            self.assertFalse(currency_seen(text, "USD"), text)
        for text in [
            "USD 7",
            "$ 12.50",
            "price 15 USD",
            "US$23",
            "Pay 7USD now",
            "USD 15 vs EUR 20",
        ]:
            self.assertTrue(currency_seen(text, "USD"), text)
        for text, c in [
            ("27 zł", "PLN"),
            ("£ 80", "GBP"),
            ("17.00 EUR", "EUR"),
            ("A$19 CAD", "CAD"),
        ]:
            self.assertTrue(currency_seen(text, c))
        self.assertFalse(currency_seen("currency EUR / USD 15", "EUR"))

    def test_automatic_same_host_alternative(self):
        hosts = ["one.example.org", "two.example.org"]
        first = "https://one.example.org/current"
        bad = "https://one.example.org/gone"
        other = "https://two.example.org/gone"
        question = "Gold incoming events"
        with tempfile.TemporaryDirectory() as b:
            ctx = scope(b, "team", hosts)
            body = "Gold includes 900 incoming events and 22 GB of disk per month."
            with patch(
                "swarm.get_doc",
                side_effect=[
                    page(first, body),
                    page(bad, "", 404),
                    page(other, "", 404),
                ],
            ) as reader:
                original = browse(*ctx, question, url=first)
                for _ in range(2):
                    answer = browse(*ctx, question, url=bad)
                    self.assertEqual(answer["route"], "related")
                    self.assertEqual(answer["url"], first)
                    self.assertEqual(answer["requested_url"], bad)
                    self.assertEqual(answer["pin"], original["pin"])
                    for row in answer["excerpts"]:
                        a, z = row["span"]
                        self.assertEqual(body[a:z], row["text"])
                self.assertEqual(
                    browse(*ctx, question, url=other)["route"], "unreadable"
                )
                self.assertEqual(reader.call_count, 3)
                self.assertEqual(stats(ctx[0])["related"], 2)

    def test_numbered_fields_and_versions(self):
        self.assertEqual(
            facets("Find (1) disk usage. (2) storage limit."),
            ["disk usage.", "storage limit."],
        )
        self.assertEqual(
            facets("When were 1.1 and 1.10 released?"),
            ["release date 1.1", "release date 1.10"],
        )
        gap = "Unrelated paragraph about past versions. " * 23
        text = (
            gap
            + "Version 1.10 release date April 11, 2024. "
            + gap
            + "Version 1.1 release date May 17, 2022. "
            + gap
        )
        with tempfile.TemporaryDirectory() as root:
            rows, _ = choose(
                Path(root),
                [page("https://example.org/release", text)],
                ["When were 1.1 and 1.10 released?"],
                budget=880,
            )
            for x in rows:
                self.assertEqual(x["text"], text[x["lo"] : x["hi"]])
            self.assertIn("May 17", rows[0]["text"])
            self.assertIn("April 11", rows[1]["text"])
