# Codex Usage Meter

A small Rainmeter widget that shows your Codex **5-hour** and **weekly** usage and when each one resets. Same style as the SLT / Dialog meters.

How it works: `codex_meter.py` starts `codex app-server` (the same program the Codex app uses), sends one read-only request, `account/rateLimits/read`, every ~60 s, and writes `variables.inc`. The skin `CodexMeter.ini` reads that file. It re-reads it every 30 s on its own timer, and the daemon also refreshes the skin right after each write when it can find Rainmeter.exe (`--no-refresh` turns that off), so the numbers update by themselves - no clicks, no Refresh all.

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

## Where Codex runs, and what the meter can see
Codex can run in three places: the Windows app, WSL (e.g. via First Mate), and a remote Linux server (e.g. Instinct's sandbox). Limits belong to the **account**, so a live read from any one place shows the total across all three.
- **Live read (preferred):** the meter asks Windows Codex first, then WSL Codex (`wsl.exe -e bash -lc "codex app-server"`). Whichever works is shown as "Windows (live)" or "WSL (live)".
- **Fallback, this laptop only:** if no live read works, it reads the newest `rate_limits` numbers Codex wrote into the Windows session logs (`~\.codex\sessions`, read-only, percentages and reset times only; WSL logs only with `--with-wsl`) and shows the freshest one, labelled "Windows log" or "WSL log" with the time. Runs on other machines (a server) are **not** in these logs, so these numbers can be too low. They are only used if under 3 hours old and the reset time is still ahead; otherwise the skin shows `--` and STALE. It never shows a made-up 0%.
- Options: `--with-wsl`, `--wsl` (WSL only), `--wsl-distro NAME`, `--wsl-codex-home PATH`.

## Check from inside WSL (no Windows involvement)
In your WSL terminal, one command, read-only, writes no files:
`curl -fsSL https://raw.githubusercontent.com/janithush/codex-usage-meter/main/codex_meter.py | python3 - --check`
or from a clone: `python3 codex_meter.py --check`. It does one live read (with the refresh retry), falls back to the WSL session log, and prints a short result. On Windows use `python codex_meter.py --check`.

## Expired login (401)
`account/rateLimits/read` does not refresh an expired login by itself. On a 401 the meter asks Codex to refresh its own login (`account/read` with `refreshToken: true`, the normal Codex refresh flow) and retries once. The meter never reads or handles tokens; Codex updates its own login file as it does in normal use.

## If something goes wrong
The widget never shows a raw error number, link or exception, and the daemon never crashes. The banner at the bottom says what happened in plain words, the last good numbers stay on screen, and it retries by itself with backoff (a failing source is poked less often the longer it fails). Details are in `daemon.log`.
- `Codex login expired - sign in again` (SIGN_IN): the meter first tries Codex's own token refresh; if that is not enough, sign in via the Codex app and it recovers.
- `No internet connection - retrying` (OFFLINE)
- `Codex server issue - retrying` (SERVER): the Codex service is having a problem, or the local app-server stopped.
- `Codex is not responding - retrying` (TIMEOUT)
- `Codex app not found - open Codex once` (SETUP)
- `Could not read usage - retrying` (ERROR): anything else.

## Troubleshooting
- Numbers only change when you click or manually refresh: fixed in v1.6.1. The skin's reload timer used Rainmeter's `Counter`, which is not reset by `!Refresh`, so it fired once after load and never again. Update the skin and the script; the daemon now also pushes a refresh after each write.
- Not found: pass the binary: `python codex_meter.py --codex "C:\path\to\codex.exe"`. The Windows Codex app bundles `codex.exe` in its `resources` folder; set `CODEX_CLI_PATH` to it if you know where it is.
- Codex only lives in WSL: `python codex_meter.py --wsl`.
- `SIGN_IN` status: run `python codex_meter.py --diagnose` and read its lines (it shows which Codex profile folders exist, whether auth.json is present, `codex login status`, and the app-server answer; no secrets are printed). The meter tries several profile folders automatically and remembers the one that works; force one with `--codex-home PATH`. If Codex itself is not signed in, sign in via the Codex app and the meter recovers by itself.
- Any error status: the widget banner names it in plain words (see the list above); details are in `daemon.log`. Last good numbers stay on screen.
- Percentages come from an unofficial Codex method and the allowance rules can change (ChatGPT and Codex share one allowance from December). Compare with Settings > Usage once.

## Test (no login needed)
`python -m unittest -v tests.test_codex_meter` uses a fake app-server.
