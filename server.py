#!/usr/bin/env python3
"""HTTP control server for the BalatroBridge mod (bridge 2.x).

Sits in front of the file bridge (state.json / cmd.txt / reply.json) so that
agents on other machines (or local ones) can play over HTTP.

Run:   uv run server.py            (listens on 0.0.0.0:8765)
Env:   BALATRO_BOT_DIR  dir holding state.json/cmd.txt  (default: this script's folder;
                        must match the folder the mod uses)
       BALATRO_HOST     bind address                    (default 0.0.0.0 = whole LAN)
       BALATRO_PORT     port                            (default 8765)
       BALATRO_TOKEN    shared secret (else read from/created in DIR/token.txt)

Endpoints (all except /health require  Authorization: Bearer <token>):
  GET  /health
  GET  /state[?wait_phase=PHASE[,PHASE]][&timeout=N]
  GET  /collection[?set=joker][&filter=discovered|undiscovered|locked]
  GET  /profiles
  GET  /deck
  POST /action  {"action": "...", ...params}    -> {"result": "...", "state": {...}}
       By default the reply waits until animations finish, so "state" is ready
       to act on. Send "wait": false to get the state immediately instead.
"""
import hmac
import json
import os
import re
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

DIR = os.environ.get("BALATRO_BOT_DIR") or os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(DIR, "state.json")
CMD = os.path.join(DIR, "cmd.txt")
REPLY = os.path.join(DIR, "reply.json")
TOKEN_FILE = os.path.join(DIR, "token.txt")
LOG_FILE = os.path.join(DIR, "server.log")
HOST = os.environ.get("BALATRO_HOST", "0.0.0.0")
PORT = int(os.environ.get("BALATRO_PORT", "8765"))
ACTION_TIMEOUT = 15.0   # the mod itself waits up to 10s for animations before acting
SETTLE_TIMEOUT = 30.0   # then we wait this long for the result to finish animating
STATE_STALE_S = 5.0

# Actions accepted from clients (anything else is rejected before touching the game).
ACTIONS = {
    "play", "discard", "select", "sort", "move",
    "select_blind", "skip_blind", "reroll_boss",
    "cash_out", "shop_next", "reroll", "buy", "sell",
    "use", "pick", "skip_booster",
    "dismiss", "menu", "continue_run", "new_run",
    "load_profile", "create_profile",
}
QUERIES = {"collection": ("set", "filter"), "profiles": (), "deck": ()}

_lock = threading.Lock()
_seq_n = 0


def log(msg):
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(time.strftime("%H:%M:%S ") + str(msg) + "\n")
    except Exception:
        pass


def load_token():
    tok = os.environ.get("BALATRO_TOKEN")
    if tok:
        return tok.strip()
    if os.path.exists(TOKEN_FILE):
        with open(TOKEN_FILE, "r", encoding="utf-8") as f:
            tok = f.read().strip()
        if tok:
            return tok
    tok = secrets.token_urlsafe(24)
    with open(TOKEN_FILE, "w", encoding="utf-8") as f:
        f.write(tok + "\n")
    return tok


TOKEN = load_token()


def read_json(path):
    for _ in range(6):
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                return json.load(f)
        except Exception:
            time.sleep(0.03)  # the mod may be halfway through writing it
    return None


def read_state():
    return read_json(STATE)


def state_age():
    try:
        return round(time.time() - os.path.getmtime(STATE), 2)
    except OSError:
        return None


def replace_file(src, dst):
    """os.replace, retried: on Windows it fails while the mod has the file open."""
    for i in range(40):
        try:
            return os.replace(src, dst)
        except PermissionError:
            if i == 39:
                raise
            time.sleep(0.02)


def send(action, **kw):
    """Write a command through the file bridge and wait for the mod to ack it."""
    global _seq_n
    seq = "s%d-%d" % (int(time.time() * 1000), _seq_n)
    _seq_n += 1
    lines = ["seq=" + seq, "action=" + action]
    for k, v in kw.items():
        if v is None or not re.fullmatch(r"\w+", str(k)) or k in ("seq", "action"):
            continue
        lines.append("%s=%s" % (k, str(v).replace("\n", " ").replace("\r", " ")))
    tmp = CMD + ".srv.tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n")
    replace_file(tmp, CMD)
    t0 = time.time()
    while time.time() - t0 < ACTION_TIMEOUT:
        s = read_state()
        if s and str(s.get("seq")) == seq:
            return s
        time.sleep(0.05)
    return None


def settle(s, limit=SETTLE_TIMEOUT):
    """Wait for animations to finish so the returned state can be acted on."""
    t0 = time.time()
    calm = 0
    while time.time() - t0 < limit:
        cur = read_state()
        if cur:
            s = cur
            calm = calm + 1 if (not cur.get("busy") or cur.get("overlay")) else 0
            if calm >= 3:
                return s
        age = state_age()
        if age is None or age > STATE_STALE_S:
            return s
        time.sleep(0.12)
    s = dict(s)
    s["timed_out"] = True
    return s


