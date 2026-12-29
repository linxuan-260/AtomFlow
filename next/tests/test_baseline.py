"""Only this test layer can read the frozen Beta 4 code. Never import its app."""
import json
from pathlib import Path
import runpy
import unittest

ROOT = Path(__file__).resolve().parents[2]
DATA = json.loads(Path(__file__).with_name("fixtures").joinpath("beta4.json").read_text())


class Baseline(unittest.TestCase):
    def test_old_web_plans(self):
        plan = runpy.run_path(str(ROOT / "webui/backend/package_plan.py"))["plan"]
        seen = set()
        for group in DATA["plans"]:
            for name in group["names"]:
                with self.subTest(name=name):
                    self.assertEqual(plan(name), {k: v for k, v in group.items() if k != "names"})
                    seen.add(name)
        self.assertEqual(len(seen), 16)
        for name in DATA["manual"]:
            self.assertIsNone(plan(name))

    def test_distinct_sources_and_identities(self):
        self.assertEqual(DATA["manifest"]["schema"], DATA["run"]["schema"])
        self.assertNotIn("taskUuid", DATA["manifest"])
        self.assertEqual(DATA["run"]["ownerUuid"], DATA["workspace"]["uuid"])
        self.assertEqual(len({t["name"] for t in DATA["legacy"]}), 1)
        self.assertEqual(len({t["dir"] for t in DATA["legacy"]}), 2)
        self.assertTrue(all("taskUuid" not in t for t in DATA["legacy"]))
