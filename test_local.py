import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from relay import start, storage


class LocalSession(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.base = Path(td.name) / 'space and "quote"'
        self.hosts = ["manual.example.org", "docs.example.org"]

    @patch.dict("os.environ", {"GAINFLOW_API_KEY": "must-not-appear"})
    def test_equivalent_tools(self):
        first = start("claude", self.base, "reader", self.hosts)
        alt = start("codex", self.base, "reader", self.hosts[::-1])
        cfg = json.loads(first[2])["mcpServers"]["relay"]
        self.assertIn(json.dumps(cfg["args"], ensure_ascii=False), alt[2])
        self.assertEqual(cfg["args"][2], "serve")
        self.assertEqual(cfg["env"], {"RELAY_COMPACT": "1"})
        self.assertNotIn("must-not-appear", str(first + alt))
        self.assertNotIn("market-serve", str(first + alt))

    def test_validation(self):
        for bad in [
            "",
            "*.example.org",
            "https://example.org",
            "/tmp/local",
            "localhost",
        ]:
            with self.assertRaises(ValueError):
                start("codex", self.base, "reader", [bad])
        with self.assertRaises(ValueError):
            start("claude", self.base, "../other", self.hosts)
        with self.assertRaises(ValueError):
            start("sh", self.base, "research", self.hosts)

    def test_custom_path(self):
        self.base.symlink_to(self.base.parent)
        with patch.dict("os.environ", {"RELAY_STORE": str(self.base)}):
            with self.assertRaises(ValueError):
                storage()
