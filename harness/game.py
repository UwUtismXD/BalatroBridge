"""HTTP client for the Balatro Bridge server (server.py in the parent folder)."""
import json
import os
import time
import urllib.error
import urllib.request


class GameDown(Exception):
    """Game or bridge isn't answering. Whether the last action landed is unknown: re-read state."""


class Stop(Exception):
    """Something only the human can sort out. Ends the session cleanly."""


def load_token(cfg, base_dir):
    tok = os.environ.get("BALATRO_TOKEN", "").strip()
    if tok:
        return tok
    path = os.path.join(base_dir, cfg.get("token_file", "../token.txt"))
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    raise Stop("No bridge token. Set BALATRO_TOKEN, or point game.token_file at the server's token.txt.")


class Game:
    def __init__(self, url, token):
        self.url = os.environ.get("BALATRO_URL", url).rstrip("/")
        self.token = token

    def _call(self, method, path, body=None, timeout=75):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.url + path, data=data, method=method)
        req.add_header("Authorization", "Bearer " + self.token)
        if data is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            try:
                err = json.loads(e.read().decode("utf-8"))
            except Exception:
                err = {"error": "http_%d" % e.code}
            if e.code == 401:
                raise Stop("The bridge rejected the token (401).")
            if e.code >= 500:
                raise GameDown(err.get("error", "http_%d" % e.code))
            return err
        except (OSError, ValueError) as e:
            raise GameDown("%s: %s" % (type(e).__name__, e))

    def responding(self):
        try:
            return bool(self._call("GET", "/health", timeout=5).get("game_responding"))
        except GameDown:
            return False

    def state(self):
        s = self._call("GET", "/state", timeout=15)
        if "phase" not in s:
            raise GameDown(s.get("error", "no state"))
        if s.get("stale"):
            raise GameDown("state is stale")
        return s

    def settled(self, limit=180):
        """State once the game can take input. A game that stays busy this long has hung."""
        t0 = time.time()
        while True:
            s = self.state()
            if not s.get("busy") or s.get("overlay"):
                return s
            if time.time() - t0 > limit:
                raise GameDown("stuck busy: " + s["busy"])
            time.sleep(0.3)

    def deck(self):
        r = self._call("GET", "/deck")
        return None if "error" in r else r

    def act(self, body):
        """Returns (result, state or None). Never resends: after a GameDown, re-read the state."""
        r = self._call("POST", "/action", body)
        if "result" not in r:
            return "rejected:" + str(r.get("error")), None
        return r["result"] or "no_result", r.get("state")
