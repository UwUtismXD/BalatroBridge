#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# ///
"""Overnight Balatro harness: any OpenAI-compatible LLM server vs the Balatro Bridge.

  uv run harness.py check                 test both connections, show the current prompt (never touches the game)
  uv run harness.py run --hours 8         play run after run, then print the results
  uv run harness.py run --runs 5 --bot    same, with the built-in rule bot instead of an LLM (a baseline)
  uv run harness.py report                win/loss table for everything played so far

Ctrl+C stops safely. The unfinished run stays saved and is picked up next time.
"""
import argparse
import json
import os
import subprocess
import sys
import time
import tomllib

import bot
import prompt
from game import Game, GameDown, Stop, load_token
from llm import LLM, LLMBadRequest, LLMDown, find_action, visible
from report import report

HERE = os.path.dirname(os.path.abspath(__file__))
DECIDE = ("BLIND_SELECT", "SELECTING_HAND", "SHOP", "PACK_OPEN")
CHECK_FIRST = ("bl_eye", "bl_mouth", "bl_psychic")   # bosses that can zero a whole hand
STEP_LIMIT = {"SELECTING_HAND": 8, "SHOP": 25, "PACK_OPEN": 8, "BLIND_SELECT": 6}


def say(msg):
    print(time.strftime("%H:%M:%S ") + msg, flush=True)


def fingerprint(s):
    ids = lambda k: [(c.get("key"), c.get("value"), c.get("suit")) for c in s.get(k) or []]
    return json.dumps([s.get(k) for k in ("phase", "seed", "money", "score", "hands_left", "discards_left", "overlay")]
                      + [ids(k) for k in ("hand", "jokers", "consumables", "shop", "pack")])


