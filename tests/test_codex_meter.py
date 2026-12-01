import json, os, subprocess, sys, unittest
os.environ["CODEX_METER_LOCAL_NAME"] = "Windows"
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

class LogFallback(unittest.TestCase):
    def _home(self, tmp, resets_in):
        import time, datetime as dt
        d = Path(tmp) / "sessions" / "2026" / "12" / "01"; d.mkdir(parents=True)
        now = time.time()
        ev = {"timestamp": dt.datetime.fromtimestamp(now - 300, dt.timezone.utc).isoformat().replace("+00:00", "Z"),
              "type": "event_msg", "payload": {"type": "token_count", "info": {}, "rate_limits": {
                  "limit_id": "codex",
                  "primary": {"used_percent": 13, "window_minutes": 300, "resets_at": int(now + resets_in)},
                  "secondary": {"used_percent": 93, "window_minutes": 10080, "resets_at": int(now + 86400)},
                  "plan_type": "team"}}}
        (d / "rollout-2026-12-01T00-00-00-abc.jsonl").write_text(
            json.dumps({"type": "session_meta"}) + "\n" + json.dumps(ev) + "\n" + json.dumps({"type": "other"}) + "\n")

    def test_fallback_reads_log(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            self._home(tmp, 3600)
            got = cm.read_session_log_limits([tmp])
            self.assertIsNotNone(got)
            w = cm.pick_windows(got[0])
            self.assertEqual(w["five"]["usedPercent"], 13); self.assertEqual(w["week"]["usedPercent"], 93)

    def test_reset_passed_shows_zero(self):
        import tempfile, time
        with tempfile.TemporaryDirectory() as tmp:
            self._home(tmp, -60)
            res, as_of = cm.read_session_log_limits([tmp])
            res = cm.apply_log_staleness(res, as_of, time.time())
            self.assertIsNone(cm.pick_windows(res)["five"])  # never a fake 0%

    def test_old_snapshot_is_stale_not_zero(self):
        import tempfile, time
        with tempfile.TemporaryDirectory() as tmp:
            self._home(tmp, 3600)
            res, as_of = cm.read_session_log_limits([tmp])
            res = cm.apply_log_staleness(res, as_of, time.time() + 4 * 3600)
            self.assertIsNone(cm.pick_windows(res)["five"]); self.assertIsNone(cm.pick_windows(res)["week"])

    def test_auth_error_uses_log(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            self._home(tmp, 3600)
            mock = ROOT / "tests" / "_mock_auth2.py"
            mock.write_text(f"import sys; sys.argv=['m','auth']; exec(open(r'{MOCK}').read())")
            try:
                env = dict(os.environ, CODEX_HOME=tmp)
                p = subprocess.run([sys.executable, str(ROOT / "codex_meter.py"), "--once", "--mock", str(mock)],
                                   capture_output=True, text=True, timeout=60, env=env)
            finally:
                mock.unlink()
            v = json.loads(p.stdout)
            self.assertEqual(v["Status"], "LOG"); self.assertEqual(v["FiveUsed"], "13%"); self.assertEqual(v["WeekUsed"], "93%")
            self.assertIn("this laptop only", v["Note"])

class Refresh(unittest.TestCase):
    def test_401_triggers_codex_own_refresh_then_ok(self):
        p = run_once("stale")
        self.assertEqual(p.returncode, 0, p.stderr + p.stdout)
        v = json.loads(p.stdout); self.assertEqual(v["Status"], "OK"); self.assertEqual(v["FiveUsed"], "37%")

    def test_refresh_method_is_allowed_but_nothing_else(self):
        self.assertIn("account/read", cm.ALLOWED_METHODS)
        self.assertNotIn("account/login/start", cm.ALLOWED_METHODS)

class MultiSource(unittest.TestCase):
    def _log(self, home, age_secs, used):
        import time, datetime as dt
        d = Path(home) / "sessions" / "2026" / "12" / "01"; d.mkdir(parents=True, exist_ok=True)
        now = time.time()
        ev = {"timestamp": dt.datetime.fromtimestamp(now - age_secs, dt.timezone.utc).isoformat().replace("+00:00", "Z"),
              "type": "event_msg", "payload": {"type": "token_count", "rate_limits": {"limit_id": "codex",
              "primary": {"used_percent": used, "window_minutes": 300, "resets_at": int(now + 3600)},
              "secondary": {"used_percent": used + 1, "window_minutes": 10080, "resets_at": int(now + 86400)}}}}
        (d / "rollout-t.jsonl").write_text(json.dumps(ev) + "\n")

    def _run(self, mode, win_home, wsl_home):
        mock = ROOT / "tests" / f"_mock_ms_{mode}.py"
        mock.write_text(f"import sys; sys.argv=['m','{mode}']; exec(open(r'{MOCK}').read())")
        try:
            p = subprocess.run([sys.executable, str(ROOT / "codex_meter.py"), "--once", "--mock", str(mock),
                                "--wsl-codex-home", wsl_home], capture_output=True, text=True, timeout=60,
                               env=dict(os.environ, CODEX_HOME=win_home))
        finally:
            mock.unlink()
        return json.loads(p.stdout)

    def test_freshest_log_wins_and_is_labelled(self):
        import tempfile
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            self._log(a, 3600, 10); self._log(b, 120, 40)
            v = self._run("auth", a, b)
            self.assertEqual(v["Status"], "LOG"); self.assertEqual(v["Source"], "WSL log"); self.assertEqual(v["FiveUsed"], "40%")
            self.assertIn("WSL", v["Note"])
            self._log(a, 30, 55)
            v = self._run("auth", a, b)
            self.assertEqual(v["Source"], "Windows log"); self.assertEqual(v["FiveUsed"], "55%")

    def test_live_labelled(self):
        import tempfile
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            v = self._run("ok", a, b)
            self.assertEqual(v["Source"], "Windows (live)"); self.assertEqual(v["Status"], "OK")

    def test_all_logs_old_is_stale(self):
        import tempfile
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            self._log(a, 5 * 3600, 10); self._log(b, 6 * 3600, 20)
            v = self._run("auth", a, b)
            self.assertEqual(v["Status"], "STALE"); self.assertEqual(v["FiveUsed"], "--")

if __name__ == "__main__":
    unittest.main()
