"""Simulated CLI traces exercise the complete evaluation without Claude or network."""

import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from subprocess import CompletedProcess
from bench import run
from bench.probe import probe
from base import digest
import time
from bench.score import score, load, citation_shape
from evidence import atomic


def fake(args, **kw):
    assert not any("API_KEY" in k for k in kw["env"])
    assert "://" not in args[-1]
    assert "WebSearch" not in args
    servers = json.loads(args[args.index("--mcp-config") + 1])["mcpServers"]
    tools = ["WebFetch"]
    if servers:
        assert "serve" in servers["relay"]["args"]
        tools.append("mcp__relay__read")
    host = next(t["hosts"][0] for t in run.catalog() if t["question"] in args[-1])
    rows = [
        dict(type="system", subtype="init", tools=tools, model="example"),
        dict(
            type="assistant",
            message={"content": [dict(type="tool_use", id="read", name=tools[-1])]},
        ),
        dict(
            type="result",
            is_error=False,
            result=json.dumps(
                [
                    dict(value=i, quote=f"test {i}", url=f"https://{host}/docs/{i}")
                    for i in [1, 2]
                ]
            ),
            total_cost_usd=0.01,
            modelUsage={
                "example": dict(
                    inputTokens=3,
                    outputTokens=5,
                    cacheCreationInputTokens=1,
                    cacheReadInputTokens=1,
                )
            },
        ),
    ]
    return CompletedProcess(args, 0, stdout="\n".join(map(json.dumps, rows)))


class Bench(unittest.TestCase):
    @patch("market.request_page", side_effect=AssertionError("unexpected provider"))
    @patch("swarm.get_doc")
    def test_known_pages(self, reader, provider):
        def sample(root, engine, url):
            text = "A public document about pricing and service limits."
            return dict(
                text=text, url=url, status=200, sha=digest(text), received=time.time()
            )

        reader.side_effect = sample
        with tempfile.TemporaryDirectory() as b, contextlib.redirect_stdout(
            io.StringIO()
        ):
            target = Path(b) / "results"
            probe(run.catalog(), target)
            data = [load(p) for p in target.glob("*.json")]
            self.assertEqual(len({d["task"]["category"] for d in data}), 6)
            self.assertEqual(sum(d["counts"]["pinned"] for d in data), 12)
            self.assertEqual(reader.call_count, 7)
            provider.assert_not_called()
            for page in [p for d in data for p in d["pages"]]:
                for f in page["followups"]:
                    self.assertEqual(page["initial"]["pin"], f["result"]["pin"])
                    self.assertEqual(f["result"]["route"], "pinned")

    def test_schedule(self):
        tasks = run.catalog()
        self.assertEqual(len(tasks), 24)
        self.assertEqual(
            set(run.collections.Counter(t["category"] for t in tasks).values()), {4}
        )
        for mode, size in [("parallel", 6), ("sequential", 3)]:
            waves = list(run.schedule(tasks, 42, mode))
            self.assertEqual(waves, list(run.schedule(tasks, 42, mode)))
            self.assertEqual(set(map(len, waves)), {size})
            self.assertEqual(len({p for w in waves for p in w}), 72)
            self.assertEqual(sum(map(len, waves)), 72)
        for t in tasks:
            for a in run.ARMS:
                text = run.prompt(t, a)
                self.assertNotIn("://", text)
                self.assertFalse(any(h in text for h in t["hosts"]))

    def test_sources(self):
        task = dict(category="research", hosts=["example.org"])
        a = dict(value=1, quote="one", url="https://example.org/a")
        self.assertFalse(citation_shape(json.dumps([a, a]), task))
        self.assertFalse(
            citation_shape(json.dumps([a, dict(a, url=a["url"] + "#b")]), task)
        )
        self.assertFalse(
            citation_shape(json.dumps([a, dict(a, url="https://example.com/b")]), task)
        )
        self.assertFalse(
            citation_shape(
                json.dumps([a, dict(a, url="https://example.org/b", quote="x " * 17)]),
                task,
            )
        )
        self.assertTrue(
            citation_shape(json.dumps([a, dict(a, url="https://example.org/b")]), task)
        )

    def test_disallow_search(self):
        with self.assertRaises(ValueError):
            run.summarize(
                [
                    dict(type="system", subtype="init", tools=["WebSearch"]),
                    dict(type="result", modelUsage={}),
                ]
            )

    @patch.dict("os.environ", {"RELAY_JS": "0", "GAINFLOW_API_KEY": "fake"})
    def test_full_simulation(self):
        def mask_ok(data):
            return set(data) == {"id", "answer", "question"}

        real = run.run_one
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp) / "simulation"

            def local(*args):
                return real(*args, run=fake)

            with patch.object(run, "run_one", local), patch.object(
                run, "ENGINE", Path(__file__)
            ), patch.object(
                run.subprocess, "check_output", return_value="cli"
            ), contextlib.redirect_stdout(io.StringIO()):
                run.main(["live", str(base), "example", "42", "parallel"])
            self.assertRaises(ValueError, score, base)
            grades = load(base / "grades.json")
            for k in grades:
                self.assertTrue(mask_ok(load(base / "responses" / (k + ".json"))))
                grades[k] = dict(values=True, evidence=True)
            atomic(base / "grades.json", grades)
            r = score(base)["groups"]
            self.assertEqual(r["all"]["shared"]["grounded"], 24)
            self.assertEqual(r["docs"]["shared"]["relay_calls"], 4)
            self.assertEqual(r["research"]["webfetch"]["tokens"], 40)
            self.assertEqual(r["all"]["isolated"]["estimated_usd_per_grounded"], 0.01)
            first = next(
                p
                for p in (base / "accounting").glob("*.json")
                if load(p)["arm"] == "shared"
            )
            original = load(first)
            atomic(first, dict(original, error=True))
            result = score(base)["groups"]["all"]["shared"]
            self.assertEqual(
                (result["losses_vs_webfetch"], result["grounded"]), (1, 23)
            )
            self.assertEqual(result["estimated_usd"], 0.24)
            atomic(first, dict(original, main_model="other"))
            self.assertRaises(ValueError, score, base)
            atomic(first, dict(original, missing_usage=True))
            self.assertRaises(ValueError, score, base)
            first.unlink()
            self.assertRaises(ValueError, score, base)
