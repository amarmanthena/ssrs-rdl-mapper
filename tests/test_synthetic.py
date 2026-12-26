import json, sys, tempfile, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills/ssrs-synthetic-estate/scripts"))
import generate_estate

class SyntheticTests(unittest.TestCase):
    def test_deterministic_and_complete(self):
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            s1 = generate_estate.generate(a, count=40, seed=7)
            s2 = generate_estate.generate(b, count=40, seed=7)
            self.assertEqual(s1, s2)
            self.assertEqual(s1["reports"], 40)
            self.assertEqual(len(list(Path(a).rglob("*.rdl"))), 40)
            self.assertTrue(Path(a, "execution-log.csv").exists())
            self.assertTrue(Path(a, "catalog.csv").exists())
            first = sorted(Path(a).rglob("*.rdl"))[0]
            twin = Path(b, first.relative_to(a))
            self.assertEqual(first.read_text(), twin.read_text())

    def test_profiles_present(self):
        with tempfile.TemporaryDirectory() as td:
            s = generate_estate.generate(td, count=100, seed=42)
            self.assertGreater(s["profiles"]["dead"], 0)
            self.assertGreater(s["profiles"]["subscription"], 0)
            self.assertGreater(s["executions"], 500)

if __name__ == "__main__":
    unittest.main()
