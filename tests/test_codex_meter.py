import json, os, subprocess, sys, unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import codex_meter as cm

MOCK = str(ROOT / "tests" / "mock_app_server.py")

def run_once(mode):
    mock = ROOT / "tests" / f"_mock_{mode}.py"
    mock.write_text(f"import sys; sys.argv=['m','{mode}']; exec(open(r'{MOCK}').read())")
    try:
        p = subprocess.run([sys.executable, str(ROOT / "codex_meter.py"), "--once", "--mock", str(mock)],
                           capture_output=True, text=True, timeout=60)
    finally:
        mock.unlink()
    return p

class T(unittest.TestCase):
    def test_ok(self):
        p = run_once("ok"); self.assertEqual(p.returncode, 0, p.stderr)
        v = json.loads(p.stdout)
        self.assertEqual(v["Status"], "OK"); self.assertEqual(v["FiveUsed"], "37%"); self.assertEqual(v["FiveLeft"], "63%")
        self.assertEqual(v["WeekUsed"], "62%"); self.assertTrue(v["FiveResetIn"].startswith("2h")); self.assertTrue(v["WeekResetIn"].startswith("3d"))
        raw = (ROOT / "variables.inc").read_bytes()
        self.assertTrue(raw.startswith(b"\xff\xfe")); self.assertIn("FiveUsed=37%", raw[2:].decode("utf-16-le"))
    def test_swapped_windows_identified_by_duration(self):
        v = json.loads(run_once("swapped").stdout)
        self.assertEqual(v["FiveUsed"], "37%"); self.assertEqual(v["WeekUsed"], "62%")
    def test_auth_error(self):
        p = run_once("auth"); self.assertEqual(p.returncode, 1)
        self.assertEqual(json.loads(p.stdout)["Status"], "SIGN_IN")
    def test_only_read_method_allowed(self):
        c = cm.AppServerClient([sys.executable, MOCK])
        c.proc = type("P", (), {"stdin": None})()
        with self.assertRaises(RuntimeError): c._send({"id": 9, "method": "account/rateLimitResetCredits/redeem"})
    def test_ms_epoch(self):
        self.assertEqual(cm.reset_epoch({"resetsAt": 1_800_000_000_000}), 1_800_000_000.0)
    def test_fmt(self):
        self.assertEqual(cm.fmt_in(2*3600+14*60), "2h 14m"); self.assertEqual(cm.fmt_in(3*86400+5*3600), "3d 5h")

if __name__ == "__main__":
    unittest.main()
