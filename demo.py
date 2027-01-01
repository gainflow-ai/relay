"""One cold, public URL with parallel MCP stdio clients. No LLM."""

import concurrent.futures as cf
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import urlsplit
from swarm import config, scope, stats, public


def demo(url, count, questions):
    if os.environ.get("RELAY_JS") == "1":
        raise ValueError("Unset RELAY_JS for the static demo")
    hosts = [urlsplit(url).hostname]
    url = public(url, hosts)
    if not 1 <= count <= 100 or not questions:
        raise ValueError("1 to 100 clients and questions required")
    t0 = time.monotonic()
    with tempfile.TemporaryDirectory() as b:
        root, _ = scope(b, "demo", hosts)
        c = config(b, "demo", hosts)["mcpServers"]["relay"]
        start = []
        barrier = threading.Barrier(
            count, action=lambda: start.append(time.monotonic()), timeout=40
        )

        def run(i):
            p = subprocess.Popen(
                [c["command"]] + c["args"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                text=True,
                env={
                    k: os.environ[k]
                    for k in ["PATH", "TMPDIR", "LANG"]
                    if k in os.environ
                },
            )

            def call(seq, method, **kwargs):
                req = dict(jsonrpc="2.0", method=method, params=kwargs)
                if seq:
                    req["id"] = seq
                print(json.dumps(req), file=p.stdin, flush=True)
                if seq:
                    data = json.loads(p.stdout.readline())
                    assert data["id"] == seq
                    return data["result"]

            try:
                call(
                    1,
                    "initialize",
                    protocolVersion="2025-06-18",
                    capabilities={},
                    clientInfo={"name": "demo", "version": "1"},
                )
                call(None, "notifications/initialized")
                assert call(2, "tools/list")["tools"][0]["name"] == "read"
                barrier.wait()
                result = call(
                    3,
                    "tools/call",
                    name="read",
                    arguments=dict(url=url, question=questions[i % len(questions)]),
                )
                t1 = time.monotonic()
                assert not result.get("isError"), result
                r = json.loads(result["content"][0]["text"])
                assert r["excerpts"]
                return r["pin"], r["excerpts"], t1
            finally:
                p.stdin.close()
                p.wait(timeout=12)
                p.stdout.close()

        with cf.ThreadPoolExecutor(count) as pool:
            replies = list(pool.map(run, range(count)))
        out = dict(
            url=url,
            clients=len(replies),
            questions=len(set(questions)),
            pins=len(set(a for a, _, _ in replies)),
            distinct_views=len(
                set(json.dumps(rows, sort_keys=True) for _, rows, _ in replies)
            ),
            seconds_with_startup=round(time.monotonic() - t0, 4),
            seconds_after_ready=round(max(t for _, _, t in replies) - start[0], 4),
            events=stats(root),
        )
        assert out["events"]["reader_starts"] == 1 and out["pins"] == 1
        return out


if __name__ == "__main__":
    if len(sys.argv) < 4:
        raise SystemExit("demo.py clients public-url question [more questions]")
    print(json.dumps(demo(sys.argv[2], int(sys.argv[1]), sys.argv[3:]), indent=2))
