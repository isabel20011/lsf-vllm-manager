import importlib.util
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("controller", Path(__file__).resolve().parents[1] / "manager/reconcile.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

def result(out="", err="", code=0):
    return subprocess.CompletedProcess([], code, out, err)

class Stability(unittest.TestCase):
    def test_missing(self):
        with patch.object(m, "command", side_effect=[result(err="Job <123> is not found", code=1), result(err="No matching job found.", code=1), result("456 RUN\n")]):
            self.assertEqual(m.status("123"), "MISSING")

    def test_transport_failure(self):
        with patch.object(m, "command", return_value=result(err="Connection refused", code=1)):
            with self.assertRaises(RuntimeError):
                m.status("123")

    def test_inventory_contains_job(self):
        with patch.object(m, "command", side_effect=[result(err="Job <123> is not found", code=1), result(err="No matching job found.", code=1), result("123 RUN\n")]):
            with self.assertRaises(RuntimeError):
                m.status("123")

    def test_missing_confirmation_and_disabled_cleanup(self):
        cfg = m.validate([dict(name="test", profile="p", mode="cpu", replicas=1, enabled=False, retry_seconds=30)])
        state = {"test": dict(identity=["cpu","p",None], jobs=["123"], attempts=10, last=0, uncertain=False)}
        with tempfile.TemporaryDirectory() as d, patch.object(m,"scope",return_value=["cluster","user",1000]), patch.object(m,"status",return_value="MISSING"), patch.object(m,"run") as run:
            for _ in range(2):
                m.reconcile(cfg,state,Path(d)/"state.json",Path("wrapper"),True)
                self.assertEqual(state["test"]["jobs"],["123"])
            m.reconcile(cfg,state,Path(d)/"state.json",Path("wrapper"),True)
            self.assertEqual(state["test"]["jobs"],[])
            run.assert_not_called()

    def test_legacy_attempts_not_lifetime_limit(self):
        cfg = m.validate([dict(name="test", profile="p", mode="cpu", replicas=1, enabled=True, retry_seconds=30)])
        state = {"test": dict(identity=["cpu","p",None], jobs=[], attempts=99, last=0, uncertain=False)}
        with tempfile.TemporaryDirectory() as d, patch.object(m,"scope",return_value=["cluster","user",1000]), patch.object(m,"run",return_value="SUBMITTED_JOB_ID=456") as run:
            m.reconcile(cfg,state,Path(d)/"state.json",Path("wrapper"),True)
            run.assert_called_once()
            self.assertEqual(state["test"]["jobs"],["456"])
            self.assertEqual(state["test"]["attempts"],100)

if __name__ == "__main__":
    unittest.main()
