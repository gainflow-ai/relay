"""Private in-memory inputs only. No live sites or services required."""

import io
import json
from pathlib import Path
from unittest.mock import patch
import tempfile
import unittest
from base import digest
from focus import clean_query
from passages import choose
from swarm import mcp, scope

GAP = "Unrelated background and introductory prose. " * 24


class FocusTests(unittest.TestCase):
    def select(self, text, q):
        page = dict(text=text, received=1, url="https://example.org/", sha=digest(text))
        with tempfile.TemporaryDirectory() as b:
            rows, _ = choose(Path(b), [page], [q], budget=880)
        for r in rows:
            self.assertEqual(text[r["lo"] : r["hi"]], r["text"])
        self.assertLessEqual(sum(len(x["text"]) for x in rows), 880)
        return " ".join(x["text"] for x in rows)

    def test_quoted_flags(self):
        doc = GAP + "-X Turn tracing on." + GAP + "-x Turn tracing off." + GAP
        q = "What do -X and -x do? Give verbatim quotes."
        self.assertEqual(clean_query(q), "What do -X and -x do?")
        result = self.select(doc, q)
        self.assertIn("-X Turn tracing on.", result)
        self.assertIn("-x Turn tracing off.", result)

    def test_codes(self):
        doc = GAP + " 317 Red " + GAP + " 379 Blue " + GAP + " 1317 Green " + GAP
        text = self.select(doc, "Give status codes 317 and 379. Include exact wording.")
        self.assertIn("317 Red", text)
        self.assertIn("379 Blue", text)
        self.assertNotIn("1317 Green", text)

    def test_locale_dates(self):
        doc = "Last updated 2025-11-17 " + GAP + "Release date 21 Sep 2021 " + GAP
        self.assertIn(
            "21 Sep 2021",
            self.select(doc, "When was the release date? Give a verbatim quote."),
        )

    def test_short_transport(self):
        data = dict(
            url="https://example.org/",
            route="hit",
            pin="f" * 64,
            received=10,
            provider="local",
            excerpts=[
                dict(text="Maximum is 200.", span=[0, 15], columns="Plan | Limit")
            ],
        )
        calls = [dict(id=1, method="tools/list")] + [
            dict(id=i, method="tools/call", params=dict(name="read", arguments=a))
            for i, a in enumerate(
                [{"question": "limit"}, {"url": data["url"], "question": "limit"}], 2
            )
        ]
        with tempfile.TemporaryDirectory() as b, patch(
            "sys.stdin", io.StringIO("\n".join(map(json.dumps, calls)))
        ), patch("sys.stdout", new_callable=io.StringIO) as out, patch(
            "swarm.browse", return_value=data
        ) as reader:
            mcp(*scope(b, "x", ["example.org"]), compact=True)
            a, b, c = [
                json.loads(line)["result"] for line in out.getvalue().splitlines()
            ]
            self.assertEqual(reader.call_count, 1)
            self.assertNotIn("pin", a["tools"][0]["inputSchema"]["properties"])
            self.assertTrue(b["isError"])
            obj = json.loads(c["content"][0]["text"])
            self.assertEqual(obj["url"], data["url"])
            self.assertEqual(obj["pin"], data["pin"])
            self.assertNotIn("received", obj)
            self.assertEqual(
                obj["excerpts"][0], dict(text="Maximum is 200.", columns="Plan | Limit")
            )
