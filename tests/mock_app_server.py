"""Fake `codex app-server` for tests: speaks newline-delimited JSON-RPC, no network, no login."""
import json, sys, time
mode = sys.argv[1] if len(sys.argv) > 1 else "ok"
now = int(time.time())
refreshed = False
for line in sys.stdin:
    msg = json.loads(line)
    m, rid = msg.get("method"), msg.get("id")
    if rid is None:
        continue
    if m == "initialize":
        out = {"id": rid, "result": {"userAgent": "mock"}}
    elif m == "account/read":
        refreshed = bool((msg.get("params") or {}).get("refreshToken"))
        out = {"id": rid, "result": {"account": {"type": "chatgpt"}, "requiresOpenaiAuth": False}}
    elif m == "account/rateLimits/read":
        if mode == "hang":
            continue  # never answer: the client times out
        if mode == "die":
            sys.exit(1)  # app-server dies mid-request
        if mode == "auth" or (mode == "stale" and not refreshed):
            out = {"id": rid, "error": {"code": 401, "message": "authentication required"}}
        elif mode == "offline":
            out = {"id": rid, "error": {"code": -32000, "message": "network unreachable: ENETUNREACH, no internet connection"}}
        elif mode == "server":
            out = {"id": rid, "error": {"code": 500, "message": "internal server error"}}
        elif mode == "garbage":
            out = {"id": rid, "result": None}
        else:
            snap = {"limitId": "codex", "primary": {"usedPercent": 37, "windowDurationMins": 300, "resetsAt": now + 2 * 3600 + 14 * 60},
                    "secondary": {"usedPercent": 62.5, "windowDurationMins": 10080, "resetsAt": now + 3 * 86400 + 5 * 3600}}
            if mode == "swapped":
                snap["primary"], snap["secondary"] = snap["secondary"], snap["primary"]
            out = {"id": rid, "result": {"ordinaryUsageAllowed": True, "rateLimits": snap, "rateLimitsByLimitId": {"codex": snap},
                                          "rateLimitResetCredits": None, "accountId": None, "rateLimitUpsell": None}}
    else:
        out = {"id": rid, "error": {"code": -32601, "message": "unknown"}}
    sys.stdout.write(json.dumps(out) + "\n"); sys.stdout.flush()
