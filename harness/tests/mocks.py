"""A small fake Balatro bridge and a fake LLM server, so the harness can be tested without either."""
import json
import random
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import hands  # noqa: E402

VALUES = [str(n) for n in range(2, 11)] + ["Jack", "Queen", "King", "Ace"]
NOMINAL = {**{str(n): n for n in range(2, 11)}, "Jack": 10, "Queen": 10, "King": 10, "Ace": 11}
LEVELS = {"High Card": (5, 1), "Pair": (10, 2), "Two Pair": (20, 2), "Three of a Kind": (30, 3), "Straight": (30, 4),
          "Flush": (35, 4), "Full House": (40, 4), "Four of a Kind": (60, 7), "Straight Flush": (100, 8)}
ORDER = ["Small", "Big", "Boss"]


class MockGame:
    """Follows the bridge's rules, including won=true after a LOST final boss."""

    def __init__(self, power=1.0, win_ante=2, boss="bl_wall"):
        self.power, self.win_ante, self.boss = power, win_ante, boss
        self.rng, self.seedn = random.Random(1), 0
        self.phase, self.save, self.run, self.overlay = "MAIN_MENU", None, None, ""
        self.profile, self.down, self.log = 2, False, []

    def start(self, seed=None):
        self.seedn += 1
        self.run = dict(seed=seed or "MOCK%04d" % self.seedn, seeded=bool(seed), ante=1, round=0, money=4, stage=0,
                        jokers=[], cons=[], won=False, score=0, hl=4, dl=3, hand=[], deck=[], target=0)
        self.phase, self.overlay, self.save = "BLIND_SELECT", "", self.run

    def draw(self):
        r = self.run
        while len(r["hand"]) < 8 and r["deck"]:
            r["hand"].append(r["deck"].pop())
        r["hand"].sort(key=lambda c: -hands.RANKS[c["value"]])
        for i, c in enumerate(r["hand"], 1):
            c["i"] = i

    def shop(self):
        J = lambda i: dict(i=i, kind="card", key="j_joker", name="Joker", set="Joker", cost=2, desc="+4 Mult", stickers=[])
        P = lambda i: dict(i=i, kind="card", key="c_pluto", name="Pluto", set="Planet", cost=3, desc="Level up", stickers=[])
        self.run["shop"] = [J(1), P(2), dict(i=1, kind="booster", key="p_x", name="Arcana Pack", set="Booster", cost=4, desc="")]

    def state(self):
        s = dict(phase=self.phase, overlay=self.overlay, busy="", result="ok", bridge="mock",
                 profile=dict(slot=self.profile, name="P%d" % self.profile))
        if self.phase == "MAIN_MENU":
            return dict(s, saved_game=self.save is not None)
        r = self.run
        items = lambda k: [dict(c, i=i, sell=1) for i, c in enumerate(r[k], 1)]
        s.update(ante=r["ante"], win_ante=self.win_ante, won=r["won"], round=r["round"], money=r["money"],
                 spendable=r["money"], score=r["score"], target=r["target"], seed=r["seed"], seeded=r["seeded"],
                 deck="Red Deck", stake=1, hands_left=r["hl"], discards_left=r["dl"], reroll_cost=5, free_rerolls=0,
                 joker_slots=5, consumable_slots=2, jokers=items("jokers"), consumables=items("cons"),
                 blind=ORDER[r["stage"]] + " Blind", blind_desc="", blind_on_deck=ORDER[r["stage"]],
                 blind_key=self.boss if r["stage"] == 2 else "bl_small", hand=r["hand"], vouchers=[], tags=[],
                 shop=r.get("shop", []) if self.phase == "SHOP" else [], pack=[], pack_choices=0, can_reroll_boss=False,
                 hand_levels={k: dict(level=1, chips=c, mult=m, played=0) for k, (c, m) in LEVELS.items()},
                 blind_choices={k: dict(name=k + " Blind", chips=300, dollars=3, desc="", state="Upcoming",
                                        skip_tag=dict(name="T", desc="d") if k != "Boss" else None) for k in ORDER})
        if self.phase == "PACK_OPEN":
            s.update(pack=[dict(i=1, key="c_fool", name="Hermit", set="Tarot", desc="money")], pack_choices=1, pack_name="Arcana")
        if r.get("sel"):
            name, _ = hands.classify(r["sel"])
            s["selected"] = dict(hand=name, blocked_by_blind=s["blind_key"] == "bl_psychic" and len(r["sel"]) < 5)
        return s

    def act(self, b):
        a, r = b["action"], self.run
        self.log.append(b)
        if a == "new_run":
            if self.phase not in ("MAIN_MENU", "GAME_OVER"):
                return "not_main_menu"
            if self.phase == "MAIN_MENU" and self.save and str(b.get("force")) != "1":
                return "saved_game_exists:use_continue_run_or_force"
            self.start(b.get("seed"))
            return "ok"
        if a == "menu":
            self.phase, self.overlay = "MAIN_MENU", ""
            return "ok"
        if a == "continue_run":
            if self.phase != "MAIN_MENU" or not self.save:
                return "no_saved_game"
            self.run, self.phase = self.save, "BLIND_SELECT" if not self.save["won"] else "SHOP"
            self.run["hand"] = []
            self.run["round"] -= 1 if self.run["score"] or self.run["target"] else 0
            return "ok"
        if a == "load_profile":
            self.profile = int(b["slot"])
            return "ok"
        if self.overlay and a != "dismiss":
            return "overlay_open:" + self.overlay
        if a == "dismiss":
            self.overlay = ""
            return "ok"
        need = dict(select_blind="BLIND_SELECT", skip_blind="BLIND_SELECT", play="SELECTING_HAND", select="SELECTING_HAND",
                    discard="SELECTING_HAND", cash_out="ROUND_EVAL", buy="SHOP", reroll="SHOP", shop_next="SHOP",
                    pick="PACK_OPEN", skip_booster="PACK_OPEN").get(a, self.phase)
        if self.phase != need:
            return "wrong_state:1"
        if a == "select_blind":
            deck = [dict(value=v, suit=s, nominal=NOMINAL[v], enh="c_base", key="c_base", edition="", seal="", debuff=False)
                    for v in VALUES for s in hands.SUITS]
            self.rng.shuffle(deck)
            r.update(deck=deck, hand=[], score=0, hl=4, dl=3, round=r["round"] + 1,
                     target=300 * r["ante"] * (1, 1.5, 2)[r["stage"]])
            self.draw()
            self.phase = "SELECTING_HAND"
        elif a in ("play", "discard", "select"):
            idx = [int(x) for x in b["cards"].split(",")]
            used = [c for c in r["hand"] if c["i"] in idx]
            if a == "select":
                r["sel"] = used
                return "ok"
            r["sel"] = None
            if a == "discard":
                if not r["dl"]:
                    return "no_discards_left"
                r["dl"] -= 1
            else:
                r["hl"] -= 1
                name, scoring = hands.classify(used)
                c, m = LEVELS[name]
                r["score"] += int((c + sum(used[i]["nominal"] for i in scoring)) * (m + 4 * len(r["jokers"])) * self.power)
            r["hand"] = [c for c in r["hand"] if c["i"] not in idx]
            boss_end = r["stage"] == 2 and r["ante"] == self.win_ante
            if a == "play" and r["score"] >= r["target"]:
                self.phase = "ROUND_EVAL"
                if boss_end:
                    r["won"], self.overlay = True, "win"
            elif a == "play" and not r["hl"]:
                self.phase, self.overlay, self.save = "GAME_OVER", "game_over", None
                r["won"] = r["won"] or boss_end          # the real game does this too
            else:
                self.draw()
        elif a == "cash_out":
            r["money"] += 5
            r["stage"] += 1
            if r["stage"] == 3:
                r["stage"], r["ante"] = 0, r["ante"] + 1
            r["hand"] = []
            self.shop()
            self.phase = "SHOP"
        elif a == "buy":
            it = next((c for c in r["shop"] if c["kind"] == b["kind"] and c["i"] == int(b["idx"])), None)
            if not it:
                return "no_shop_card"
            if it["cost"] > r["money"]:
                return "too_expensive"
            if it["set"] == "Joker" and len(r["jokers"]) >= 5:
                return "no_space"
            r["money"] -= it["cost"]
            r["shop"].remove(it)
            for kind in ("card", "booster"):
                for i, c in enumerate([c for c in r["shop"] if c["kind"] == kind], 1):
                    c["i"] = i
            if it["set"] == "Joker":
                r["jokers"].append({k: v for k, v in it.items() if k not in ("cost", "kind")})
            if it["kind"] == "booster":
                self.phase = "PACK_OPEN"
        elif a in ("pick", "skip_booster"):
            self.phase = "SHOP"
        elif a == "shop_next":
            self.phase = "BLIND_SELECT"
        return "ok"