class Harness:
    def __init__(self, cfg, args, data_dir):
        self.cfg, self.args, self.data = cfg, args, data_dir
        self.run_cfg, self.ctx = cfg.get("run", {}), cfg.get("context", {})
        self.lim, self.gcfg = cfg.get("limits", {}), cfg["game"]
        os.makedirs(os.path.join(data_dir, "runs"), exist_ok=True)
        self.results = os.path.join(data_dir, "results.jsonl")
        self.cur_path = os.path.join(data_dir, "current.json")
        self.game = Game(self.gcfg["url"], load_token(self.gcfg, HERE))
        self.llm = None if args.bot else LLM(cfg["llm"])
        with open(os.path.join(HERE, "system_prompt.md"), encoding="utf-8") as f:
            self.system = f.read()
        self.cur, self.done_seed = self.load_current()
        self.own_save = False        # the save on disk is a finished run of ours: safe to replace
        self.abandon = args.abandon_existing
        self.finished = 0
        self.bad_streak = self.drift = self.restarts = 0
        self.steps = {}
        self.deadline = time.time() + args.hours * 3600 if args.hours else None
        self.max_runs = args.runs

    # --- files --------------------------------------------------------------
    def load_current(self):
        try:
            with open(self.cur_path, encoding="utf-8") as f:
                d = json.load(f)
            return d.get("run"), d.get("done_seed")
        except (OSError, ValueError):
            return None, None

    def save_current(self):
        tmp = self.cur_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"run": self.cur, "done_seed": self.done_seed}, f)
        for i in range(20):
            try:
                return os.replace(tmp, self.cur_path)
            except PermissionError:      # Windows, if something is reading it
                if i == 19:
                    raise
                time.sleep(0.05)

    def append(self, path, row):
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")

    def trace(self, **row):
        self.append(os.path.join(self.data, "runs", self.cur["id"] + ".jsonl"), {"t": round(time.time(), 1), **row})

    # --- getting a run going ------------------------------------------------
    def out_of_time(self):
        if self.max_runs and self.finished >= self.max_runs:
            return "%d runs played" % self.finished
        if self.deadline and time.time() > self.deadline:
            return "time is up"
        return None

    def check_profile(self, s, at_menu):
        want, have = self.gcfg.get("profile_slot", 0), (s.get("profile") or {}).get("slot")
        if not want or want == have:
            return True
        if not at_menu:
            raise Stop("The game is in a run on profile %s, but the harness is set to profile %s. "
                       "Leave that run (it stays saved) and start again." % (have, want))
        result, _ = self.game.act({"action": "load_profile", "slot": want})
        if result != "ok" and not result.startswith("busy"):
            raise Stop("Can't switch to profile %s: %s" % (want, result))
        time.sleep(2)
        return False

    def attach(self, s):
        """Called when the game isn't in our current run. Returns a stop reason, or None to carry on."""
        menu = s["phase"] == "MAIN_MENU"
        if not self.check_profile(s, menu):
            return None
        seed = s.get("seed")
        if not menu and s["phase"] != "GAME_OVER":
            if self.done_seed and seed == self.done_seed:       # our own finished run
                self.go_menu()
                self.own_save = True
                return None
            if not self.abandon:
                raise Stop("Another run is in progress (seed %s, ante %s). Finish it, or add --abandon-existing "
                           "to throw it away." % (seed, s.get("ante")))
            self.go_menu()
            return None
        if menu and s.get("saved_game") and not self.own_save and not self.abandon:
            if not self.cur and not self.done_seed:
                raise Stop("This profile has a saved run that isn't ours. Finish it, or add --abandon-existing "
                           "to throw it away.")
            return self.open_save()
        if self.cur:                 # our run vanished: the game crashed and lost the save
            self.finish("aborted", s, "run was lost (game restarted without its save)")
        why = self.out_of_time()
        if why:
            return why
        self.new_run()
        return None

    def open_save(self):
        """There is a saved run. Open it to see whether it is ours; leaving again keeps it saved."""
        result, _ = self.game.act({"action": "continue_run"})
        if result.startswith("busy"):
            return None
        if result != "ok":
            raise Stop("Can't open the saved run: " + result)
        s = self.wait_run()
        if self.cur and s["seed"] == self.cur["seed"]:
            say("resumed our run %s (ante %s)" % (s["seed"], s["ante"]))
            return None
        self.go_menu()
        if self.done_seed and s["seed"] == self.done_seed:
            self.own_save = True
            return None
        raise Stop("The saved run on this profile (seed %s) isn't ours. It was left saved. Finish it, or add "
                   "--abandon-existing to throw it away." % s["seed"])

    def go_menu(self):
        for _ in range(5):
            self.game.act({"action": "menu"})
            t0 = time.time()
            while time.time() - t0 < 20:
                if self.game.settled()["phase"] == "MAIN_MENU":
                    return
                time.sleep(0.5)
        raise GameDown("can't get back to the main menu")

    def wait_run(self, limit=60):
        t0 = time.time()
        while time.time() - t0 < limit:
            s = self.game.settled()
            if s.get("seed") and s["phase"] not in ("MAIN_MENU", "GAME_OVER"):
                return s
            time.sleep(0.5)
        raise GameDown("the run didn't start")

    def new_run(self):
        decks = self.run_cfg.get("deck", "red")
        decks = decks if isinstance(decks, list) else [decks]
        seeds = self.run_cfg.get("seeds") or []
        body = {"action": "new_run", "deck": decks[self.finished % len(decks)], "stake": self.run_cfg.get("stake", 1)}
        if seeds:
            body["seed"] = seeds[self.finished % len(seeds)]
        if self.own_save or self.abandon:
            body["force"] = 1
        result, _ = self.game.act(body)
        if result.startswith("busy") or result == "not_main_menu":
            return time.sleep(1)
        if result != "ok":
            raise Stop("Can't start a run (%s): %s" % (body, result))
        s = self.wait_run()
        self.own_save = self.abandon = False
        self.done_seed, self.steps, self.drift = None, {}, 0
        self.cur = {
            "id": time.strftime("%Y%m%d-%H%M%S-") + s["seed"], "seed": s["seed"], "seeded": s["seeded"],
            "deck": s["deck"], "stake": s["stake"], "model": self.llm.model if self.llm else "rule-bot",
            "label": self.args.label or self.run_cfg.get("label", ""), "started": time.time(),
            "decisions": 0, "llm_calls": 0, "invalid": 0, "fallbacks": 0, "prompt_tokens": 0, "completion_tokens": 0,
            "llm_seconds": 0, "best_hand": 0, "jokers_seen": [], "notes": "", "recent": [],
        }
        self.save_current()
        say("--- run %d: %s, stake %s, seed %s" % (self.finished + 1, s["deck"], s["stake"], s["seed"]))

    def finish(self, outcome, s, detail=""):
        c = self.cur
        row = {k: v for k, v in c.items() if k not in ("recent", "started")}
        ante = c.get("ante") or 1
        row.update(outcome=outcome, detail=detail, ended=time.strftime("%Y-%m-%d %H:%M:%S"),
                   minutes=round((time.time() - c["started"]) / 60, 1),
                   ante=ante, round=c.get("round"), blind=c.get("blind", ""),
                   final_jokers=c.get("jokers", []))
        self.append(self.results, row)
        self.done_seed, self.cur = c["seed"], None
        self.save_current()
        if outcome != "aborted" or c["decisions"]:
            self.finished += 1
        say("=== %s at ante %s (%s) after %s min, %d decisions, %d fallbacks %s" % (
            outcome.upper(), ante, row["blind"] or "-", row["minutes"], c["decisions"], c["fallbacks"], detail))

    # --- playing ------------------------------------------------------------
    def track(self, s):
        c = self.cur
        if s.get("ante") and s["phase"] != "GAME_OVER":
            c["ante"], c["round"] = min(s["ante"], s.get("win_ante") or 8), s["round"]
            c["jokers"] = [j.get("name") for j in s["jokers"]]
            for j in s["jokers"]:
                if j.get("key") and j["key"] not in c["jokers_seen"]:
                    c["jokers_seen"].append(j["key"])
        if s.get("blind"):
            c["blind"] = s["blind"]

    def tick(self):
        """One step. Returns a reason when the session is over."""
        s = self.game.settled()
        if not self.cur or s["phase"] == "MAIN_MENU" or s.get("seed") != self.cur["seed"]:
            if self.cur and s["phase"] != "MAIN_MENU" and s.get("seed") and not self.abandon:
                raise Stop("The game is in a different run (seed %s) from ours (%s), so someone else is playing. "
                           "Use --abandon-existing to take over." % (s["seed"], self.cur["seed"]))
            return self.attach(s)
        self.abandon = False
        self.track(s)
        # Order matters: the game sets won=true when the ante 8 boss round ends, even if it was lost.
        if s["phase"] == "GAME_OVER":
            self.finish("loss", s, "scored %s of %s" % (s.get("score"), s.get("target")))
            return None
        if s["overlay"] == "win" or (s.get("won") and not s["overlay"] and s["phase"] in ("SHOP", "BLIND_SELECT")):
            self.finish("win", s)
            self.go_menu()
            self.own_save = True
            return None
        if s["overlay"]:
            self.game.act({"action": "dismiss"})
            time.sleep(0.5)
            return None
        if s["phase"] == "ROUND_EVAL":
            if s.get("won"):
                time.sleep(1)        # the win screen is about to open
                s = self.game.settled()
                if s["overlay"]:
                    return None
            self.game.act({"action": "cash_out"})
            return None
        if s["phase"] not in DECIDE:
            time.sleep(0.5)
            return None
        if self.cur["decisions"] >= self.lim.get("max_decisions_per_run", 1500):
            self.finish("aborted", s, "decision limit reached")
            self.go_menu()
            self.own_save = True
            return None
        self.turn(s)
        return None

    def turn(self, s):
        # Count moves per situation, so a model that shuffles jokers forever can't stall the night.
        key = json.dumps([s.get(k) for k in ("round", "phase", "ante", "hands_left", "discards_left", "blind_on_deck")]
                         + [s.get("pack_name") and (s["pack_name"], s["money"])])
        self.steps[key] = self.steps.get(key, 0) + 1
        forced = self.steps[key] > STEP_LIMIT[s["phase"]]
        if s["phase"] == "BLIND_SELECT" and (self.run_cfg.get("auto_blinds") or (
                s["blind_on_deck"] == "Boss" and not s.get("can_reroll_boss") and not s["consumables"])):
            return self.do(s, {"action": "select_blind"}, "auto")
        if forced:
            self.cur["fallbacks"] += 1
            return self.do(s, bot.decide(s, stuck=True), "step limit")
        if not self.llm:
            return self.do(s, bot.decide(s, stuck=self.steps[key] > 5), "bot")
        self.ask(s)

    def do(self, s, cmd, source, why=""):
        """Send a move. Returns "" when it worked, "moved" when the game changed first, else the game's reason."""
        now = self.game.settled()
        if fingerprint(now) != fingerprint(s):
            self.drift += 1
            if self.drift >= 5:
                raise Stop("The game keeps changing while the harness is thinking. Someone else is playing.")
            return "moved"
        result, after = self.game.act(cmd)
        self.trace(ante=s["ante"], phase=s["phase"], source=source, cmd=cmd, why=why, result=result)
        if result != "ok":
            if result.startswith("busy"):
                time.sleep(1)
                return "moved"
            return result
        self.drift = max(0, self.drift - 0.2)
        self.cur["decisions"] += 1
        self.remember(s, cmd, after or {})
        self.save_current()
        return ""

    def remember(self, s, cmd, after):
        a, c = cmd["action"], self.cur
        what = a
        if a in ("play", "discard"):
            idx = [int(i) for i in cmd["cards"].split(",")]
            cards = [x for x in s["hand"] if x["i"] in idx]
            what = "%s %s" % ("played" if a == "play" else "discarded",
                              " ".join("??" if x.get("facedown") else prompt.code(x) for x in cards))
            if a == "play":
                est = ""
                if not any(x.get("facedown") for x in cards):
                    held = [x for x in s["hand"] if x["i"] not in idx and not x.get("facedown")]
                    name, _, pts = prompt.hands.score(cards, held, s["hand_levels"], prompt.hands.rules(s),
                                                      s.get("blind_key") == "bl_flint")
                    what, est = what + " (%s)" % name, ", %s before jokers" % pts
                got = after.get("score", 0) - s["score"]
                if after.get("round") == s["round"] and got >= 0 and after.get("phase") in (
                        "SELECTING_HAND", "ROUND_EVAL", "GAME_OVER"):
                    if after["score"] or after["phase"] == "SELECTING_HAND":
                        what += " = %s%s" % (got, est)
                        c["best_hand"] = max(c["best_hand"], got)
                if after.get("phase") == "ROUND_EVAL":
                    what += " -> beat %s" % s["blind"]
        else:
            pools = {"buy": [x for x in s["shop"] if x["kind"] == cmd.get("kind")], "pick": s["pack"],
                     "use": s["consumables"], "sell": s[cmd.get("area", "joker") + "s"] if a == "sell" else []}
            hit = next((x for x in pools.get(a, []) if x["i"] == cmd.get("idx")), None)
            if hit:
                what = "%s %s" % ({"buy": "bought", "pick": "picked", "use": "used", "sell": "sold"}[a], hit.get("name"))
        c["recent"] = (c["recent"] + ["ante %s: %s" % (s["ante"], what)])[-self.ctx.get("recent_events", 8):] \
            if self.ctx.get("recent_events", 8) else []
        say("a%s %-14s $%-3s %s" % (s["ante"], s["phase"].lower(), s["money"], what))

    # --- the LLM ------------------------------------------------------------
    def ask(self, s):
        """One decision: a fresh prompt, plus up to max_attempts corrections. Then the bot takes over."""
        c = self.cur
        deck = self.game.deck() if s["phase"] == "SELECTING_HAND" else None
        user = prompt.build(s, self.ctx, c["notes"], c["recent"], deck)
        msgs = [{"role": "system", "content": self.system}, {"role": "user", "content": user}]
        warned = False
        for attempt in range(self.lim.get("max_attempts", 3)):
            try:
                r = self.chat(msgs)
            except LLMBadRequest as e:
                say("LLM refused the request: %s" % e)
                c["invalid"] += 1
                self.trace(phase=s["phase"], source="llm", error=str(e))
                break
            c["llm_calls"] += 1
            for k in ("prompt_tokens", "completion_tokens"):
                c[k] += r[k]
            c["llm_seconds"] = round(c["llm_seconds"] + r["seconds"], 1)
            d, problem = find_action(r["text"]), ""
            if self.ctx.get("log_prompts", True):
                self.trace(phase=s["phase"], source="llm", prompt=user if not attempt else msgs[-1]["content"],
                           reply=r["text"], reasoning=r["reasoning"], seconds=r["seconds"],
                           prompt_tokens=r["prompt_tokens"], completion_tokens=r["completion_tokens"])
            if d is None:
                problem = ("Your reply was cut off before the JSON. Think less and answer with only the JSON object."
                           if r["cut"] else 'No JSON object with an "action" found. End your reply with one.')
            else:
                try:
                    cmd = prompt.to_command(d, s)
                except ValueError as e:
                    problem = "Invalid move: %s." % e
                if not problem:
                    if cmd["action"] == "play" and s.get("blind_key") in CHECK_FIRST and not warned:
                        problem = self.blocked(cmd)
                        warned = bool(problem)
                    if not problem:
                        res = self.do(s, cmd, "llm", str(d.get("why", ""))[:200])
                        if res == "moved":
                            return
                        if not res:
                            self.bad_streak = 0
                            if isinstance(d.get("note"), str):
                                c["notes"] = d["note"].strip()[:self.ctx.get("notes_max_chars", 600)]
                                self.save_current()
                            return
                        problem = "The game refused that: %s. Nothing changed." % prompt.explain(res)
            c["invalid"] += 1
            say("   retry: " + problem[:150])
            msgs = msgs[:2] + [{"role": "assistant", "content": visible(r["text"])[-600:] or "(empty)"},
                               {"role": "user", "content": problem + " Give one JSON move for the same state."}]
        c["fallbacks"] += 1
        self.bad_streak += 1
        limit = self.lim.get("max_fallbacks_in_a_row", 10)
        if self.bad_streak >= limit:
            raise Stop("The model failed %d decisions in a row, so the results would be meaningless. "
                       "Look at the end of data/runs/%s.jsonl." % (limit, c["id"]))
        if self.do(s, bot.decide(s), "fallback") not in ("", "moved"):
            self.do(s, bot.decide(s, stuck=True), "fallback")

    def blocked(self, cmd):
        """Let the game itself say whether the boss would zero this hand."""
        result, st = self.game.act({"action": "select", "cards": cmd["cards"]})
        sel = (st or {}).get("selected") or {}
        if result == "ok" and sel.get("blocked_by_blind"):
            return "The boss blind would make that %s score 0. Pick another hand, or repeat it if you mean it." % sel["hand"]
        return ""

    def chat(self, msgs):
        t0, wait = time.time(), 5
        while True:
            try:
                return self.llm.chat(msgs)
            except LLMDown as e:
                if time.time() - t0 > self.lim.get("llm_down_max_min", 60) * 60:
                    raise Stop("The LLM server has been down too long: %s" % e)
                say("LLM not answering (%s), retrying in %ds" % (e, wait))
                time.sleep(wait)
                wait = min(wait * 2, 60)

    # --- session ------------------------------------------------------------
    def wait_for_game(self, why):
        say("game not answering (%s), waiting" % why)
        cmd, t0, last = self.gcfg.get("restart_cmd") or [], time.time(), time.time()
        time.sleep(3)
        while not self.game.responding():
            if time.time() - t0 > self.lim.get("game_down_max_min", 30) * 60:
                raise Stop("The game has been down too long.")
            if cmd and self.restarts < 10 and time.time() - last > self.gcfg.get("restart_after_s", 90):
                self.restarts += 1
                last = time.time()
                say("restarting the game (%d)" % self.restarts)
                try:
                    subprocess.Popen(cmd)
                except OSError as e:
                    raise Stop("restart_cmd failed: %s" % e)
            time.sleep(5)

    def main(self):
        if self.llm:
            say("model: %s" % self.llm.pick_model())
        down = 0
        while True:
            try:
                why = self.tick()
                down = 0
                if why:
                    return why
            except GameDown as e:
                down += 1
                if down > 20:
                    raise Stop("The game answers but nothing works: %s" % e)
                self.wait_for_game(e)


