"""Build the bundled local Rust reader using a pinned dependency lockfile."""

import os
import subprocess
from pathlib import Path

root = Path(__file__).resolve().parent / "rust"
env = dict(os.environ, CARGO_TARGET_DIR=str(root / "target"))
subprocess.run(
    ["cargo", "build", "--release", "--locked"], cwd=root, check=True, env=env
)
