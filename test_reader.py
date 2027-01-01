"""Isolated POSIX tests. Does not use any network or model."""

from pathlib import Path
import tempfile
import unittest
import time
import multiprocessing as mp
from base import validate, cached, digest

URL = "https://example.com/a"


def produce(folder, url=URL, status=200, delay=0):
    t = time.time()
    with (folder / "reads").open("a") as f:
        f.write("read\n")
    time.sleep(delay)
    body = "public example page"
    return dict(
        url=url,
        text=body,
        sha=digest(body),
        status=status,
        received=time.time(),
        started=t,
    )


def worker(folder, key, output):
    rec, route, _ = cached(folder, URL, key, lambda: produce(folder, delay=0.16))
    output.put((route, rec["actor"]))


class Check(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.pool = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_identity(self):
        def clean(u):
            return validate(u, ["example.com"])

        self.assertEqual(clean("https://EXAMPLE.COM:443/a#x"), URL)
        self.assertNotEqual(clean(URL + "?region=pl"), clean(URL + "?region=us"))
        self.assertNotEqual(clean(URL + "/"), clean(URL))
        for value in [
            "https://evil-example.com",
            "https://example.com.user.net",
            "http://example.com/",
            "https://a@example.com",
            "https://api.example.com/data",
            "https://example.com/?token=abc",
            "https://127.0.0.1",
        ]:
            self.assertRaises(ValueError, clean, value)

    def test_overlap(self):
        cx = mp.get_context("fork")
        output = cx.Queue()
        ps = [
            cx.Process(target=worker, args=(self.pool, str(i), output))
            for i in range(16)
        ]
        for p in ps:
            p.start()
        for p in ps:
            p.join(5)
            self.assertEqual(p.exitcode, 0)
        got = [output.get(timeout=1) for p in ps]
        self.assertEqual(len(set(x[1] for x in got)), 1)
        self.assertEqual(sum(r == "miss" for r, k in got), 1)
        self.assertTrue(any(r == "join" for r, k in got))
        self.assertEqual((self.pool / "reads").read_text().splitlines(), ["read"])

    def test_no_negative_cache(self):
        for status in (500, 403, 429, 200):
            self.assertEqual(
                cached(self.pool, URL, "a", lambda: produce(self.pool, status=status))[
                    1
                ],
                "miss",
            )
        self.assertEqual(cached(self.pool, URL, "b", lambda: self.fail())[1], "hit")

    def test_ttl_and_damaged_entry(self):
        for ttl in (30, 0):
            self.assertEqual(
                cached(self.pool, URL, "test", lambda: produce(self.pool), ttl)[1],
                "miss",
            )
        next(self.pool.glob("*.json")).write_text("{")
        self.assertEqual(
            cached(self.pool, URL, "test", lambda: produce(self.pool))[1], "miss"
        )

    def test_tenant(self):
        with tempfile.TemporaryDirectory() as d:
            for folder in (self.pool, Path(d)):
                self.assertEqual(
                    cached(folder, URL, "test", lambda: produce(folder))[1], "miss"
                )
