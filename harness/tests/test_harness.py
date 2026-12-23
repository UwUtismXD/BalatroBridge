# /// script
# requires-python = ">=3.11"
# ///
"""uv run tests/test_harness.py   (needs neither the game nor an LLM)"""
import json
import os
import re
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

import mocks
import hands
import harness
import prompt
from game import Stop
from llm import find_action
from report import report

os.environ["BALATRO_TOKEN"] = "test"
os.environ.pop("BALATRO_URL", None)
REAL_SLEEP = time.sleep


def smart(msgs, n):
    """A model that follows the prompt: takes the top BEST PLAY, buys the first joker."""
    u = msgs[1]["content"]
    if '"play"' in u:
        cards = re.search(r"cards (\[[^\]]*\])", u).group(1)
        return '<think>{"action":"discard"}</think>Sure.\n```json\n{"action":"play","cards":%s,"note":"n%d"}\n```' % (cards, n)
    if '"shop_next"' in u:
        room = int(re.search(r"jokers (\d)/", u).group(1)) < 5
        return '{"action":"buy","kind":"card","idx":1}' if "Joker $2" in u and room else '{"action":"shop_next"}'
    return '{"action":"skip_booster"}' if "skip_booster" in u else '{"action":"select_blind"}'


class Case(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        p = mock.patch("time.sleep", lambda s: REAL_SLEEP(min(s, .002)))
        p.start()
        self.addCleanup(p.stop)
        mock.patch.object(harness, "say", lambda m: self.lines.append(m)).start()
        self.addCleanup(mock.patch.stopall)
        self.lines = []

    def make(self, g, reply=smart, runs=1, bot=False, abandon=False, seeds=(), **limits):
        url, self.seen = mocks.serve_llm(reply)
        cfg = {"game": {"url": mocks.serve_game(g), "profile_slot": 2}, "llm": {"base_url": url},
               "run": {"seeds": list(seeds)}, "limits": limits}
        args = types.SimpleNamespace(bot=bot, abandon_existing=abandon, hours=None, runs=runs, label="")
        return harness.Harness(cfg, args, self.dir)

    def rows(self):
        with open(os.path.join(self.dir, "results.jsonl")) as f:
            return [json.loads(x) for x in f]

    def test_wins_and_chains_runs(self):
        g = mocks.MockGame(power=20)
        self.make(g, runs=3).main()
        self.assertEqual([r["outcome"] for r in self.rows()], ["win"] * 3)
        self.assertEqual(sum(r["fallbacks"] + r["invalid"] for r in self.rows()), 0)
        self.assertEqual(self.rows()[0]["ante"], 2)
        self.assertIn("3 wins, 0 losses", report(os.path.join(self.dir, "results.jsonl")))

    def test_lost_final_boss_is_a_loss(self):
        g = mocks.MockGame(power=20, win_ante=1)
        orig = g.act

        def act(b):
            if g.run and g.run["stage"] == 2:
                g.power = 0
            return orig(b)
        g.act = act
        self.make(g).main()
        self.assertTrue(g.run["won"])
        self.assertEqual(self.rows()[0]["outcome"], "loss")

    def test_context_stays_flat(self):
        self.make(mocks.MockGame(power=20), runs=2).main()
        self.assertTrue(all(len(b["messages"]) == 2 for b in self.seen))
        self.assertLess(max(len(b["messages"][1]["content"]) for b in self.seen), 6000)
        self.assertIn("NOTES (yours): n", self.seen[30]["messages"][1]["content"])

    def test_bad_replies_fall_back_then_stop(self):
        with self.assertRaisesRegex(Stop, "in a row"):
            self.make(mocks.MockGame(), lambda m, n: "I like turtles").main()

    def test_correction_is_used(self):
        self.make(mocks.MockGame(power=20), lambda m, n: smart(m, n) if len(m) > 2 else '{"action":"play","cards":[99]}').main()
        r = self.rows()[0]
        self.assertEqual((r["outcome"], r["fallbacks"]), ("win", 0))
        self.assertGreater(r["invalid"], 5)

    def test_stalling_model_is_moved_on(self):
        def stall(m, n):
            return '{"action":"reroll"}' if '"shop_next"' in m[1]["content"] else smart(m, n)
        self.make(mocks.MockGame(power=20), stall).main()
        self.assertEqual(self.rows()[0]["outcome"], "win")
        self.assertGreater(self.rows()[0]["fallbacks"], 0)

    def test_llm_outage_is_waited_out(self):
        self.make(mocks.MockGame(power=20), lambda m, n: 503 if 5 < n < 12 else smart(m, n)).main()
        self.assertEqual((self.rows()[0]["outcome"], self.rows()[0]["fallbacks"]), ("win", 0))

    def test_foreign_runs_are_left_alone(self):
        g = mocks.MockGame()
        g.start()
        with self.assertRaisesRegex(Stop, "in progress"):
            self.make(g).main()
        g.act({"action": "menu"})
        g.log.clear()
        with self.assertRaisesRegex(Stop, "isn't ours"):
            self.make(g).main()
        self.assertEqual(g.log, [])
        self.make(g, abandon=True).main()
        self.assertEqual(len(self.rows()), 1)

    def test_wrong_profile(self):
        g = mocks.MockGame(power=20)
        g.profile = 1
        g.start()
        with self.assertRaisesRegex(Stop, "profile 1"):
            self.make(g, abandon=True).main()
        g.save, g.phase = None, "MAIN_MENU"
        self.make(g).main()
        self.assertEqual(g.profile, 2)

    def test_crash_resumes_same_run(self):
        g = mocks.MockGame(power=20)
        orig, n = g.act, [0]

        def act(b):
            n[0] += 1
            if n[0] == 12:
                g.phase, g.overlay = "MAIN_MENU", ""      # died and came back
            return orig(b)
        g.act = act
        self.make(g).main()
        self.assertEqual([r["outcome"] for r in self.rows()], ["win"])
        self.assertEqual(g.seedn, 1)

    def test_restarted_harness_resumes(self):
        g = mocks.MockGame(power=20)

        def quit_later(m, n):
            if n == 10:
                raise_in[0] = True
            return smart(m, n)
        raise_in = [False]
        h = self.make(g, quit_later)
        while not raise_in[0]:
            h.tick()
        self.make(g).main()
        self.assertEqual((len(self.rows()), g.seedn), (1, 1))

    def test_other_player_stops_us(self):
        g = mocks.MockGame()

        def meddle(m, n):
            if n == 4:
                g.start("INTRUDER")
            return smart(m, n)
        with self.assertRaisesRegex(Stop, "someone else"):
            self.make(g, meddle).main()

    def test_psychic_is_prechecked(self):
        g = mocks.MockGame(power=20, win_ante=1, boss="bl_psychic")

        def one_card(m, n):
            u = m[1]["content"]
            return '{"action":"play","cards":[1]}' if '"play"' in u and len(m) == 2 else smart(m, n)
        self.make(g, one_card).main()
        self.assertTrue(any("score 0" in m["content"] for b in self.seen for m in b["messages"][2:]))

    def test_seeds_and_bot(self):
        g = mocks.MockGame(power=20)
        self.make(g, bot=True, runs=3, seeds=["AAAA", "BBBB"]).main()
        self.assertEqual([r["seed"] for r in self.rows()], ["AAAA", "BBBB", "AAAA"])
        self.assertEqual(self.seen, [])

    def test_parsing(self):
        self.assertEqual(find_action('x {"a":1} {"action":"play","cards":[1]} {oops')["action"], "play")
        self.assertIsNone(find_action('<think>{"action":"play"}'))
        hand = [dict(i=1, value="King", suit="Spades"), dict(i=2, value="10", suit="Hearts")]
        s = dict(phase="SELECTING_HAND", hand=hand)
        self.assertEqual(prompt.to_command({"action": "play", "cards": ["10H", 1]}, s)["cards"], "2,1")
        with self.assertRaises(ValueError):
            prompt.to_command({"action": "shop_next"}, s)

    def test_prompt_budget(self):
        g = mocks.MockGame()
        g.start()
        g.act({"action": "select_blind"})
        big = prompt.build(g.state(), {}, "note", ["x" * 50] * 8)
        small = prompt.build(g.state(), {"max_prompt_tokens": 100}, "note", ["x" * 50] * 8)
        self.assertLess(len(small), len(big))
        self.assertIn("HAND:", small)
        self.assertIn("ACTIONS", small)


if __name__ == "__main__":
    unittest.main()
