#!/usr/bin/env python3
"""Drive the BalatroBridge mod directly through its files, without the HTTP server.

Takes the same commands as balatro-player/scripts/client.py (run with --help).
Don't use it while an agent is playing over HTTP: both control the same game.

Env: BALATRO_BOT_DIR  folder the mod uses (default: this script's folder)
"""
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
DIR = os.environ.get("BALATRO_BOT_DIR") or HERE
sys.path.insert(0, os.path.join(HERE, "balatro-player", "scripts"))
import client  # noqa: E402


def read_json(name):
    for _ in range(6):
        try:
            with open(os.path.join(DIR, name), "r", encoding="utf-8", errors="replace") as f:
                return json.load(f)
        except Exception:
            time.sleep(0.03)
    return None


def wait_until(test, limit):
    t0 = time.time()
    s = None
    while time.time() - t0 < limit:
        s = read_json("state.json")
        if s and test(s):
            return s, True
        time.sleep(0.1)
    return s, False


def replace_file(src, dst):
    """os.replace, retried: on Windows it fails while the mod has the file open."""
    for i in range(40):
        try:
            return os.replace(src, dst)
        except PermissionError:
            if i == 39:
                raise
            time.sleep(0.02)


def send(body):
    seq = "b%d" % (time.time() * 1000)
    lines = ["seq=" + seq]
    lines += ["%s=%s" % (k, str(v).replace("\n", " ").replace("\r", " ")) for k, v in body.items()]
    path = os.path.join(DIR, "cmd.txt")
    with open(path + ".tmp", "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n")
    replace_file(path + ".tmp", path)
    s, ok = wait_until(lambda x: str(x.get("seq")) == seq, 15)
    return s if ok else None


def request(kind, what, params=None):
    if kind == "state":
        phases = [p.strip().upper() for p in (params or {}).get("wait_phase", "").split(",") if p.strip()]
        s, ok = wait_until(lambda x: not phases or x.get("phase") in phases, (params or {}).get("timeout", 1))
        if s is None:
            return {"error": "no_state", "hint": "is Balatro running with the mod loaded? (looking in %s)" % DIR}
        return s if ok else dict(s, timed_out=True)
    body = dict(params or {}, action=what) if kind == "query" else what
    s = send(body)
    if s is None:
        return {"error": "timeout", "hint": "mod did not answer (looking in %s)" % DIR}
    if kind == "query":
        reply = read_json("reply.json") if s.get("result") == "ok" else None
        return reply["data"] if reply else {"error": s.get("result")}
    result = s.get("result")
    if result == "ok":
        time.sleep(0.3)
        s, _ = wait_until(lambda x: not x.get("busy") or x.get("overlay"), 30)
    return {"result": result, "state": s}


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(client.main(sys.argv, request))