def serve(route):
    class H(BaseHTTPRequestHandler):
        def go(self):
            n = int(self.headers.get("Content-Length") or 0)
            code, obj = route(self.path, json.loads(self.rfile.read(n)) if n else None)
            data = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        do_GET = do_POST = go

        def log_message(self, *a):
            pass
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return "http://127.0.0.1:%d" % srv.server_port


def serve_game(g):
    def route(path, body):
        if path == "/health":
            return 200, {"ok": True, "game_responding": not g.down}
        if g.down:
            return 503, {"error": "game_not_responding"}
        if path.startswith("/state"):
            return 200, g.state()
        if path == "/deck":
            return 200, {"cards": [dict(c, in_deck=True) for c in g.run["deck"]]}
        res = g.act(body)
        return 200, {"result": res, "state": json.loads(json.dumps(g.state()))}
    return serve(route)


def serve_llm(reply):
    """reply(messages, call number) -> text, or an int HTTP status to fail with."""
    seen = []

    def route(path, body):
        if path.endswith("/models"):
            return 200, {"data": [{"id": "mock-model"}]}
        if not path.endswith("/chat/completions"):
            return 404, {}
        seen.append(body)
        text = reply(body["messages"], len(seen))
        if isinstance(text, int):
            return text, {"error": "x"}
        return 200, {"choices": [{"message": {"content": text}, "finish_reason": "stop"}],
                     "usage": {"prompt_tokens": sum(len(m["content"]) for m in body["messages"]) // 4, "completion_tokens": 20}}
    return serve(route) + "/v1", seen
