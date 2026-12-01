#!/usr/bin/env python3
"""Codex usage meter daemon.

Reads the 5-hour and weekly Codex allowance through the Codex app-server
(`account/rateLimits/read`) and writes variables.inc for the Rainmeter skin.

Security model:
  * Python standard library only.
  * Never reads auth.json, cookies, API keys or browser data. The Codex
    binary handles its own sign-in; we only send JSON-RPC over its stdin.
  * Only one RPC method is ever sent: account/rateLimits/read (read-only).
  * No network access of its own.
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

APP_VERSION = "1.2.0"
HERE = Path(__file__).resolve().parent
OUT_INC = HERE / "variables.inc"
OUT_JSON = HERE / "data.json"
LOG_FILE = HERE / "daemon.log"
FIVE_HOUR_MINS = 300
WEEK_MINS = 10080
REQUEST_TIMEOUT = 25.0
ALLOWED_METHODS = {"initialize", "account/rateLimits/read"}


_REDACT = re.compile(r"(eyJ[\w-]{10,}|[A-Za-z0-9_\-]{32,}|[\w.+-]+@[\w-]+\.[\w.]+)")


def safe_text(v, limit: int = 160) -> str:
    """Short, single-line, token-looking strings and emails removed."""
    return _REDACT.sub("<redacted>", " ".join(str(v).split()))[:limit]


def log(msg: str) -> None:
    try:
        if LOG_FILE.exists() and LOG_FILE.stat().st_size > 1_000_000:
            LOG_FILE.write_text("", encoding="utf-8")
        with LOG_FILE.open("a", encoding="utf-8") as fh:
            fh.write(f"{datetime.now().isoformat(timespec='seconds')} {msg}\n")
    except OSError:
        pass


# ----------------------------------------------------------------- locating codex
def candidate_codex_paths() -> list[list[str]]:
    """Return command prefixes (without 'app-server') to try, best first."""
    out: list[list[str]] = []
    env_path = os.environ.get("CODEX_CLI_PATH")
    if env_path and Path(env_path).is_file():
        out.append([env_path])
    for name in ("codex", "codex.exe", "codex.cmd"):
        found = shutil.which(name)
        if found:
            out.append([found])
    if os.name == "nt":
        local = os.environ.get("LOCALAPPDATA", "")
        pf = os.environ.get("ProgramFiles", r"C:\Program Files")
        patterns = [
            os.path.join(pf, "WindowsApps", "OpenAI.Codex*", "app", "resources", "codex.exe"),
            os.path.join(pf, "WindowsApps", "OpenAI.ChatGPT*", "app", "resources", "codex.exe"),
            os.path.join(local, "OpenAI", "**", "codex.exe"),
            os.path.join(local, "Programs", "**", "resources", "codex.exe"),
            os.path.join(local, "Packages", "OpenAI.*", "**", "codex.exe"),
        ]
        for pat in patterns:
            for hit in sorted(glob.glob(pat, recursive=True), reverse=True):
                if [hit] not in out:
                    out.append([hit])
    return out


def candidate_homes() -> list[str | None]:
    """CODEX_HOME values to try. None = let Codex pick its default."""
    homes: list[str | None] = [None]
    env_home = os.environ.get("CODEX_HOME")
    user = Path.home()
    local = os.environ.get("LOCALAPPDATA")
    roam = os.environ.get("APPDATA")
    paths = [env_home, user / ".codex", user / ".codex-chatgpt"]
    if local:
        paths += [Path(local) / "OpenAI" / "Codex" / "home", Path(local) / "OpenAI" / "Codex" / "codex-home",
                  Path(local) / "OpenAI" / "Codex"]
    if roam:
        paths += [Path(roam) / "OpenAI" / "Codex", Path(roam) / "Codex"]
    for p in paths:
        if p and Path(p).is_dir() and str(p) not in homes:
            homes.append(str(p))
    return homes


STATE_FILE = HERE / "state.json"


def load_state() -> dict:
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_state(d: dict) -> None:
    try:
        STATE_FILE.write_text(json.dumps(d), encoding="utf-8")
    except OSError:
        pass


def build_command(args: argparse.Namespace) -> list[str]:
    if args.mock:
        return [sys.executable, args.mock]
    if args.wsl:
        return ["wsl.exe", "codex", "app-server"]
    if args.codex:
        return [args.codex, "app-server"]
    cands = candidate_codex_paths()
    if not cands:
        raise RuntimeError(
            "Codex binary not found. Run `python codex_meter.py --find` or pass --codex PATH (or --wsl)."
        )
    return cands[0] + ["app-server"]


# ------------------------------------------------------------------ app-server client
class AppServerClient:
    def __init__(self, command: list[str], codex_home: str | None = None):
        self.command = command
        self.codex_home = codex_home
        self.proc: subprocess.Popen | None = None
        self.q: queue.Queue = queue.Queue(maxsize=256)
        self.next_id = 1

    def start(self) -> None:
        env = os.environ.copy()
        env.pop("OPENAI_API_KEY", None)  # force the ChatGPT sign-in, like the desktop app
        if self.codex_home:
            env["CODEX_HOME"] = self.codex_home
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self.proc = subprocess.Popen(
            self.command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, text=True, encoding="utf-8",
            errors="replace", env=env, creationflags=flags, bufsize=1,
        )
        threading.Thread(target=self._reader, args=(self.proc,), daemon=True).start()
        self.request("initialize", {"clientInfo": {
            "name": "codex_usage_meter", "title": "Codex Usage Meter", "version": APP_VERSION}})
        self._send({"method": "initialized", "params": {}})

    def _reader(self, proc: subprocess.Popen) -> None:
        try:
            for line in proc.stdout:  # type: ignore[union-attr]
                line = line.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                if isinstance(msg, dict) and "id" in msg:
                    try:
                        self.q.put_nowait(msg)
                    except queue.Full:
                        pass
        except (OSError, ValueError):
            pass

    def _send(self, msg: dict) -> None:
        method = msg.get("method")
        if method not in ALLOWED_METHODS and method != "initialized":
            raise RuntimeError("blocked method")
        assert self.proc and self.proc.stdin
        self.proc.stdin.write(json.dumps(msg) + "\n")
        self.proc.stdin.flush()

    def request(self, method: str, params: dict | None = None) -> dict:
        rid = self.next_id
        self.next_id += 1
        msg: dict = {"id": rid, "method": method}
        if params is not None:
            msg["params"] = params
        self._send(msg)
        deadline = time.monotonic() + REQUEST_TIMEOUT
        while time.monotonic() < deadline:
            if self.proc is None or self.proc.poll() is not None:
                raise OSError("codex app-server exited")
            try:
                resp = self.q.get(timeout=0.25)
            except queue.Empty:
                continue
            if resp.get("id") != rid:
                continue
            if "error" in resp:
                err = resp["error"] if isinstance(resp["error"], dict) else {}
                text = safe_text(err.get("message", resp["error"]))
                low = text.lower()
                if "401" in low or "authentication required" in low or "not logged in" in low or "sign in" in low or "log in" in low:
                    raise PermissionError("Sign in to Codex first: " + text)
                raise RuntimeError("Codex usage unavailable: " + text)
            result = resp.get("result")
            if not isinstance(result, dict):
                raise RuntimeError("Bad response")
            return result
        raise TimeoutError("Codex did not answer in time")

    def read_limits(self) -> dict:
        return self.request("account/rateLimits/read")

    def stop(self) -> None:
        p, self.proc = self.proc, None
        if not p:
            return
        try:
            p.stdin.close()  # type: ignore[union-attr]
        except OSError:
            pass
        try:
            p.wait(timeout=3)
        except subprocess.TimeoutExpired:
            p.kill()


# ------------------------------------------------------------------ parsing
def _num(v):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def pick_windows(result: dict) -> dict:
    """Return {'five': window|None, 'week': window|None} identified by duration."""
    snaps = []
    by_id = result.get("rateLimitsByLimitId")
    if isinstance(by_id, dict):
        if isinstance(by_id.get("codex"), dict):
            snaps.append(by_id["codex"])
        snaps.extend(s for k, s in by_id.items() if k != "codex" and isinstance(s, dict))
    if isinstance(result.get("rateLimits"), dict):
        snaps.insert(1 if snaps else 0, result["rateLimits"])
    found: dict = {"five": None, "week": None}
    for snap in snaps:
        for key in ("primary", "secondary"):
            w = snap.get(key)
            if not isinstance(w, dict) or _num(w.get("usedPercent")) is None:
                continue
            mins = _num(w.get("windowDurationMins"))
            slot = None
            if mins is not None and abs(mins - FIVE_HOUR_MINS) < 1:
                slot = "five"
            elif mins is not None and abs(mins - WEEK_MINS) < 1:
                slot = "week"
            if slot and found[slot] is None:
                found[slot] = w
    return found


def reset_epoch(w: dict | None):
    if not w:
        return None
    r = _num(w.get("resetsAt"))
    if r is None:
        return None
    return r / 1000.0 if r > 1e12 else r


def fmt_in(secs: float) -> str:
    secs = max(0, int(secs))
    d, rem = divmod(secs, 86400)
    h, rem = divmod(rem, 3600)
    m = rem // 60
    if d:
        return f"{d}d {h}h"
    if h:
        return f"{h}h {m:02d}m"
    return f"{m}m"


def fmt_when(epoch: float, now: float) -> str:
    dt = datetime.fromtimestamp(epoch)
    today = datetime.fromtimestamp(now).date()
    clock = dt.strftime("%I:%M %p").lstrip("0")
    if dt.date() == today:
        return f"today {clock}"
    delta = (dt.date() - today).days
    if delta == 1:
        return f"tomorrow {clock}"
    return f"{dt.strftime('%a %d %b')} {clock}"


def window_vars(prefix: str, w: dict | None, now: float) -> dict:
    if not w:
        return {f"{prefix}Used": "--", f"{prefix}Left": "--", f"{prefix}Pct": "0",
                f"{prefix}ResetIn": "n/a", f"{prefix}ResetAt": "n/a"}
    used = min(100.0, max(0.0, float(w["usedPercent"])))
    ep = reset_epoch(w)
    return {
        f"{prefix}Used": f"{used:.0f}%",
        f"{prefix}Left": f"{100 - used:.0f}%",
        f"{prefix}Pct": f"{used:.0f}",
        f"{prefix}ResetIn": fmt_in(ep - now) if ep else "n/a",
        f"{prefix}ResetAt": fmt_when(ep, now) if ep else "n/a",
    }


def build_vars(result: dict | None, status: str, now: float, last_ok: float | None, note: str = "") -> dict:
    wins = pick_windows(result) if result else {"five": None, "week": None}
    v = {"Status": status, "Note": note}
    v.update(window_vars("Five", wins["five"], now))
    v.update(window_vars("Week", wins["week"], now))
    v["UpdatedAt"] = datetime.fromtimestamp(now).strftime("%I:%M:%S %p").lstrip("0")
    v["LastGood"] = datetime.fromtimestamp(last_ok).strftime("%I:%M %p").lstrip("0") if last_ok else "never"
    return v


def write_outputs(v: dict) -> None:
    body = "[Variables]\r\n" + "".join(f"{k}={val}\r\n" for k, val in v.items())
    tmp = OUT_INC.with_suffix(".tmp")
    tmp.write_bytes(b"\xff\xfe" + body.encode("utf-16-le"))  # UTF-16 LE with BOM, like the SLT skin
    os.replace(tmp, OUT_INC)
    tmpj = OUT_JSON.with_suffix(".jtmp")
    tmpj.write_text(json.dumps(v, indent=2), encoding="utf-8")
    os.replace(tmpj, OUT_JSON)


def refresh_skin(rainmeter: str | None, config: str) -> None:
    if not rainmeter:
        return
    try:
        subprocess.run([rainmeter, "!Refresh", config], timeout=10, check=False,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        pass


# ------------------------------------------------------------------ session-log fallback
def _log_window(w):
    if not isinstance(w, dict) or _num(w.get("used_percent")) is None:
        return None
    return {"usedPercent": w["used_percent"], "windowDurationMins": w.get("window_minutes"),
            "resetsAt": w.get("resets_at")}


def _iso_epoch(ts) -> float | None:
    try:
        return datetime.fromisoformat(str(ts).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def read_session_log_limits(homes: list[str | None], max_files: int = 12):
    """Newest rate_limits snapshot Codex itself wrote into its session logs.

    Read-only; looks only at event_msg/token_count lines and copies nothing but
    the percentages and reset times. Returns (result_like_app_server, as_of_epoch) or None.
    """
    files = []
    for h in homes:
        base = Path(h) if h else Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
        sess = base / "sessions"
        if sess.is_dir():
            files += [(f.stat().st_mtime, f) for f in sess.rglob("rollout-*.jsonl") if f.is_file()]
    files.sort(reverse=True)
    best = None
    for mtime, f in files[:max_files]:
        try:
            with f.open("rb") as fh:
                fh.seek(0, os.SEEK_END)
                size = fh.tell()
                fh.seek(max(0, size - 400_000))
                tail = fh.read().decode("utf-8", errors="ignore").splitlines()
        except OSError:
            continue
        for line in reversed(tail):
            if '"rate_limits"' not in line or '"token_count"' not in line:
                continue
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            payload = ev.get("payload") if isinstance(ev, dict) else None
            rl = payload.get("rate_limits") if isinstance(payload, dict) else None
            if not isinstance(rl, dict) or rl.get("limit_id") not in (None, "codex"):
                continue
            snap = {"primary": _log_window(rl.get("primary")), "secondary": _log_window(rl.get("secondary"))}
            if not (snap["primary"] or snap["secondary"]):
                continue
            when = _iso_epoch(ev.get("timestamp")) or mtime
            if best is None or when > best[1]:
                best = ({"rateLimits": snap}, when)
            break  # newest event in this file found
    return best


LOG_MAX_AGE_SECS = 3 * 3600


def apply_log_staleness(result: dict, as_of: float, now: float) -> dict:
    """Never invent numbers: drop a window if its snapshot is old or its reset time has passed."""
    snap = result["rateLimits"]
    too_old = (now - as_of) > LOG_MAX_AGE_SECS
    for key in ("primary", "secondary"):
        w = snap.get(key)
        if w and (too_old or (_num(w.get("resetsAt")) and w["resetsAt"] < now)):
            snap[key] = None
    return result


def diagnose(args) -> int:
    """Print where Codex keeps its login and what the app-server says. No secrets are printed."""
    print(f"codex_meter {APP_VERSION}")
    try:
        cmd = build_command(args)
    except RuntimeError as exc:
        print("codex binary:", exc)
        return 1
    print("command:", " ".join(cmd))
    print("CODEX_HOME env:", os.environ.get("CODEX_HOME") or "(not set)")
    for home in candidate_homes():
        label = home or "(codex default)"
        info = [f"home {label}"]
        if home:
            h = Path(home)
            info.append("auth.json " + ("present" if (h / "auth.json").is_file() else "absent"))
            cfg = h / "config.toml"
            if cfg.is_file():
                try:
                    for line in cfg.read_text(encoding="utf-8", errors="ignore").splitlines():
                        if line.strip().startswith("cli_auth_credentials_store"):
                            info.append(line.strip())
                except OSError:
                    pass
        # `codex login status` prints only "Logged in using ..." / "Not logged in"
        if not args.wsl and not args.mock:
            env = os.environ.copy()
            env.pop("OPENAI_API_KEY", None)
            if home:
                env["CODEX_HOME"] = home
            try:
                r = subprocess.run([cmd[0], "login", "status"], capture_output=True, text=True, timeout=20, env=env,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                info.append("login status: " + safe_text((r.stdout + " " + r.stderr).strip(), 80))
            except Exception as exc:  # noqa: BLE001
                info.append(f"login status failed: {type(exc).__name__}")
        c = AppServerClient(cmd, home)
        try:
            c.start()
            res = c.read_limits()
            w = pick_windows(res)
            info.append(f"rateLimits OK (5h window: {bool(w['five'])}, weekly window: {bool(w['week'])}, keys: {sorted(res.keys())[:8]})")
        except Exception as exc:  # noqa: BLE001
            info.append(f"rateLimits FAILED: {type(exc).__name__}: {exc}")
        finally:
            c.stop()
        print(" | ".join(info))
    got = read_session_log_limits(candidate_homes())
    if got:
        w = pick_windows(got[0])
        print(f"session log fallback: found snapshot from {datetime.fromtimestamp(got[1]).isoformat(timespec='seconds')} "
              f"(5h window: {bool(w['five'])}, weekly window: {bool(w['week'])})")
    else:
        print("session log fallback: no rate_limits snapshot found in session files")
    return 0


# ------------------------------------------------------------------ main loop
def connect_auto(args):
    """Start app-server, trying CODEX_HOME candidates until one returns limits."""
    cmd = build_command(args)
    if args.codex_home:
        homes = [args.codex_home]
    else:
        saved = load_state().get("home", "__none__")
        homes = candidate_homes()
        if saved != "__none__" and saved in homes:
            homes.remove(saved)
            homes.insert(0, saved)
    last_exc: Exception = RuntimeError("no profile tried")
    for home in homes:
        client = AppServerClient(cmd, home)
        try:
            client.start()
            result = client.read_limits()
            save_state({"home": home})
            log(f"connected, CODEX_HOME={home or 'default'}")
            return client, result
        except Exception as exc:  # noqa: BLE001
            log(f"home {home or 'default'}: {type(exc).__name__}: {exc}")
            last_exc = exc
            client.stop()
    raise last_exc


def one_cycle(client: AppServerClient | None, args, last_ok):
    now = time.time()
    try:
        if client is None:
            client, result = connect_auto(args)
        else:
            result = client.read_limits()
        wins = pick_windows(result)
        status = "OK" if (wins["five"] or wins["week"]) else "NO_DATA"
        v = build_vars(result, status, now, now)
        return client, v, now
    except PermissionError as exc:
        status = "SIGN_IN"
        log(str(exc))
    except Exception as exc:  # noqa: BLE001
        status = "ERROR"
        log(f"{type(exc).__name__}: {exc}")
    if client:
        client.stop()
    # Fallback: newest numbers Codex wrote into its own session logs
    got = read_session_log_limits(candidate_homes())
    if got:
        result, as_of = got
        result = apply_log_staleness(result, as_of, now)
        stamp = datetime.fromtimestamp(as_of).strftime("%a %I:%M %p").replace(" 0", " ")
        usable = bool(pick_windows(result)["five"] or pick_windows(result)["week"])
        if usable:
            note = f"From Codex session log (as of {stamp}); updates when you use Codex"
            log(f"live read failed ({status}); using session log from {stamp}")
            return None, build_vars(result, "LOG", now, as_of, note), last_ok
        note = f"STALE: no live data. Newest Codex log snapshot is from {stamp}"
        log(f"live read failed ({status}); session log snapshot too old ({stamp}), showing --")
        return None, build_vars(None, "STALE", now, last_ok, note), last_ok
    # keep last good numbers on screen when possible
    prev = {}
    try:
        prev = json.loads(OUT_JSON.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    prev.update({"Status": status, "Note": {"SIGN_IN": "Codex sign-in problem, see daemon.log"}.get(status, "Read failed, see daemon.log") + "; showing last numbers",
                 "UpdatedAt": datetime.fromtimestamp(now).strftime("%I:%M:%S %p").lstrip("0")})
    base = build_vars(None, status, now, last_ok)
    for k, val in base.items():
        prev.setdefault(k, val)
    return None, prev, last_ok


def main() -> int:
    ap = argparse.ArgumentParser(description="Codex usage meter daemon")
    ap.add_argument("--codex", help="Path to codex(.exe)")
    ap.add_argument("--wsl", action="store_true", help="Run `codex app-server` inside WSL")
    ap.add_argument("--codex-home", help="CODEX_HOME to use (default: Codex's own)")
    ap.add_argument("--interval", type=int, default=60, help="Seconds between reads (min 30)")
    ap.add_argument("--once", action="store_true", help="Read once, print, write files, exit")
    ap.add_argument("--find", action="store_true", help="List codex binaries found, then exit")
    ap.add_argument("--diagnose", action="store_true", help="Show where Codex keeps its login and test each profile")
    ap.add_argument("--mock", help=argparse.SUPPRESS)
    ap.add_argument("--rainmeter", help="Path to Rainmeter.exe to !Refresh the skin after each write")
    ap.add_argument("--config", default="CodexMeter", help="Rainmeter config name for --rainmeter")
    args = ap.parse_args()

    if args.diagnose:
        return diagnose(args)

    if args.find:
        for c in candidate_codex_paths():
            print(c[0])
        if not candidate_codex_paths():
            print("none found")
        return 0

    interval = max(30, args.interval)
    client, last_ok = None, None
    while True:
        client, v, last_ok = one_cycle(client, args, last_ok)
        write_outputs(v)
        refresh_skin(args.rainmeter, args.config)
        if args.once:
            print(json.dumps(v, indent=2))
            if client:
                client.stop()
            return 0 if v.get("Status") == "OK" else 1
        time.sleep(interval)


if __name__ == "__main__":
    sys.exit(main())