def check(h):
    s = h.game.state()
    p = s.get("profile") or {}
    print("GAME  ok: phase %s, profile %s (%s), bridge %s" % (s["phase"], p.get("slot"), p.get("name"), s.get("bridge")))
    want = h.gcfg.get("profile_slot", 0)
    if want and want != p.get("slot"):
        print("      note: the harness is set to profile %s" % want)
    if s["phase"] in DECIDE:
        s = h.game.settled()
        user = prompt.build(s, h.ctx, "", [], h.game.deck() if s["phase"] == "SELECTING_HAND" else None)
        print("\n----- current prompt (about %d tokens, plus %d system) -----\n%s\n-----\n" % (
            len(user) // 4, len(h.system) // 4, user))
    else:
        user = 'Connection test. The only legal move is {"action":"select_blind"}. Reply with it.'
    if h.llm:
        print("LLM   model: " + h.llm.pick_model())
        r = h.llm.chat([{"role": "system", "content": h.system}, {"role": "user", "content": user}])
        print("      %.1fs, %d prompt + %d completion tokens%s" % (
            r["seconds"], r["prompt_tokens"], r["completion_tokens"], ", CUT OFF: raise llm.max_tokens" if r["cut"] else ""))
        print("      move: %s   (not sent to the game)" % json.dumps(find_action(r["text"])))
        if not find_action(r["text"]):
            print("      raw reply: " + r["text"][-500:])


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["check", "run", "report"])
    ap.add_argument("--config", default=os.path.join(HERE, "config.toml"))
    ap.add_argument("--hours", type=float, help="start no new run after this long (the current one is finished)")
    ap.add_argument("--runs", type=int, help="stop after this many runs")
    ap.add_argument("--label", default="", help="tag for the report, e.g. the prompt version")
    ap.add_argument("--bot", action="store_true", help="use the rule bot, no LLM")
    ap.add_argument("--abandon-existing", action="store_true",
                    help="throw away a run already in progress on the harness profile (once, at the start)")
    args = ap.parse_args()
    with open(args.config, "rb") as f:
        cfg = tomllib.load(f)
    data = os.path.join(HERE, cfg.get("data_dir", "data"))
    if args.command == "report":
        return print(report(os.path.join(data, "results.jsonl")))
    code = 0
    h = None
    started = time.time()
    try:
        h = Harness(cfg, args, data)
        if args.command == "check":
            return check(h)
        say("done: " + h.main())
    except KeyboardInterrupt:
        say("stopped by you; the current run is saved and will resume next time")
    except (Stop, GameDown, LLMDown, LLMBadRequest) as e:
        say("STOPPED: %s" % e)
        code = 1
    if args.command == "run" and h and h.finished:
        print("\nThis session\n" + report(h.results, started))
    sys.exit(code)


if __name__ == "__main__":
    main()
