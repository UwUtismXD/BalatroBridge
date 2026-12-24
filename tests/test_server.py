# /// script
# requires-python = ">=3.11"
# ///
"""uv run tests/test_server.py

Tests the mod's HTTP server using the Lua and network libraries that ship with Balatro, so the
game has to be installed (Windows only) but not running. Set BALATRO_GAME_DIR and BALATRO_MODS_DIR
if they aren't in the usual places.
"""
import ctypes
import http.client
import json
import os
import socket
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GAME = Path(os.environ.get("BALATRO_GAME_DIR") or r"C:\Program Files (x86)\Steam\steamapps\common\Balatro")
MODS = Path(os.environ.get("BALATRO_MODS_DIR") or os.path.expandvars(r"%APPDATA%\Balatro\Mods"))


def run_lua(script, *args):
    """Run a Lua file with the game's lua51.dll and love.dll (which contains LuaSocket)."""
    # Load Windows' own winmm first, or love.dll picks up the game folder's copy, which is Lovely.
    ctypes.WinDLL(str(Path(os.environ["SystemRoot"], "System32", "winmm.dll")))
    os.add_dll_directory(str(GAME))
    lua, love = ctypes.CDLL(str(GAME / "lua51.dll")), ctypes.CDLL(str(GAME / "love.dll"))
    lua.luaL_newstate.restype = ctypes.c_void_p
    lua.lua_tolstring.restype = ctypes.c_char_p
    L = ctypes.c_void_p(lua.luaL_newstate())
    lua.luaL_openlibs(L)
    lua.lua_pushcclosure(L, ctypes.cast(love.luaopen_love, ctypes.c_void_p), 0)
    err = lua.lua_pcall(L, 0, 0, 0) or lua.luaL_loadfile(L, str(script).encode())
    if not err:
        for a in args:
            lua.lua_pushstring(L, str(a).encode())
        err = lua.lua_pcall(L, len(args), 0, 0)
    if err:
        sys.exit("lua: %s" % lua.lua_tolstring(L, -1, None).decode())


def json_lua():
    return next(MODS.glob("*/libs/json/json.lua"), None)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@unittest.skipUnless((GAME / "love.dll").exists() and json_lua(), "Balatro or Steamodded not found")
class ServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.port = free_port()
        cls.start()

    @classmethod
    def start(cls):
        cls.proc = subprocess.Popen(
            [sys.executable, __file__, "--host", str(ROOT).replace("\\", "/"), str(cls.port), str(json_lua())],
            stdout=subprocess.PIPE, text=True)
        cls.first_line = cls.proc.stdout.readline()

    @classmethod
    def tearDownClass(cls):
        cls.proc.kill()
        cls.proc.communicate()

    def call(self, method, path, body=None, token="secret", headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        h = dict(headers or {})
        if token:
            h["Authorization"] = "Bearer " + token
        c.request(method, path, json.dumps(body) if isinstance(body, dict) else body, h)
        r = c.getresponse()
        out = r.status, json.loads(r.read())
        c.close()
        return out

    def test_auth(self):
        self.assertEqual(self.call("GET", "/health", token=None)[1]["game_responding"], True)
        for bad in (None, "wrong", "secreT", "secret2"):
            for method, path in (("GET", "/state"), ("GET", "/deck"), ("POST", "/action")):
                self.assertEqual(self.call(method, path, token=bad)[0], 401)
        self.assertEqual(self.call("GET", "/state", token=None, headers={"X-API-Key": "secret"})[0], 200)

    def test_action_waits_for_animations(self):
        t0 = time.time()
        code, r = self.call("POST", "/action", {"action": "play", "cards": [1, 3, 5]})
        self.assertEqual((code, r["result"], r["state"]["busy"], r["state"]["last"]), (200, "ok", "", "1,3,5"))
        self.assertGreater(time.time() - t0, 0.8)

    def test_action_without_waiting(self):
        r = self.call("POST", "/action", {"action": "play", "cards": "1", "wait": False})[1]
        self.assertEqual(r["state"]["busy"], "animating")

    def test_refused_action(self):
        code, r = self.call("POST", "/action", {"action": "sell", "idx": 1})
        self.assertEqual((code, r["result"]), (200, "cannot_sell"))

    def test_queries(self):
        self.assertEqual(self.call("GET", "/deck"), (200, {"left": 52, "cards": []}))
        self.assertEqual(self.call("GET", "/collection?set=a%20b+c"), (400, {"error": "unknown_set:a b c"}))

    def test_bad_requests(self):
        for body, error in ((None, "bad_length"), ("{nope", "bad_json"), ("[1]", "bad_json"), ("5", "bad_json"),
                            ({"action": "quit"}, "unknown_action"), ("x" * 70000, "bad_length")):
            try:
                code, r = self.call("POST", "/action", body)
            except ConnectionError:  # allowed for the oversized body: the server hangs up mid-upload
                self.assertEqual(len(body), 70000)
                continue
            self.assertEqual((code, r["error"]), (400, error))
        self.assertEqual(self.call("GET", "/nope")[0], 404)

    def test_wait_phase(self):
        self.assertNotIn("timed_out", self.call("GET", "/state?wait_phase=shop,ROUND_EVAL")[1])
        t0 = time.time()
        self.assertTrue(self.call("GET", "/state?wait_phase=GAME_OVER&timeout=1")[1]["timed_out"])
        self.assertGreater(time.time() - t0, 0.9)

    def test_parallel_actions_take_turns(self):
        before = self.call("GET", "/state")[1]["moves"]
        got = []
        run = lambda i: got.append(self.call("POST", "/action", {"action": "new_run", "name": str(i)})[1]["state"]["last"])
        ts = [threading.Thread(target=run, args=(i,)) for i in range(3)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        self.assertEqual(sorted(got), ["0", "1", "2"])
        self.assertEqual(self.call("GET", "/state")[1]["moves"], before + 3)

    def test_split_request_and_slow_client(self):
        body = b'{"action": "play", "cards": "7"}'
        with socket.create_connection(("127.0.0.1", self.port)) as s:
            for part in (b"POST /act", b"ion HTTP/1.1\r\nauthorization: bearer sec", b"ret\r\nContent-Length: %d\r\n\r" % len(body),
                         b"\n" + body[:9], body[9:]):
                s.sendall(part)
                time.sleep(0.05)
            self.assertEqual(self.call("GET", "/health")[0], 200)
            data = b""
            while chunk := s.recv(4096):
                data += chunk
        self.assertIn(b'"last":"7"', data)

    def test_large_reply(self):
        r = self.call("POST", "/action", {"action": "sort"})[1]
        self.assertEqual(len(r["state"]["big"]), 3000000)
        self.call("POST", "/action", {"action": "play"})

    def test_port_in_use(self):
        """Another program on 127.0.0.1 must be noticed, and the server must take over once it's gone."""
        class Other(ServerTest):
            pass
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            s.listen()
            Other.port = s.getsockname()[1]
            Other.start()
        self.addCleanup(Other.tearDownClass)
        self.assertIn("ERROR: server can't use", Other.first_line)
        self.assertIn("listening", Other.proc.stdout.readline())


if __name__ == "__main__":
    if sys.argv[1:2] == ["--host"]:
        run_lua(ROOT / "tests" / "server_host.lua", *sys.argv[2:])
    else:
        unittest.main()
