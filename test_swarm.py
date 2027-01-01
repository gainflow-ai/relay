import json
import tempfile
import time
import unittest
from unittest.mock import patch
from base import digest
from evidence import atomic
from swarm import scope, browse, stats


U = "https://docs.example.com/catalog"
D = "example.com"
Q = ["Gold plan: number of incoming events", "Gold plan: included storage per project"]
BODY = "Silver includes 50 shipment events. Gold plan includes 900 incoming events and 10 GB of storage per project. Choose your plan."


class TestSwarm(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ctx = scope(self.tmp.name, "team1", ["docs.example.com"])
        self.d = dict(
            url=U, text=BODY, received=time.time(), sha=digest(BODY), status=200
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_isolation(self):
        with patch("swarm.get_doc", return_value=self.d) as f:
            a = browse(*self.ctx, Q[0], url=U)
            b = browse(*self.ctx, Q[1], url=U)
            self.assertEqual(f.call_count, 1)
            self.assertEqual(a["pin"], b["pin"])
            self.assertEqual((a["route"], b["route"]), ("miss", "hit"))
            self.assertTrue(browse(*self.ctx, Q[1])["excerpts"])
            self.assertTrue(browse(*self.ctx, Q[1], pin=a["pin"])["excerpts"])
            self.assertEqual(f.call_count, 1)
            for ctx in (
                scope(self.tmp.name, "team2", ["docs.example.com"]),
                scope(self.tmp.name, "team1", ["example.com"]),
            ):
                with self.assertRaises(FileNotFoundError):
                    browse(*ctx, Q[1], pin=a["pin"])
                self.assertFalse(browse(*ctx, Q[1])["excerpts"])
            path = self.ctx[0] / "pins" / (a["pin"] + ".json")
            old = json.loads(path.read_text())
            atomic(path, dict(old, text="changed"))
            with self.assertRaises(ValueError):
                browse(*self.ctx, Q[0], pin=a["pin"])
            self.assertEqual(stats(self.ctx[0])["reader_starts"], 1)

    def test_drift(self):
        new = BODY + " Promotion 100 credits."
        with patch(
            "swarm.get_doc",
            side_effect=[
                dict(self.d, received=time.time() - 1900),
                dict(self.d, text=new, sha=digest(new)),
            ],
        ) as f:
            a = browse(*self.ctx, Q[0], url=U)
            b = browse(*self.ctx, Q[1], url=U)
            self.assertNotEqual(a["pin"], b["pin"])
            self.assertEqual(
                browse(*self.ctx, Q[0], pin=a["pin"])["excerpts"], a["excerpts"]
            )
            self.assertEqual(f.call_count, 2)

    def test_block(self):
        with patch(
            "swarm.get_doc", return_value=dict(self.d, status=404, text="")
        ) as f:
            for q in [U + "?q=test", U.replace("docs.", "other.")]:
                with self.assertRaises(ValueError):
                    browse(*self.ctx, Q[0], url=q)
            self.assertEqual(f.call_count, 0)
            self.assertEqual(browse(*self.ctx, Q[0], url=U)["route"], "unreadable")
            with self.assertRaises(ValueError):
                browse(*self.ctx, Q[0], url=U)
            self.assertEqual(f.call_count, 1)
