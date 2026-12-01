# Codex Usage Meter

A small Rainmeter widget that shows your Codex **5-hour** and **weekly** usage and when each one resets. Same style as the SLT / Dialog meters.

How it works: `codex_meter.py` starts `codex app-server` (the same program the Codex app uses), sends one read-only request, `account/rateLimits/read`, every ~60 s, and writes `variables.inc`. The skin `CodexMeter.ini` reads that file.

## Safety
- Python standard library only. No pip packages.
- Never reads `auth.json`, cookies, API keys or browser data. Codex handles its own sign-in.
- Only one RPC method is allowed in code (`account/rateLimits/read`, plus `initialize`). No credit redeem, no purchase.
- No network code of its own.
- `variables.inc`, `data.json`, `daemon.log` stay local (git-ignored).

## Run (Windows)
1. Install Python 3.10+ and Rainmeter.
2. Clone this repo into your Rainmeter skins folder, e.g. `Documents\Rainmeter\Skins\CodexMeter`, or clone anywhere and run the steps below.
3. Find Codex: `python codex_meter.py --find`
   - If it prints a path, fine. If not, see Troubleshooting.
4. Test once: `python codex_meter.py --once` (should print your 5h and weekly numbers, Status OK).
5. Start it: double-click `launch_daemon.vbs` (runs in the background).
6. In Rainmeter: Refresh all, load `CodexMeter` > `CodexMeter.ini`.
7. Optional autostart: put a shortcut to `launch_daemon.vbs` in `shell:startup`.

## Fallback: Codex session logs
If the live read fails (for example a 401 from the usage endpoint), the meter reads the newest `rate_limits` numbers Codex itself wrote into `~/.codex/sessions/**/rollout-*.jsonl` (only the percentages and reset times, read-only). The skin then shows a note "From Codex session log (as of ...)". These numbers only update when you use Codex. If a window's reset time has passed, it shows 0% until the next Codex activity.

## Troubleshooting
- Not found: pass the binary: `python codex_meter.py --codex "C:\path\to\codex.exe"`. The Windows Codex app bundles `codex.exe` in its `resources` folder; set `CODEX_CLI_PATH` to it if you know where it is.
- Codex only lives in WSL: `python codex_meter.py --wsl`.
- `SIGN_IN` status: run `python codex_meter.py --diagnose` and read its lines (it shows which Codex profile folders exist, whether auth.json is present, `codex login status`, and the app-server answer; no secrets are printed). The meter tries several profile folders automatically and remembers the one that works; force one with `--codex-home PATH`. If Codex itself is not signed in, sign in via the Codex app and the meter recovers by itself.
- Status `ERROR` / `NO_DATA`: see `daemon.log`. Last good numbers stay on screen.
- Percentages come from an unofficial Codex method and the allowance rules can change (ChatGPT and Codex share one allowance from December). Compare with Settings > Usage once.

## Test (no login needed)
`python -m unittest -v tests.test_codex_meter` uses a fake app-server.
