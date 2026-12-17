import unittest
from manager.litellm_sync import plan

BASE = "http://router:8000/v1"
MAP = {"lsf-test": "qwen"}

class PlanTests(unittest.TestCase):
    def test_new(self):
        rows = plan({"data":[{"id":"qwen"}]}, {"data":[]}, MAP, BASE, "EMPTY")
        self.assertEqual(rows[0]["model_name"], "lsf-test")

    def test_sentinel(self):
        self.assertEqual(plan({"data":[{"id":"__lsf_unavailable__"}]}, {"data":[]}, MAP, BASE, "EMPTY"), [])

    def test_existing(self):
        existing = {"data":[{"model_name":"lsf-test","litellm_params":{"model":"openai/qwen","api_base":BASE}}]}
        self.assertEqual(plan({"data":[{"id":"qwen"}]}, existing, MAP, BASE, "EMPTY"), [])

    def test_conflict(self):
        existing = {"data":[{"model_name":"lsf-test","litellm_params":{"model":"openai/other","api_base":BASE}}]}
        self.assertEqual(plan({"data":[{"id":"qwen"}]}, existing, MAP, BASE, "EMPTY"), [])

    def test_unapproved(self):
        self.assertEqual(plan({"data":[{"id":"other"}]}, {"data":[]}, MAP, BASE, "EMPTY"), [])

if __name__ == "__main__":
    unittest.main()
