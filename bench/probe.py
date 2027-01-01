"""Known-source diagnostics. Separate from the URL-free Claude Code study."""

import os
import sys
import subprocess
import tempfile
from pathlib import Path
from bench.run import catalog
from evidence import ENGINE, atomic
from swarm import browse, scope, stats

# Short follow-ups are hand-written diagnostics, not hidden evaluation inputs.
CASES = {
    "docs-1a": [
        (
            "https://docs.python.org/3.13/library/itertools.html",
            ["batched default last batch", "batched strict incomplete batch"],
        )
    ],
    "research-1a": [
        (
            "https://www.nasa.gov/news-release/nasa-retires-kepler-space-telescope-passes-planet-hunting-torch/",
            ["Kepler retirement reason"],
        ),
        ("https://science.nasa.gov/mission/tess/", ["TESS launch date"]),
    ],
    "pricing-1b": [
        (
            "https://developers.cloudflare.com/r2/pricing/",
            [
                "Infrequent Access minimum storage duration",
                "Infrequent Access data retrieval per GB",
            ],
        )
    ],
    "tables-1b": [
        (
            "https://docs.aws.amazon.com/lambda/latest/dg/gettingstarted-limits.html",
            [
                "Maximum Lambda layers per function",
                "Unzipped deployment package size including layers",
            ],
        )
    ],
    "releases-1b": [
        (
            "https://www.python.org/downloads/release/python-3130/",
            ["Python 3.13.0 release date", "free-threaded build status"],
        )
    ],
    "regional-1a": [
        (
            "https://stripe.com/pricing",
            [
                "US standard domestic cards percentage online payments",
                "US domestic cards fixed fee USD",
            ],
        )
    ],
}


def probe(tasks, output):
    output.mkdir(mode=0o700, parents=True, exist_ok=False)
    for t in tasks:
        if t["id"] not in CASES:
            continue
        pages = []
        with tempfile.TemporaryDirectory() as b:
            root, hosts = scope(b, "probe", t["hosts"])
            for url, questions in CASES[t["id"]]:
                entry = {"url": url, "followups": []}
                pages.append(entry)
                try:
                    first = browse(root, hosts, t["question"], url=url)
                    entry["initial"] = first
                    if "pin" in first:
                        for question in questions:
                            result = browse(root, hosts, question, pin=first["pin"])
                            entry["followups"].append(
                                dict(question=question, result=result)
                            )
                except (
                    OSError,
                    ValueError,
                    RuntimeError,
                    subprocess.SubprocessError,
                ) as exc:
                    entry["error"] = type(exc).__name__
            counters = stats(root)
        atomic(output / (t["id"] + ".json"), dict(task=t, pages=pages, counts=counters))
        print(t["id"], counters, flush=True)
    print(
        "Inspect both facts and the surrounding context manually. Counts measure work only."
    )


if __name__ == "__main__":
    os.umask(0o077)
    if len(sys.argv) != 3 or sys.argv[1] != "public":
        raise SystemExit(
            "Use python3 -m bench.probe public runs/probe to read seven public URLs"
        )
    if os.environ.get("RELAY_JS") == "1" or not ENGINE.is_file():
        raise SystemExit("Build the reader first and unset RELAY_JS")
    probe(catalog(), Path(sys.argv[2]))
