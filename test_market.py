"""Public contract and budget tests with a synthetic provider. Never call a live API."""

import concurrent.futures as cf
import json
import tempfile
import unittest
from unittest.mock import patch
from base import digest
from market import Market, currency_seen, request_page
from swarm import scope, browse, stats, config

HOST = "prices.example.org"
URL = "https://" + HOST + "/pricing"
LOCAL = "The regional plan costs 250 PLN per month."
US = "Domestic monthly price in USD is $40 for an individual subscription."
M = Market("US", "USD", 1)
REMOTE = {
    "data": {"markdown": US, "final_url": URL},
    "meta": {"status_code": 200, "country": "US"},
}


def report(text):
    import time

    return dict(text=text, sha=digest(text), url=URL, status=200, received=time.time())


@patch.dict("os.environ", {"GAINFLOW_API_KEY": "test-only-never-sent"})
class OptIn(unittest.TestCase):
    def setUp(self):
        base = tempfile.TemporaryDirectory()
        self.addCleanup(base.cleanup)
        self.folder = base.name
        self.pub = scope(base.name, "example", [HOST])
        self.reg = scope(base.name, "example", [HOST], M)
        mock = patch("swarm.get_doc", return_value=report(LOCAL))
        self.doc = mock.start()
        self.addCleanup(mock.stop)
        mock = patch("market.request_page", return_value=REMOTE)
        self.api = mock.start()
        self.addCleanup(mock.stop)

    def test_default_no_spend(self):
        browse(*self.pub, "month", url=URL)
        self.api.assert_not_called()
        self.assertNotEqual(self.pub[0], self.reg[0])
        self.assertNotIn(
            "test-only-never-sent",
            json.dumps(config(self.folder, "example", [HOST], M)),
        )
        self.doc.return_value = report(US)
        browse(*self.reg, "monthly price", url=URL, market=M)
        self.api.assert_not_called()

    def test_coalesce(self):
        with cf.ThreadPoolExecutor(12) as pool:
            out = list(
                pool.map(
                    lambda i: browse(
                        *self.reg, "question " + str(i), url=URL, market=M
                    ),
                    range(12),
                )
            )
        self.api.assert_called_once_with(URL, "US", "test-only-never-sent")
        self.assertEqual(len(set(r["pin"] for r in out)), 1)
        self.assertEqual(out[0]["provider"], "gainflow")
        self.assertEqual(stats(self.reg[0])["gainflow_attempts"], 1)
        self.assertFalse(
            any(
                "test-only-never-sent" in p.read_text() or "question 0" in p.read_text()
                for p in self.reg[0].rglob("*")
                if p.is_file()
            )
        )
        with self.assertRaises(ValueError):
            browse(*self.reg, "month", url=URL + "/two", market=M)

    def test_reject_wrong_market(self):
        self.api.return_value = dict(REMOTE, meta={"country": "GB", "status_code": 200})
        with self.assertRaises(ValueError):
            browse(*self.reg, "monthly price", url=URL, market=M)
        self.assertFalse(browse(*self.reg, "price", market=M)["excerpts"])
        self.assertFalse(currency_seen("CAD $49", "USD"))

    def test_no_follow_and_payload(self):
        with patch("market.http.client.HTTPSConnection") as client:
            conn = client.return_value
            conn.getresponse.return_value.status = 302
            with self.assertRaises(ValueError):
                request_page(URL, "US", "test-only")
            self.assertEqual(conn.request.call_count, 1)
            method, path, body, headers = conn.request.call_args.args
            self.assertEqual((method, path), ("POST", "/v1/scrape"))
            self.assertEqual(
                json.loads(body),
                {
                    "country": "US",
                    "formats": ["markdown"],
                    "url": URL,
                    "max_age_sec": 0,
                },
            )
            conn.close.assert_called_once()