class Handler(BaseHTTPRequestHandler):
    server_version = "BalatroBridgeHTTP/1.0"
    protocol_version = "HTTP/1.1"

    # --- helpers ---------------------------------------------------------
    def _send_json(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _auth_ok(self):
        hdr = self.headers.get("Authorization", "")
        tok = hdr[7:].strip() if hdr.lower().startswith("bearer ") else ""
        if not tok:
            tok = self.headers.get("X-API-Key", "").strip()
        return bool(tok) and hmac.compare_digest(tok, TOKEN)

    def _require_auth(self):
        if self._auth_ok():
            return True
        self._send_json(401, {"error": "unauthorized", "hint": "send Authorization: Bearer <token>"})
        return False

    def _state_with_meta(self, s):
        out = dict(s)
        age = state_age()
        out["age_s"] = age
        if age is None or age > STATE_STALE_S:
            out["stale"] = True
        return out

    def log_message(self, fmt, *args):  # quieter default access log -> LOG_FILE
        log("%s %s" % (self.address_string(), fmt % args))

    def _run(self, action, params, wait):
        """Send one command. Returns the acked state, or None after answering with an error."""
        age = state_age()
        if age is None or age > STATE_STALE_S:
            self._send_json(503, {"error": "game_not_responding",
                                  "hint": "is Balatro running with the BalatroBridge mod loaded?"})
            return None
        if not _lock.acquire(timeout=ACTION_TIMEOUT + SETTLE_TIMEOUT):
            self._send_json(503, {"error": "busy", "hint": "another client's action is still running"})
            return None
        try:
            s = send(action, **params)
            result = s.get("result") if s else None
            log("%s action %s %s -> %s" % (self.address_string(), action, params, result or "TIMEOUT"))
            if s is None:
                self._send_json(504, {"error": "timeout",
                                      "hint": "mod did not acknowledge within %.0fs" % ACTION_TIMEOUT})
                return None
            data = None
            if action in QUERIES:
                data = read_json(REPLY) if result == "ok" else None
                if data and str(data.get("seq")) != str(s.get("seq")):
                    data = None
            elif wait and result == "ok":
                s = settle(s)
            return result, s, data
        finally:
            _lock.release()

    def _query(self, name, params):
        r = self._run(name, params, False)
        if r is None:
            return
        result, _, data = r
        if not data:
            return self._send_json(400, {"error": result if result != "ok" else "no_reply"})
        return self._send_json(200, data["data"])

    # --- GET -------------------------------------------------------------
    def do_GET(self):
        u = urlparse(self.path)
        qs = parse_qs(u.query)
        if u.path == "/health":
            s = read_state()
            age = state_age()
            return self._send_json(200, {
                "ok": True,
                "service": "balatro-bridge",
                "game_responding": bool(s) and age is not None and age < STATE_STALE_S,
            })
        if u.path in ("/state", "/"):
            if not self._require_auth():
                return
            wait_phases = []
            timeout = 0.0
            if "wait_phase" in qs:
                wait_phases = [p.strip().upper() for p in qs["wait_phase"][0].split(",") if p.strip()]
                try:
                    timeout = min(float(qs.get("timeout", ["10"])[0]), 30.0)
                except ValueError:
                    timeout = 10.0
            t0 = time.time()
            while True:
                s = read_state()
                if s is None:
                    return self._send_json(503, {"error": "no_state",
                                                 "hint": "is Balatro running with the BalatroBridge mod loaded?"})
                if not wait_phases or str(s.get("phase", "")).upper() in wait_phases:
                    return self._send_json(200, self._state_with_meta(s))
                if time.time() - t0 >= timeout:
                    out = self._state_with_meta(s)
                    out["timed_out"] = True
                    return self._send_json(200, out)
                time.sleep(0.1)
        name = u.path.strip("/")
        if name in QUERIES:
            if not self._require_auth():
                return
            return self._query(name, {k: qs[k][0] for k in QUERIES[name] if k in qs})
        return self._send_json(404, {"error": "not_found"})

    # --- POST ------------------------------------------------------------
    def do_POST(self):
        u = urlparse(self.path)
        if u.path != "/action":
            return self._send_json(404, {"error": "not_found"})
        if not self._require_auth():
            return
        try:
            n = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            n = 0
        if n <= 0 or n > 65536:
            return self._send_json(400, {"error": "bad_length"})
        try:
            body = json.loads(self.rfile.read(n).decode("utf-8"))
            if not isinstance(body, dict):
                raise ValueError("body must be a JSON object")
        except Exception as e:
            return self._send_json(400, {"error": "bad_json", "detail": str(e)})
        action = str(body.pop("action", "")).strip()
        if action not in ACTIONS:
            return self._send_json(400, {"error": "unknown_action", "action": action,
                                         "allowed": sorted(ACTIONS)})
        wait = body.pop("wait", True) not in (False, 0, "0", "false")
        params = {}
        for k, v in body.items():
            if isinstance(v, bool):
                v = "1" if v else "0"
            params[str(k)] = v
        r = self._run(action, params, wait)
        if r is None:
            return
        result, s, _ = r
        return self._send_json(200, {"result": result, "state": self._state_with_meta(s)})


def main():
    srv = ThreadingHTTPServer((HOST, PORT), Handler)
    srv.daemon_threads = True
    print("Balatro Bridge HTTP server listening on %s:%d" % (HOST, PORT))
    print("state dir: %s" % DIR)
    print("token:     %s" % TOKEN)
    print("local URL: http://127.0.0.1:%d" % PORT)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("bye")
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
