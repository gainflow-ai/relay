import tempfile
import time
import unittest
from unittest.mock import patch
from addresses import destination
from base import digest
from swarm import browse, scope, stats

HOST = "reader.example.org"
ORIGIN = "https://" + HOST
GONE = ORIGIN + "/manual/runner-options"
NEW = ORIGIN + "/cli/runner-options"
Q = "Which runner options enable verbose reporting?"


def document(url, status=200, **extra):
    text = "Runner options include verbose reporting with -v." if status == 200 else ""
    return dict(
        url=url,
        status=status,
        text=text,
        received=time.time(),
        sha=digest(text),
        **extra,
    )


class Recovery(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.ctx = scope(d.name, "local", [HOST])

    def test_only_unique_public_document(self):
        for path in [
            "//third.example.org/runner-options",
            "/account/runner-options",
            "/../../runner-options",
            "/admin/runner-options",
            "/go/runner-options?token=a",
            "/%2F/runner-options",
            "/v/2024/runner-options",
            "/buy/runner-options",
            "/manual/runner-options",
            "/cli/unrelated",
        ]:
            self.assertIsNone(
                destination(document(GONE, 404, paths=[path]), GONE, [HOST], Q)
            )
        opts = ["/cli/runner-options", "/other/runner-options"]
        self.assertIsNone(destination(document(GONE, 404, paths=opts), GONE, [HOST], Q))
        self.assertIsNone(
            destination(document(GONE, 403, paths=opts[:1]), GONE, [HOST], Q)
        )

    @patch("swarm.select", side_effect=AssertionError("paid lookup"))
    def test_local_retry_reuse_and_provenance(self, provider):
        for i in [404, 410]:
            bad = GONE + str(i) + "/runner-options"
            missing = document(bad, i, paths=["/cli/runner-options"])
            with patch("swarm.get_doc", side_effect=[missing, document(NEW)]) as fetch:
                first = browse(*self.ctx, Q, url=bad)
                self.assertEqual(first["url"], NEW)
                self.assertEqual(first["requested_url"], bad)
                again = browse(*self.ctx, Q, url=bad)
                self.assertEqual(again["pin"], first["pin"])
                self.assertEqual(fetch.call_count, 2 if i == 404 else 1)
        self.assertFalse(provider.called)
        self.assertGreaterEqual(stats(self.ctx[0])["recovered"], 1)

    @patch("swarm.select", side_effect=AssertionError("paid lookup"))
    def test_one_hop(self, provider):
        with patch(
            "swarm.get_doc",
            side_effect=[
                document(GONE, 404, paths=["/cli/runner-options"]),
                document(NEW, 404, paths=["/more/runner-options"]),
            ],
        ) as fetch:
            self.assertEqual(browse(*self.ctx, Q, url=GONE)["route"], "unreadable")
            self.assertEqual(fetch.call_count, 2)

    def test_only_explicit_www_hosts(self):
        host = "www." + HOST
        dst = "https://" + host + "/docs"
        row = document(GONE, 301, moved=dst)
        self.assertIsNone(destination(row, GONE, [HOST], Q))
        self.assertEqual(destination(row, GONE, [HOST, host], Q), dst)
        for link in [
            dst + "?secret=1",
            "https://other.example.org/docs",
            "https://" + host + "/login",
            dst + "/logout",
        ]:
            self.assertIsNone(
                destination(dict(row, moved=link), GONE, [host, "other.example.org"], Q)
            )

    def test_collection_parent(self):
        for path, target in [
            ("/docs/releases/unknown", "/docs/releases/"),
            ("/plans/pro.html", "/plans/"),
            ("/docs/unknown", None),
            ("/users/../plans/typo", None),
            ("/pricing/", None),
        ]:
            req = ORIGIN + path
            self.assertEqual(
                destination(document(req, 404), req, [HOST], Q),
                ORIGIN + target if target else None,
            )
