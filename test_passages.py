"""Small synthetic documents exercise the citation budget without any network."""

import tempfile
import unittest
from pathlib import Path
from base import digest
from passages import choose, facets

GAP = "Other unrelated content and navigational text. " * 18


class Passages(unittest.TestCase):
    def read(self, text, question, budget=880):
        page = dict(text=text, url="https://example.org/", sha=digest(text), received=1)
        with tempfile.TemporaryDirectory() as root:
            rows, _ = choose(Path(root), [page], [question], budget=budget)
        for row in rows:
            self.assertEqual(row["text"], text[row["lo"] : row["hi"]])
        self.assertLessEqual(sum(len(x["text"]) for x in rows), budget)
        return rows

    def test_two_fields_and_table_context(self):
        text = (
            "## Sizes | Resource | Maximum | | --- | --- | | Packages | 37 files | | Projects | 4 projects | "
            + GAP
            + "## Transfer | Item | Rate | | --- | --- | | Upload | 23 MB per second | | Download | 81 MB per second | "
        )
        rows = self.read(text, "Maximum packages and upload rate?")
        self.assertTrue(
            any("37 files" in x["text"] and "Maximum" in x["heading"] for x in rows)
        )
        self.assertTrue(
            any("23 MB" in x["text"] and "Rate" in x["heading"] for x in rows)
        )

    def test_release_and_status(self):
        body = (
            "Aurora release date. Privacy Policy Site Map Last Updated Jan 1, 2024. "
            + GAP
            + "Aurora release date: June 12, 2020. "
            + GAP
            + "The loader status is experimental for this edition. "
            + GAP
        )
        rows = self.read(body, "When did Aurora ship and what was the loader status?")
        self.assertTrue(any("June 12, 2020" in x["text"] for x in rows))
        self.assertTrue(any("experimental" in x["text"] for x in rows))

    def test_cause_before_repeated_navigation(self):
        body = (
            "Inspector retirement. Site Map. All rights reserved. " * 9
            + GAP
            + "The Inspector retired because the batteries expired. "
            + GAP
        )
        rows = self.read(body, "What was the reason for Inspector retirement?")
        self.assertIn("batteries expired", rows[0]["text"])

    def test_short_questions_and_small_budget(self):
        self.assertEqual(facets("R&D"), ["R&D"])
        self.assertEqual(
            facets("Find both facts. Give release date and build status."),
            ["Give release date", "build status."],
        )
        self.assertEqual(self.read("☀ The rating is 53 out of 70.", "rating", 2), [])
