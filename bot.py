#!/usr/bin/env python3
# /// script
# requires-python = ">=3.9"
# ///
"""Balatro bot: plays by calculation, no AI model involved.

    uv run bot.py                     carry on the current or saved run, else start a Red Deck run
    uv run bot.py --new --deck black  start fresh (throws away a saved run)
    uv run bot.py --new --runs 10     play 10 runs in a row
    uv run bot.py --stats             results so far, and jokers it scores wrongly

Balatro must be running with the BalatroBridge mod. The server isn't needed, but
don't let another agent play at the same time: the bot stops if it sees one.
It plays one run, then stops on the win or game over screen. Ctrl+C is safe.

Options: --stake N, --seed ABC, --endless (carry on after winning), --quiet
Logs:    bot_log.jsonl next to this file (every hand and run)
"""
import argparse
import collections
import itertools
import json
import math
import os
import random
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
DIR = os.environ.get("BALATRO_BOT_DIR") or HERE
LOG = os.path.join(HERE, "bot_log.jsonl")

# ---------------------------------------------------------------------------
# game data
# ---------------------------------------------------------------------------

RANKS = {str(n): n for n in range(2, 11)}
RANKS.update({"Jack": 11, "Queen": 12, "King": 13, "Ace": 14})

# hand -> (chips, mult, chips per level, mult per level), best hand first
HANDS = collections.OrderedDict([
    ("Flush Five", (160, 16, 50, 3)), ("Flush House", (140, 14, 40, 4)), ("Five of a Kind", (120, 12, 35, 3)),
    ("Straight Flush", (100, 8, 40, 4)), ("Four of a Kind", (60, 7, 30, 3)), ("Full House", (40, 4, 25, 2)),
    ("Flush", (35, 4, 15, 2)), ("Straight", (30, 4, 30, 3)), ("Three of a Kind", (30, 3, 20, 2)),
    ("Two Pair", (20, 2, 20, 1)), ("Pair", (10, 2, 15, 1)), ("High Card", (5, 1, 10, 1)),
])
PLANETS = {"c_mercury": "Pair", "c_venus": "Three of a Kind", "c_earth": "Full House", "c_mars": "Four of a Kind",
           "c_jupiter": "Flush", "c_saturn": "Straight", "c_uranus": "Two Pair", "c_neptune": "Straight Flush",
           "c_pluto": "High Card", "c_planet_x": "Five of a Kind", "c_ceres": "Flush House", "c_eris": "Flush Five"}
ANTE_CHIPS = [100, 300, 800, 2000, 5000, 11000, 20000, 35000, 50000]
UNCOMMON = set("""stencil four_fingers mime ceremonial marble loyalty_card dusk fibonacci steel_joker hack pareidolia space
burglar blackboard sixth_sense constellation hiker card_sharp madness seance vampire shortcut hologram cloud_9 rocket
midas_mask luchador gift turtle_bean erosion to_the_moon stone lucky_cat bull diet_cola trading flash trousers ramen
selzer castle mr_bones acrobat sock_and_buskin troubadour certificate smeared throwback rough_gem bloodstone arrowhead
onyx_agate glass ring_master flower_pot merry_andy oops idol seeing_double matador satellite cartomancer astronomer
bootstraps""".split())
UNCOMMON |= {"aijokers_gemini", "aijokers_qwen", "aijokers_deepseek", "aijokers_kimi"}
AI = ["claude", "gpt", "gemini", "grok", "llama", "qwen", "deepseek", "mistral", "minimax", "kimi"]

TYPE_MULT = {"jolly": ("Pair", 8), "zany": ("Three of a Kind", 12), "mad": ("Two Pair", 10),
             "crazy": ("Straight", 12), "droll": ("Flush", 10)}
TYPE_CHIPS = {"sly": ("Pair", 50), "wily": ("Three of a Kind", 100), "clever": ("Two Pair", 80),
              "devious": ("Straight", 100), "crafty": ("Flush", 80)}
TYPE_X = {"duo": ("Pair", 2), "trio": ("Three of a Kind", 3), "family": ("Four of a Kind", 4),
          "order": ("Straight", 3), "tribe": ("Flush", 2)}
SUIT_MULT = {"greedy_joker": ("Diamonds", 3), "lusty_joker": ("Hearts", 3), "wrathful_joker": ("Spades", 3),
             "gluttenous_joker": ("Clubs", 3), "onyx_agate": ("Clubs", 7)}
# Jokers whose number the game prints as "(Currently ...)": what the number is, and its starting value
CURRENT = {"ceremonial": ("m", 0), "red_card": ("m", 0), "fortune_teller": ("m", 0), "flash": ("m", 0),
           "swashbuckler": ("m", 1), "erosion": ("m", 0), "green_joker": ("m", 0), "ride_the_bus": ("m", 0),
           "trousers": ("m", 0), "supernova": ("m", 0), "popcorn": ("m", 20),
           "runner": ("c", 0), "square": ("c", 0), "ice_cream": ("c", 100), "castle": ("c", 0), "stone": ("c", 0),
           "wee": ("c", 0), "blue_joker": ("c", 0), "steel_joker": ("x", 1), "constellation": ("x", 1),
           "madness": ("x", 1), "vampire": ("x", 1), "hologram": ("x", 1), "obelisk": ("x", 1), "lucky_cat": ("x", 1),
           "campfire": ("x", 1), "throwback": ("x", 1), "hit_the_road": ("x", 1), "glass": ("x", 1),
           "caino": ("x", 1), "yorick": ("x", 1), "ramen": ("x", 2)}
# Expected growth per round, used to judge scaling jokers by what they'll become
GROWTH = {"green_joker": 2.5, "ride_the_bus": 1.5, "red_card": 1, "flash": 1, "fortune_teller": 0.7, "trousers": 2.5,
          "supernova": 0.7, "ceremonial": 2, "swashbuckler": 1.5, "runner": 9, "square": 3, "castle": 9, "wee": 8,
          "constellation": 0.09, "hologram": 0.08, "madness": 0.25, "vampire": 0.05, "lucky_cat": 0.05, "campfire": 0.2,
          "yorick": 0.12, "caino": 0.1, "glass": 0.03, "obelisk": 0.02, "popcorn": -4, "ice_cream": -12, "ramen": -0.06}
# Things a joker does besides score, in the same units as the scoring gain (log of score)
SIDE = {"golden": .13, "to_the_moon": .08, "rocket": .13, "egg": .04, "cloud_9": .1, "satellite": .07, "business": .05,
        "mail": .06, "faceless": .04, "rough_gem": .04, "reserved_parking": .04, "todo_list": .05, "delayed_grat": .02,
        "gift": .03, "trading": .04, "matador": .02, "burglar": .1, "space": .12, "burnt": .18, "riff_raff": .08,
        "cartomancer": .06, "astronomer": .05, "certificate": .04, "dna": .1, "drunkard": .08, "merry_andy": .08,
        "juggler": .12, "turtle_bean": .15, "troubadour": .08, "mr_bones": .1, "invisible": .06, "chicot": .3,
        "perkeo": .2, "luchador": .05, "oops": .02, "hallucination": .04, "vagabond": .04, "chaos": .05, "hiker": .08,
        "credit_card": .01, "diet_cola": .03, "midas_mask": .03, "ring_master": 0, "seance": 0, "sixth_sense": .02,
        "superposition": .02, "stuntman": -.12, "obelisk": -.05, "madness": -.25, "marble": -.04, "8_ball": .03, "ticket": .01,
        "aijokers_llama": .35, "aijokers_qwen": .9, "aijokers_deepseek": .4, "aijokers_grok": .1, "aijokers_kimi": .1}
MONEY_JOKERS = set("golden to_the_moon rocket egg cloud_9 satellite business mail faceless rough_gem todo_list gift "
                   "trading reserved_parking aijokers_deepseek aijokers_llama aijokers_qwen".split())
VOUCHERS = {"v_aijokers_api_key": .6, "v_antimatter": .45, "v_grabber": .28, "v_nacho_tong": .28, "v_paint_brush": .2,
            "v_palette": .2, "v_overstock_norm": .16, "v_overstock_plus": .14, "v_wasteful": .12, "v_recyclomancy": .1,
            "v_telescope": .16, "v_observatory": .12, "v_clearance_sale": .14, "v_liquidation": .16, "v_hieroglyph": .2,
            "v_petroglyph": .16, "v_reroll_surplus": .1, "v_reroll_glut": .1, "v_seed_money": .06, "v_money_tree": .06,
            "v_planet_merchant": .07, "v_planet_tycoon": .06, "v_hone": .06, "v_glow_up": .08, "v_crystal_ball": .05,
            "v_tarot_merchant": .03, "v_blank": .01, "v_directors_cut": .02}


# Strategy knobs, tuned by simulating a few hundred runs
TUNE = {"price": 1.0, "ahead": 1.0, "reserve": 25, "rerolls": 4, "horizon": 3, "xlate": 0.0, "planet": 2.2, "celestial": .2}
if os.environ.get("BOT_TUNE"):
    TUNE.update(json.loads(os.environ["BOT_TUNE"]))


# ---------------------------------------------------------------------------
# cards and poker hands
# ---------------------------------------------------------------------------

class Card:
    __slots__ = ("i", "rank", "suit", "chips", "enh", "ed", "seal", "debuff", "forced", "known", "natural")

    def __init__(self, d):
        self.i = d.get("i", 0)
        self.known = not d.get("facedown") and d.get("value") in RANKS
        self.enh = (d.get("enh") or "c_base").replace("m_", "", 1)
        self.rank = 0 if self.enh == "stone" or not self.known else RANKS[d["value"]]
        self.natural = RANKS.get(d.get("value"), 0)
        self.suit = d.get("suit")
        self.chips = (50 if self.enh == "stone" else d.get("nominal") or 0) + (d.get("bonus_chips") or 0)
        if self.enh == "bonus":
            self.chips += 30
        self.ed = d.get("edition") or ""
        self.seal = d.get("seal") or ""
        self.debuff = bool(d.get("debuff"))
        self.forced = bool(d.get("sel"))

    def worth(self):
        """Rough value of owning this card: used to choose targets and what to throw away."""
        v = self.natural + (4 if self.enh != "c_base" else 0) + (4 if self.ed else 0) + (3 if self.seal else 0)
        return -5 if self.debuff else v


def analyse(cards, four=False, short=False, smear=False):
    """-> (hand name, scoring cards in played order, set of hands contained)"""
    ranked = [c for c in cards if c.rank]
    groups = collections.defaultdict(list)
    for c in ranked:
        groups[c.rank].append(c)
    by_size = sorted(groups.values(), key=lambda g: (-len(g), -g[0].rank))
    need = 4 if four else 5
    has = {"High Card"}

    flush = []
    if len(ranked) >= need:
        for s in ("Spades", "Hearts", "Clubs", "Diamonds"):
            f = [c for c in ranked if (c.enh == "wild" and not c.debuff) or same_suit(c.suit, s, smear)]
            if len(f) >= need:
                flush = f
                break

    straight = []
    if len(groups) >= need:
        ids = set(groups)
        if 14 in ids:
            ids.add(1)
        run, last = [], None
        for r in range(1, 15):
            if r not in ids:
                continue
            run = run + [r] if last is not None and r - last <= (2 if short else 1) else [r]
            last = r
            if len(run) >= need:
                straight = list(run)
        if straight:
            rs = {14 if r == 1 else r for r in straight}
            straight = [c for c in ranked if c.rank in rs]

    size = [len(g) for g in by_size] + [0, 0]
    if size[0] >= 2: has.add("Pair")
    if size[0] >= 2 and size[1] >= 2: has.add("Two Pair")
    if size[0] >= 3: has.add("Three of a Kind")
    if size[0] >= 4: has.add("Four of a Kind")
    if size[0] >= 3 and size[1] >= 2: has.add("Full House")
    if size[0] >= 5: has.add("Five of a Kind")
    if flush: has.add("Flush")
    if straight: has.add("Straight")
    if flush and straight: has.add("Straight Flush")
    if flush and "Full House" in has: has.add("Flush House")
    if flush and "Five of a Kind" in has: has.add("Flush Five")

    name = next(h for h in HANDS if h in has)
    if name in ("Flush Five", "Flush House", "Five of a Kind", "Full House"):
        pick = set(map(id, ranked))
    elif name == "Straight Flush":
        pick = set(map(id, flush)) | set(map(id, straight))
    elif name == "Four of a Kind":
        pick = set(map(id, by_size[0]))
    elif name == "Flush":
        pick = set(map(id, flush))
    elif name == "Straight":
        pick = set(map(id, straight))
    elif name in ("Three of a Kind", "Pair"):
        pick = set(map(id, by_size[0]))
    elif name == "Two Pair":
        pick = set(map(id, by_size[0])) | set(map(id, by_size[1]))
    else:
        pick = {id(max(ranked, key=lambda c: c.rank))} if ranked else set()
    return name, [c for c in cards if id(c) in pick or c.enh == "stone"], has


def same_suit(a, b, smear):
    if a == b:
        return True
    return smear and (a in ("Hearts", "Diamonds")) == (b in ("Hearts", "Diamonds"))


# ---------------------------------------------------------------------------
# jokers
# ---------------------------------------------------------------------------

NUM = r"([\d,]+(?:\.\d+)?)"


def to_num(s):
    return float(s.replace(",", ""))


class Joker:
    def __init__(self, d):
        self.i = d.get("i", 0)
        self.name = d.get("name", "?")
        self.key = (d.get("key") or "").replace("j_", "", 1)
        self.desc = d.get("desc") or ""
        self.ed = d.get("edition") or ""
        self.debuff = bool(d.get("debuff"))
        self.sell = d.get("sell") or 0
        self.cost = d.get("cost") or 0
        self.stickers = d.get("stickers") or []
        self.eternal = "eternal" in self.stickers
        # Selling a Negative joker never frees a slot (its slot goes with it), so never do it.
        self.keep = self.eternal or self.ed == "negative"
        self.pinned = "pinned" in self.stickers
        self.val = self._current()

    def _current(self):
        if self.key not in CURRENT:
            return 0
        kind, default = CURRENT[self.key]
        text = self.desc.split("Currently", 1)[-1]
        m = re.search((r"X\s*" if kind == "x" else r"\+\s*") + NUM, text)
        return to_num(m.group(1)) if m else default

    def aged(self, rounds):
        """The same joker after a few more rounds of scaling."""
        g = GROWTH.get(self.key)
        if not g:
            return self
        j = object.__new__(Joker)
        j.__dict__.update(self.__dict__)
        j.val = max(1 if CURRENT[self.key][0] == "x" else 0, self.val + g * rounds)
        return j


RANDOM = {"misprint", "bloodstone", "space", "aijokers_gpt"}
SCORED = (set(TYPE_MULT) | set(TYPE_CHIPS) | set(TYPE_X) | set(SUIT_MULT) | set(CURRENT) | set("""joker half stencil
banner mystic_summit loyalty_card misprint raised_fist fibonacci scary_face abstract gros_michel even_steven odd_todd
scholar blackboard cavendish card_sharp baron photograph baseball bull ancient walkie_talkie smiley acrobat bloodstone
arrowhead flower_pot idol seeing_double stuntman shoot_the_moon drivers_license bootstraps triboulet hack dusk selzer
sock_and_buskin hanging_chad mime four_fingers shortcut smeared splash pareidolia blueprint brainstorm
aijokers_claude aijokers_gpt aijokers_gemini aijokers_grok aijokers_mistral aijokers_minimax""".split()))


class Table:
    """Everything outside the cards that affects a score."""

    def __init__(self, levels, hands_left=4, discards_left=3, money=0, slots=5, blind="", played=(), hands_played=0,
                 plasma=False, full_deck=()):
        self.levels, self.hands_left, self.discards_left = levels, hands_left, discards_left
        self.money, self.slots, self.blind = money, slots, blind
        self.played, self.plasma = set(played), plasma

    def but(self, **kw):
        t = object.__new__(Table)
        t.__dict__.update(self.__dict__)
        t.__dict__.update(kw)
        return t


class Engine:
    """Scores hands for one fixed set of jokers. lucky=False assumes every random effect fails."""

    def __init__(self, jokers, table, lucky=True):
        self.t, self.lucky = table, lucky
        self.count = len(jokers)
        active = [j for j in jokers if not j.debuff]
        keys = {j.key for j in active}
        self.four, self.short, self.smear = "four_fingers" in keys, "shortcut" in keys, "smeared" in keys
        self.splash, self.pareidolia = "splash" in keys, "pareidolia" in keys
        self.random = bool(keys & RANDOM)
        self.uncommon = sum(1 for j in active if j.key in UNCOMMON)
        self.stencils = sum(1 for j in active if j.key == "stencil")
        self.per_card, self.retrig, self.per_held, self.main = [], [], [], []
        self.mimes = 0
        for pos, j in enumerate(jokers):
            if j.debuff:
                continue
            src, seen = j, 0
            at = pos
            while src and src.key in ("blueprint", "brainstorm") and seen < 6:
                at = at + 1 if src.key == "blueprint" else 0
                src = jokers[at] if at < len(jokers) and jokers[at] is not src else None
                seen += 1
            if src and src.key in ("blueprint", "brainstorm") or (src and src.debuff):
                src = None
            if j.ed == "foil": self.main.append(lambda h: (50, 0, 1))
            elif j.ed == "holo": self.main.append(lambda h: (0, 10, 1))
            if src:
                self._add(src)
            if j.ed == "polychrome": self.main.append(lambda h: (0, 0, 1.5))

    # -- helpers used by the rules below --
    def suit(self, c, s):
        if c.debuff or c.enh == "stone":
            return False
        return c.enh == "wild" or same_suit(c.suit, s, self.smear)

    def face(self, c):
        return not c.debuff and (self.pareidolia or c.rank in (11, 12, 13))

    def _add(self, j):
        k, v, t, main, card, held = j.key, j.val, self.t, self.main, self.per_card, self.per_held
        lucky = self.lucky
        if k in TYPE_MULT:
            n, a = TYPE_MULT[k]; main.append(lambda h: (0, a if n in h.has else 0, 1))
        elif k in TYPE_CHIPS:
            n, a = TYPE_CHIPS[k]; main.append(lambda h: (a if n in h.has else 0, 0, 1))
        elif k in TYPE_X:
            n, a = TYPE_X[k]; main.append(lambda h: (0, 0, a if n in h.has else 1))
        elif k in SUIT_MULT:
            s, a = SUIT_MULT[k]; card.append(lambda c, h: (0, a, 1) if self.suit(c, s) else None)
        # numbers printed on the joker, some of which tick up just before this hand scores
        elif k == "green_joker": main.append(lambda h: (0, v + 1, 1))
        elif k == "supernova": main.append(lambda h: (0, t.levels.get(h.name, {}).get("played", 0) + 1, 1))
        elif k == "ride_the_bus": main.append(lambda h: (0, 0 if any(self.face(c) for c in h.scoring) else v + 1, 1))
        elif k == "trousers": main.append(lambda h: (0, v + (2 if "Two Pair" in h.has else 0), 1))
        elif k == "runner": main.append(lambda h: (v + (15 if "Straight" in h.has else 0), 0, 1))
        elif k == "square": main.append(lambda h: (v + (4 if len(h.cards) == 4 else 0), 0, 1))
        elif k == "wee": main.append(lambda h: (v + 8 * h.twos, 0, 1))
        elif k == "obelisk": main.append(lambda h: (0, 0, v))
        elif k in CURRENT:
            kind = CURRENT[k][0]
            fixed = (v, 0, 1) if kind == "c" else (0, v, 1) if kind == "m" else (0, 0, v)
            main.append(lambda h: fixed)
        elif k == "joker": main.append(lambda h: (0, 4, 1))
        elif k == "half": main.append(lambda h: (0, 20 if len(h.cards) <= 3 else 0, 1))
        elif k == "stencil": main.append(lambda h: (0, 0, max(1, t.slots - self.count + self.stencils)))
        elif k == "banner": main.append(lambda h: (30 * t.discards_left, 0, 1))
        elif k == "mystic_summit": main.append(lambda h: (0, 15 if t.discards_left == 0 else 0, 1))
        elif k == "loyalty_card":
            on = "Active" in j.desc; main.append(lambda h: (0, 0, 4 if on else 1))
        elif k == "misprint": main.append(lambda h: (0, 11.5 if lucky else 0, 1))
        elif k == "abstract": main.append(lambda h: (0, 3 * self.count, 1))
        elif k == "gros_michel": main.append(lambda h: (0, 15, 1))
        elif k == "cavendish": main.append(lambda h: (0, 0, 3))
        elif k == "stuntman": main.append(lambda h: (250, 0, 1))
        elif k == "card_sharp": main.append(lambda h: (0, 0, 3 if h.name in t.played else 1))
        elif k == "acrobat": main.append(lambda h: (0, 0, 3 if t.hands_left <= 1 else 1))
        elif k == "blackboard":
            main.append(lambda h: (0, 0, 3 if all(c.enh == "wild" or same_suit(c.suit, "Spades", self.smear)
                                                  or same_suit(c.suit, "Clubs", self.smear) for c in h.held) else 1))
        elif k == "flower_pot":
            main.append(lambda h: (0, 0, 3 if self.all_suits(h.scoring) else 1))
        elif k == "seeing_double":
            main.append(lambda h: (0, 0, 2 if any(self.suit(c, "Clubs") for c in h.scoring) and any(
                self.suit(c, s) for c in h.scoring for s in ("Spades", "Hearts", "Diamonds")
                if c.suit != "Clubs" or c.enh == "wild") else 1))
        elif k == "drivers_license":
            m = re.search(r"Currently " + NUM, j.desc); on = bool(m) and to_num(m.group(1)) >= 16
            main.append(lambda h: (0, 0, 3 if on else 1))
        elif k == "baseball": main.append(lambda h: (0, 0, 1.5 ** self.uncommon))
        elif k == "bull": main.append(lambda h: (2 * max(0, t.money), 0, 1))
        elif k == "bootstraps": main.append(lambda h: (0, 2 * (max(0, t.money) // 5), 1))
        # per scoring card
        elif k == "fibonacci": card.append(lambda c, h: (0, 8, 1) if c.rank in (2, 3, 5, 8, 14) else None)
        elif k == "even_steven": card.append(lambda c, h: (0, 4, 1) if c.rank in (2, 4, 6, 8, 10) else None)
        elif k == "odd_todd": card.append(lambda c, h: (31, 0, 1) if c.rank in (3, 5, 7, 9, 14) else None)
        elif k == "scholar": card.append(lambda c, h: (20, 4, 1) if c.rank == 14 else None)
        elif k == "walkie_talkie": card.append(lambda c, h: (10, 4, 1) if c.rank in (4, 10) else None)
        elif k == "scary_face": card.append(lambda c, h: (30, 0, 1) if self.face(c) else None)
        elif k == "smiley": card.append(lambda c, h: (0, 5, 1) if self.face(c) else None)
        elif k == "photograph": card.append(lambda c, h: (0, 0, 2) if c is h.first_face else None)
        elif k == "triboulet": card.append(lambda c, h: (0, 0, 2) if c.rank in (12, 13) else None)
        elif k == "arrowhead": card.append(lambda c, h: (50, 0, 1) if self.suit(c, "Spades") else None)
        elif k == "bloodstone":
            x = 1.25 if lucky else 1; card.append(lambda c, h: (0, 0, x) if self.suit(c, "Hearts") else None)
        elif k in ("ancient", "idol"):
            s = next((s for s in ("Spades", "Heart", "Club", "Diamond", "Spade") if s in j.desc), None)
            s = {"Spade": "Spades", "Heart": "Hearts", "Club": "Clubs", "Diamond": "Diamonds"}.get(s, s)
            if k == "ancient" and s:
                card.append(lambda c, h: (0, 0, 1.5) if self.suit(c, s) else None)
            elif s:
                r = next((n for w, n in RANKS.items() if re.search(r"\b%s\b" % w, j.desc.replace("X2", ""))), 0)
                card.append(lambda c, h: (0, 0, 2) if c.rank == r and self.suit(c, s) else None)
        # retriggers
        elif k == "hack": self.retrig.append(lambda c, h: 1 if c.rank in (2, 3, 4, 5) else 0)
        elif k == "dusk": self.retrig.append(lambda c, h: 1 if t.hands_left <= 1 else 0)
        elif k == "selzer": self.retrig.append(lambda c, h: 1)
        elif k == "sock_and_buskin": self.retrig.append(lambda c, h: 1 if self.face(c) else 0)
        elif k == "hanging_chad": self.retrig.append(lambda c, h: 2 if c is h.scoring[0] else 0)
        elif k == "mime": self.mimes += 1
        # cards held in hand
        elif k == "baron": held.append(lambda c, h: (0, 1.5) if c.rank == 13 else None)
        elif k == "shoot_the_moon": held.append(lambda c, h: (13, 1) if c.rank == 12 else None)
        elif k == "raised_fist": held.append(lambda c, h: (2 * min(11, c.rank if c.rank < 11 else 10 + (c.rank == 14)), 1)
                                             if c is h.lowest else None)
        # AI jokers
        elif k == "aijokers_claude": main.append(lambda h: (1000, 0, 1))
        elif k == "aijokers_gpt": main.append(lambda h: (20, 2, 1.6) if lucky else (0, 0, 1))
        elif k == "aijokers_gemini": self.retrig.append(lambda c, h: 2)
        elif k == "aijokers_grok": main.append(lambda h: (0, 0, 2))
        elif k == "aijokers_mistral":
            old = "played hand" in j.desc       # before mod update: counted every card played
            main.append(lambda h: (0, 0, 1.5 ** len(h.cards if old else h.scoring)))
        elif k == "aijokers_minimax": main.append(lambda h: (0, 0, max(2, 10 - 2 * (len(h.cards) - 1))))
        elif k not in SCORED and k not in SIDE:
            # A joker from some other mod: read its text, and only half trust it if there's a condition.
            fx = guess(j.desc)
            if fx and (lucky or not fx[3]):
                main.append(lambda h: fx[:3])

    def all_suits(self, cards):
        left = {"Spades", "Hearts", "Clubs", "Diamonds"}
        wild = 0
        for c in cards:
            if c.debuff or c.enh == "stone": continue
            if c.enh == "wild": wild += 1
            else: left.discard(c.suit)
        return len(left) <= wild

    def score(self, cards, held):
        """Score of playing these cards while holding the others. Returns (score, hand name)."""
        t, b = self.t, self.t.blind
        h = Hand()
        h.cards, h.held = cards, held
        h.name, h.scoring, h.has = analyse(cards, self.four, self.short, self.smear)
        if self.splash:
            h.scoring = list(cards)
        if (b == "bl_psychic" and len(cards) < 5) or (b == "bl_eye" and h.name in t.played) \
                or (b == "bl_mouth" and t.played and h.name not in t.played):
            return 0, h.name
        lv = t.levels.get(h.name)
        base = HANDS[h.name]
        chips, mult = (lv["chips"], lv["mult"]) if lv else base[:2]
        if b == "bl_arm" and lv and lv.get("level", 1) > 1:
            chips, mult = chips - base[2], mult - base[3]
        if b == "bl_flint":
            chips, mult = math.floor(chips / 2 + .5), max(1, math.floor(mult / 2 + .5))
        h.first_face = next((c for c in h.scoring if self.face(c)), None)
        h.twos = 0
        for c in h.scoring:
            if c.debuff:
                continue
            times = 1 + (c.seal == "Red") + sum(f(c, h) for f in self.retrig)
            h.twos += times * (c.rank == 2)
            for _ in range(times):
                chips += c.chips
                if c.enh == "mult": mult += 4
                elif c.enh == "lucky" and self.lucky: mult += 4
                elif c.enh == "glass": mult *= 2
                if c.ed == "foil": chips += 50
                elif c.ed == "holo": mult += 10
                elif c.ed == "polychrome": mult *= 1.5
                for f in self.per_card:
                    r = f(c, h)
                    if r:
                        chips += r[0]; mult = (mult + r[1]) * r[2]
        if held:
            ranked = [c for c in held if c.rank]
            low = min((c.rank for c in ranked), default=0)
            h.lowest = next((c for c in reversed(ranked) if c.rank == low), None)
            for c in held:
                if c.debuff:
                    continue
                fx = [r for r in (f(c, h) for f in self.per_held) if r]
                if c.enh == "steel":
                    fx.insert(0, (0, 1.5))
                if fx:
                    for _ in range(1 + (c.seal == "Red") + self.mimes):
                        for a, x in fx:
                            mult = (mult + a) * x
        for f in self.main:
            a, m, x = f(h)
            chips += a; mult = (mult + m) * x
        if t.plasma:
            chips = mult = (chips + mult) // 2
        return math.floor(chips * mult + 1e-6), h.name


class Hand:
    __slots__ = ("cards", "held", "name", "scoring", "has", "first_face", "twos", "lowest")


def guess(desc):
    """Best guess at an unknown joker from its text: (chips, mult, xmult, conditional)."""
    if not desc:
        return None
    part = desc.split("Currently", 1)[-1] if "Currently" in desc else desc
    get = lambda p: (lambda m: to_num(m.group(1)) if m else 0)(re.search(p, part))
    c, m, x = get(r"\+\s*" + NUM + r" Chips"), get(r"\+\s*" + NUM + r" Mult"), get(r"X\s*" + NUM + r" Mult") or 1
    if not c and not m and x == 1:
        return None
    cond = bool(re.search(r"\b(if|when|each|per|chance|every|random)\b", desc)) and "Currently" not in desc
    return (c / 2, m / 2, 1 + (x - 1) / 2, True) if cond else (c, m, x, False)


# ---------------------------------------------------------------------------
# choosing hands and discards
# ---------------------------------------------------------------------------

def combos(hand, thorough=True):
    """Sets of cards worth trying. Every possible one for normal hands, the sensible ones for huge hands."""
    forced = [c for c in hand if c.forced]
    if thorough and len(hand) <= 10:
        for n in range(1, 6):
            for s in itertools.combinations(hand, n):
                if not forced or all(f in s for f in forced):
                    yield list(s)
        return
    order = {id(c): n for n, c in enumerate(hand)}
    val = lambda c: (not c.debuff, c.ed != "", c.enh != "c_base", c.chips)
    best = sorted(hand, key=val, reverse=True)
    out, groups, suits = [], collections.defaultdict(list), collections.defaultdict(list)
    for c in best:
        if c.rank:
            groups[c.rank].append(c)
        for s in ({c.suit} if c.enh != "wild" else {"Spades", "Hearts", "Clubs", "Diamonds"}):
            if c.rank:
                suits[s].append(c)
    out += [[c] for c in best[:3]]
    sets = sorted((g for g in groups.values() if len(g) > 1), key=lambda g: (len(g), g[0].rank), reverse=True)
    for g in sets:
        out += [g[:n] for n in range(2, min(5, len(g)) + 1)]
    for a, b in itertools.permutations(sets[:4], 2):
        out.append(a[:2] + b[:2])
        if len(a) >= 3:
            out.append(a[:3] + b[:2])
    for s in suits.values():
        if len(s) >= 4:
            out.append(s[:5]); out.append(s[:4])
            for g in groups.values():      # flush houses and flush fives
                same = [c for c in g if c in s]
                if len(same) >= 2:
                    out.append((same + [c for c in s if c not in same])[:5])
    main = max(suits, key=lambda s: len(suits[s])) if suits else None
    for low in range(1, 11):
        ranks = [14 if r == 1 else r for r in range(low, low + 5)]
        if sum(r in groups for r in ranks) >= 4:
            out.append([next((c for c in groups[r] if c.suit == main), groups[r][0]) for r in ranks if r in groups])
    done = set()
    for s in out:
        filler = [c for c in reversed(best) if c not in s]
        for full in ([s] if len(s) >= 5 else [s, s + filler[:5 - len(s)]]):
            if forced:
                full = (forced + [c for c in full if c not in forced])[:5]
            key = frozenset(map(id, full))
            if key not in done:
                done.add(key)
                yield sorted(full, key=lambda c: order[id(c)])


def best_score(engine, hand):
    top, top_name = 0, "High Card"
    for s in combos(hand, False):
        ids = set(map(id, s))
        v, name = engine.score(s, [c for c in hand if id(c) not in ids])
        if v > top:
            top, top_name = v, name
    return top, top_name


def discard_options(hand):
    """Sensible sets of cards to throw away: each comes from an idea of what to keep."""
    keeps = [[]]
    groups, suits = collections.defaultdict(list), collections.defaultdict(list)
    for c in hand:
        if c.known and c.rank:
            groups[c.rank].append(c)
            suits[c.suit].append(c)
    multi = [g for g in groups.values() if len(g) > 1]
    if multi:
        keeps.append([c for g in multi for c in g])
        keeps.append(max(multi, key=lambda g: (len(g), g[0].rank)))
    for s in suits.values():
        if len(s) >= 3:
            keeps.append(s)
    for low in range(1, 11):
        got = [groups[14 if r == 1 else r][0] for r in range(low, low + 5) if (14 if r == 1 else r) in groups]
        if len(got) >= 3:
            keeps.append(got)
    high = sorted((c for c in hand if c.known), key=lambda c: -c.worth())
    keeps += [high[:n] for n in (1, 2, 3)]
    held = [c for c in hand if c.enh in ("steel", "gold") and not c.debuff]
    forced = [c for c in hand if c.forced]
    done = set()
    for k in keeps:
        for keep in ([k, k + held] if held else [k]):
            ids = set(map(id, keep))
            out = sorted((c for c in hand if id(c) not in ids and not c.forced), key=lambda c: (c.known, c.worth()))
            out = (forced + out)[:5]
            key = frozenset(map(id, out))
            if out and key not in done:
                done.add(key)
                yield out


class Decider:
    """Pure decisions from a state: no game access in here."""

    def __init__(self, rng=None):
        self.rng = rng or random.Random()

    def hand(self, hand, jokers, table, deck, need, hand_size):
        """-> ("play" or "discard", cards, predicted score, hand name)"""
        known = [c for c in hand if c.known]
        d = table.discards_left
        if not known:
            return ("discard" if d else "play"), hand[:5], 0, "?"
        lucky, safe = Engine(jokers, table), Engine(jokers, table, lucky=False)
        plays = []
        for s in combos(known):
            ids = set(map(id, s))
            held = [c for c in known if id(c) not in ids]
            v, name = lucky.score(s, held)
            low = safe.score(s, held)[0] if lucky.random or any(c.enh == "lucky" for c in s) else v
            plays.append((v, low, s, name))
        if not plays:
            return "play", [c for c in hand if c.forced][:5] or hand[:1], 0, "?"
        wins = [p for p in plays if p[1] >= need]
        if wins:
            # Any of these ends the blind: take a safe margin, then the least costly cards.
            p = max(wins, key=lambda p: (min(p[1], need * 1.5), -sum(c.enh == "glass" for c in p[2]), p[1]))
            return "play", p[2], p[0], p[3]
        top = max(p[0] for p in plays)
        # Best hand right now, dumping dead cards along with it.
        close = [p for p in plays if p[0] >= top * .97]
        if table.blind == "bl_tooth":
            p = max(close, key=lambda p: (p[0], -len(p[2])))
        else:
            p = max(close, key=lambda p: (len(p[2]), -sum(c.worth() for c in p[2])))
        moves = [("play", p[2], p[0], p[3])]
        if d and deck:
            base = Engine(jokers, table.but(discards_left=d - 1))
            options = []
            for out in discard_options(hand):
                ids = set(map(id, out))
                keep = [c for c in known if id(c) not in ids]
                draw = min(len(deck), max(len(out), hand_size - len(hand) + len(out)))
                total = sum(min(best_score(base, keep + self.rng.sample(deck, draw))[0], need * 1.2) for _ in range(10))
                options.append((total / 10, out))
            options.sort(key=lambda o: -o[0])
            moves += [("discard", out, v, "") for v, out in options[:5]]
        if len(moves) == 1 and (table.hands_left <= 1 or not deck):
            return moves[0]
        # Smaller hands that keep more behind are worth a look when several hands remain.
        if table.hands_left > 1:
            seen = {p[3]}
            for q in sorted(plays, key=lambda q: (-q[0], -len(q[2]))):
                if q[3] not in seen and len(seen) < 3 and q[0] > top * .3:
                    seen.add(q[3])
                    moves.append(("play", q[2], q[0], q[3]))
        engines = {}
        best, best_value = None, -1
        for m in moves:
            value = 0
            for n in range(ROLLOUTS):
                value += self.finish(m, known, jokers, table, deck, need, max(hand_size, 1), engines, random.Random(n))
            if value > best_value + 1e-9:
                best, best_value = m, value
        return best

    def finish(self, move, hand, jokers, table, deck, need, size, engines, rng):
        """Play out the rest of the round quickly from this move. 1 or more = won, less = how close."""
        h, d, total = table.hands_left, table.discards_left, 0
        played = frozenset(table.played)
        ids = set(map(id, move[1]))
        hand = [c for c in hand if id(c) not in ids]
        draw = rng.sample(deck, min(len(deck), size + 14))
        if move[0] == "play":
            total, h = move[2], h - 1
            played |= {move[3]}
        else:
            d -= 1
        while total < need:
            if h <= 0:
                return .5 * total / need
            while len(hand) < size and draw:
                hand.append(draw.pop())
            if not hand:
                return .5 * total / need
            key = (h, d, played)
            if key not in engines:
                engines[key] = Engine(jokers, table.but(hands_left=h, discards_left=d, played=set(played)))
            v, name, cards = best_set(engines[key], hand)
            if total + v < need and d > 0:
                out = quick_discard(hand, cards)
                if out:
                    ids = set(map(id, out))
                    hand = [c for c in hand if id(c) not in ids]
                    d -= 1
                    continue
            ids = set(map(id, cards))
            spare = [c for c in hand if id(c) not in ids]
            hand = spare
            total, h, played = total + v, h - 1, played | {name}
        return 1 + .04 * h + .005 * d


ROLLOUTS = 24


def best_set(engine, hand):
    top = (-1, "High Card", hand[:1])
    for s in combos(hand, False):
        ids = set(map(id, s))
        v, name = engine.score(s, [c for c in hand if id(c) not in ids])
        if v > top[0]:
            top = (v, name, s)
    return top


def quick_discard(hand, best):
    """Fast rule of thumb, only used inside lookahead."""
    suits, ranks = collections.Counter(c.suit for c in hand if c.rank), collections.Counter(c.rank for c in hand if c.rank)
    suit, n = suits.most_common(1)[0] if suits else (None, 0)
    groups = [r for r, k in ranks.items() if k > 1]
    if n >= 4 and max(ranks.values()) < 3:
        out = [c for c in hand if c.suit != suit]
    elif groups:
        out = [c for c in hand if c.rank not in groups]
    elif n >= 3:
        out = [c for c in hand if c.suit != suit]
    else:
        out = sorted(hand, key=lambda c: c.rank)[:5]
    return sorted(out, key=lambda c: c.worth())[:5]


class Appraiser:
    """Values jokers, planets and vouchers by scoring sample hands with and without them."""

    def __init__(self, state, deck, rng=None):
        rng = rng or random.Random(7)
        self.s = state
        self.jokers = [Joker(j) for j in state["jokers"] if not j.get("facedown")]
        cards = [Card(dict(c, i=0, sel=False, debuff=False)) for c in deck]
        self.hand_size = max(5, state.get("hand_size") or 8)
        self.samples = [rng.sample(cards, min(len(cards), self.hand_size + 4)) for _ in range(26)] if cards else []
        self.extra = [rng.sample(cards, min(len(cards), self.hand_size + 19)) for _ in range(26)] if cards else []
        self.levels = state["hand_levels"]
        self.slots = state.get("joker_slots") or 5
        self.ante = max(1, state.get("ante") or 1)
        self.memo = {}

    def table(self, played=()):
        return Table(self.levels, 2, 1, self.s["money"], self.slots, "", played, plasma=self.s.get("deck") == "Plasma Deck")

    def power(self, jokers, levels=None):
        """Typical (geometric mean) score of a good hand with these jokers a few rounds from now."""
        key = (tuple((j.key, j.val, j.ed, j.i) for j in jokers), id(levels) if levels else 0)
        if key in self.memo:
            return self.memo[key]
        js = [j.aged(TUNE["horizon"]) for j in jokers]
        t = self.table()
        if levels:
            t = t.but(levels=levels)
        plain = Engine(js, t)
        sharp = "card_sharp" in {j.key for j in js}
        total = 0
        kimi = any(j.key == "aijokers_kimi" for j in js) and not any(j.key == "aijokers_kimi" for j in self.jokers)
        pool = self.extra if kimi else self.samples
        for n, h in enumerate(pool):
            v, name = best_score(plain, h)
            if sharp and n % 2:
                v = max(v, best_score(Engine(js, t.but(played={name})), h)[0])
            total += math.log(max(v, 1))
        self.memo[key] = total / max(1, len(pool))
        return self.memo[key]

    def side(self, j):
        v = SIDE.get(j.key, 0)
        # Money and utility can wait until something on the board actually scores.
        if self.ante <= 2 and v > 0 and not any(x.key in SCORED for x in self.jokers):
            v *= .25
        if j.key in MONEY_JOKERS:
            v *= 1.5 if self.ante <= 3 else 1 if self.ante <= 5 else .3
        if j.key in X_KEYS:
            v += TUNE["xlate"]
        if j.ed == "negative":
            v += .1
        if "rental" in j.stickers:
            v -= .15
        if any(s.startswith("perishable") for s in j.stickers):
            v -= .1
        return v

    def total(self, jokers):
        order = arrange(jokers)
        return self.power(order) + sum(map(self.side, jokers))

    def strength(self):
        """How comfortably we beat this ante's boss: about 1 means a coin flip."""
        a = self.ante
        target = 2 * (ANTE_CHIPS[a] if a < len(ANTE_CHIPS) else 50000 * 2.2 ** (a - 8))
        boss = (self.s.get("blind_choices") or {}).get("Boss") or {}
        if boss.get("chips") and boss.get("state") != "Defeated":
            target = boss["chips"]
        now = Engine(arrange(self.jokers), self.table())
        logs = [math.log(max(1, best_score(now, h)[0])) for h in self.samples]
        typical = math.exp(sum(logs) / max(1, len(logs)))
        return typical * 2.2 / max(1, target * TUNE["ahead"])

    def planet(self, key):
        hand = PLANETS.get(key)
        if key == "c_black_hole":
            hands = list(HANDS)
        elif hand:
            hands = [hand]
        else:
            return 0
        lv = {k: dict(v) for k, v in self.levels.items()}
        for h in hands:
            b = HANDS[h]
            cur = lv.setdefault(h, {"chips": b[0], "mult": b[1], "level": 1, "played": 0})
            cur["chips"] += b[2]; cur["mult"] += b[3]; cur["level"] += 1
        order = arrange(self.jokers)
        gain = self.power(order, lv) - self.power(order)
        return gain * TUNE["planet"] + (.01 if self.levels.get(hand, {}).get("played", 0) > 3 else 0)


X_KEYS = set(TYPE_X) | {k for k, v in CURRENT.items() if v[0] == "x"} | set("""stencil loyalty_card blackboard
card_sharp cavendish acrobat flower_pot seeing_double drivers_license baseball aijokers_grok aijokers_mistral
aijokers_minimax aijokers_gpt""".split())


def arrange(jokers):
    """+Chips and +Mult first, X Mult last. Copying jokers go just left of the best thing to copy."""
    copies = [j for j in jokers if j.key in ("blueprint", "brainstorm")]
    rest = [j for j in jokers if j not in copies]
    pinned = [j for j in rest if j.pinned]
    rest = sorted((j for j in rest if not j.pinned), key=lambda j: (j.key in X_KEYS) * 2 + (j.ed == "polychrome"))
    if copies:
        def merit(j):
            if j.key in ("baron", "triboulet", "aijokers_gemini"): return 4
            if j.key == "aijokers_minimax": return 5
            if j.key == "aijokers_mistral": return 6
            if j.key in TYPE_X: return TYPE_X[j.key][1] - .5
            if j.key in CURRENT and CURRENT[j.key][0] == "x": return j.val
            if j.key == "aijokers_claude": return 3.5
            return {"cavendish": 3, "card_sharp": 2.5, "aijokers_grok": 2, "acrobat": 1.5}.get(j.key, .5)
        if rest:
            target = max(rest, key=merit)
            blue = [j for j in copies if j.key == "blueprint"]
            brain = [j for j in copies if j.key == "brainstorm"]
            if brain:           # Brainstorm copies the leftmost joker, so the target leads
                rest.remove(target)
                rest = blue + [target] + rest + brain
            else:
                at = rest.index(target)
                rest = rest[:at] + blue + rest[at:]
        else:
            rest = copies
    return pinned + rest


def pick_targets(key, hand, lo, hi, deck_suit):
    """Which hand cards to use a tarot or spectral on. None means don't bother."""
    cards = [c for c in hand if c.known]
    if len(cards) < lo:
        return None
    up = sorted(cards, key=lambda c: -c.worth())
    down = up[::-1]
    plain = [c for c in up if c.enh == "c_base" and not c.debuff]
    suit = {"c_star": "Diamonds", "c_moon": "Clubs", "c_sun": "Hearts", "c_world": "Spades"}.get(key)
    if suit:
        t = [c for c in up if c.suit != suit and c.enh != "wild"][:hi]
        return t if suit == deck_suit and len(t) >= lo else None
    if key == "c_death":
        pairs = [(b.worth() - a.worth(), a, b) for a, b in itertools.combinations(cards, 2)]
        gain, a, b = max(pairs, key=lambda p: p[0])
        return [a, b] if gain > 3 else None
    if key in ("c_hanged_man", "c_devil", "c_tower"):
        t = down[:hi]
    elif key == "c_strength":
        t = [c for c in up if c.rank and c.rank < 14][:hi]
    else:
        t = (plain or up)[:hi]
    return t if len(t) >= lo else None


# value of a tarot/spectral when it costs nothing, same units as everything else
FREE_VALUE = {"c_soul": 1.5, "c_judgement": .15, "c_high_priestess": .07, "c_emperor": .05, "c_empress": .05,
              "c_heirophant": .04, "c_justice": .07, "c_chariot": .04, "c_lovers": .02, "c_magician": .03, "c_devil": .03,
              "c_strength": .03, "c_death": .06, "c_hanged_man": .05, "c_tower": 0, "c_star": .04, "c_moon": .04,
              "c_sun": .04, "c_world": .04, "c_wheel_of_fortune": .04, "c_aura": .08, "c_cryptid": .08, "c_talisman": .04,
              "c_deja_vu": .06, "c_trance": .05, "c_medium": .03, "c_immolate": .08, "c_ectoplasm": .03, "c_sigil": .1,
              "c_grim": .04, "c_familiar": .02, "c_incantation": .01, "c_fool": .02}


# ---------------------------------------------------------------------------
# talking to the game (through the mod's files)
# ---------------------------------------------------------------------------

class Stop(Exception):
    pass


class Game:
    def __init__(self):
        self.n = 0
        self.tag = "bot%d" % (time.time() * 1000)
        self.last = None

    def read(self, name):
        for _ in range(12):
            try:
                with open(os.path.join(DIR, name), encoding="utf-8", errors="replace") as f:
                    return json.load(f)
            except (OSError, ValueError):
                time.sleep(.03)
        return None

    def state(self):
        s = self.read("state.json")
        if s is None:
            raise Stop("No state.json in %s. Is Balatro running with the BalatroBridge mod?" % DIR)
        if time.time() - s.get("t", 0) > 12:
            raise Stop("The game isn't updating. Is Balatro still open?")
        if self.last and str(s.get("seq")) != self.last:
            raise Stop("Someone else is controlling the game, so the bot stopped.")
        return s

    def send(self, action, params):
        if self.last:
            self.state()
        self.n += 1
        seq = "%s-%d" % (self.tag, self.n)
        lines = ["seq=" + seq, "action=" + action] + ["%s=%s" % kv for kv in params.items() if kv[1] is not None]
        path = os.path.join(DIR, "cmd.txt")
        with open(path + ".tmp", "w", encoding="utf-8", newline="\n") as f:
            f.write("\n".join(lines) + "\n")
        for i in range(60):
            try:
                os.replace(path + ".tmp", path)
                break
            except PermissionError:     # Windows, while the mod has the file open
                if i == 59:
                    raise
                time.sleep(.02)
        t0 = time.time()
        while time.time() - t0 < 20:
            s = self.read("state.json")
            got = str(s.get("seq")) if s else None
            if got == seq:
                self.last = seq
                return s
            if self.last and got and got != self.last:
                raise Stop("Someone else is controlling the game, so the bot stopped.")
            time.sleep(.04)
        raise Stop("The game didn't answer. Is Balatro still open?")

    def act(self, action, **params):
        s = self.send(action, params)
        result, t0, calm = s.get("result"), time.time(), 0
        while time.time() - t0 < 60 and result == "ok":
            s = self.state()
            calm = calm + 1 if not s.get("busy") or s.get("overlay") else 0
            if calm >= 3:
                break
            time.sleep(.1)
        return result, s

    def deck(self):
        if self.send("deck", {}).get("result") != "ok":
            return []
        r = self.read("reply.json")
        return r["data"]["cards"] if r and str(r.get("seq")) == self.last else []


# ---------------------------------------------------------------------------
# the player
# ---------------------------------------------------------------------------

class Bot:
    def __init__(self, game, opts, log=True):
        self.g, self.o, self.keep_log = game, opts, log
        self.decide = Decider()
        self.fails = collections.Counter()
        self.round_hands, self.round_no = set(), None
        self.last_jokers = []
        self.skip_use = set()
        self.rerolls = 0
        self.started = False

    # -- output --
    def say(self, *a):
        if not self.o.quiet:
            print(*a, flush=True)

    def log(self, **kw):
        if self.keep_log:
            with open(LOG, "a", encoding="utf-8") as f:
                f.write(json.dumps(dict(kw, time=time.strftime("%Y-%m-%d %H:%M:%S"))) + "\n")

    def act(self, action, **params):
        result, s = self.g.act(action, **params)
        if result != "ok":
            self.fails[(s.get("phase"), action, result)] += 1
            self.say("   ! %s %s -> %s" % (action, params, result))
            if sum(self.fails.values()) > 40 or max(self.fails.values()) > 8:
                raise Stop("Too many refused actions, last one: %s -> %s" % (action, result))
            if str(result).startswith("busy"):
                time.sleep(1)
        return result == "ok", s

    # -- main loop --
    def play_run(self):
        """Plays until the run ends. Returns the final state."""
        s = self.g.state()
        while True:
            phase, over = s.get("phase"), s.get("overlay")
            if over == "game_over" or phase == "GAME_OVER":
                if self.started:
                    return s
                s = self.begin(s)       # an old finished run: start the next one
            elif over == "win" and not self.started and not self.o.endless:
                if not self.o.new:
                    raise Stop("This run is already won. Use --endless to carry on, or --new for a fresh run.")
                s = self.act("menu")[1]
            elif over == "win":
                if not self.o.endless:
                    return s
                s = self.act("dismiss")[1]
            elif over:
                s = self.act("dismiss")[1]
            elif phase == "MAIN_MENU":
                if self.started:
                    raise Stop("Back at the main menu mid-run, so the bot stopped.")
                s = self.begin(s)
            elif s.get("busy"):
                time.sleep(.2)
                s = self.g.state()
            elif self.o.new and not self.started:
                s = self.act("menu")[1]
            else:
                self.started = True
                step = {"BLIND_SELECT": self.blind, "SELECTING_HAND": self.hand, "ROUND_EVAL": self.cash,
                        "SHOP": self.shop, "PACK_OPEN": self.pack}.get(phase)
                if step:
                    s = step(s)
                else:
                    time.sleep(.3)
                    s = self.g.state()

    def begin(self, s):
        if s.get("saved_game") and not self.o.new:
            ok, s = self.act("continue_run")
            self.started = ok
            return s
        ok, s = self.act("new_run", deck=self.o.deck, stake=self.o.stake, seed=self.o.seed,
                         force=1 if self.o.new else None)
        if not ok:
            raise Stop("Couldn't start a run: %s" % s.get("result"))
        self.started = True
        self.say("New run: %s, stake %s" % (s.get("deck"), s.get("stake")))
        return s

    def cash(self, s):
        return self.act("cash_out")[1]

    def blind(self, s):
        self.round_hands, self.rerolls = set(), 0
        self.skip_use.clear()
        s, moved = self.sort_jokers(s)
        b = (s.get("blind_choices") or {}).get(s.get("blind_on_deck")) or {}
        self.say("\nAnte %s, %s: %s chips  $%s  [%s]" % (s["ante"], b.get("name"), b.get("chips"), s["money"],
                                                      ", ".join(j["name"] for j in s["jokers"])))
        return self.act("select_blind")[1]

    def jokers(self, s):
        js = [Joker(j) for j in s["jokers"] if not j.get("facedown")]
        if len(js) == len(s["jokers"]):
            self.last_jokers = js
        return self.last_jokers

    def sort_jokers(self, s):
        js = self.jokers(s)
        want = [j.i for j in arrange(js)]
        have = [j.i for j in js]
        if want == have or any(j.get("facedown") for j in s["jokers"]):
            return s, False
        for pos, i in enumerate(want):
            at = have.index(i)
            if at != pos:
                ok, s = self.act("move", area="joker", **{"from": at + 1, "to": pos + 1})
                if not ok:
                    return s, True
                have.insert(pos, have.pop(at))
        self.jokers(s)
        return s, True

    # -- playing --
    def hand(self, s):
        if s["round"] != self.round_no or s.get("hands_played") == 0:
            self.round_no = s["round"]
            if s.get("hands_played") == 0:
                self.round_hands = set()
        blind = "" if s.get("blind_desc") == "(disabled)" else s.get("blind_key", "")
        jokers = self.jokers(s)
        if blind == "bl_final_leaf" and jokers and all(c.get("debuff") for c in s["hand"]):
            weak = [j for j in jokers if not j.keep]
            if weak and not self.fails[("SELECTING_HAND", "sell", "cannot_sell")]:
                return self.act("sell", area="joker", idx=min(weak, key=lambda j: j.sell).i)[1]
        used = self.use_consumables(s)
        if used:
            return used
        hand = [Card(c) for c in s["hand"]]
        deck = [Card(dict(c, i=0, sel=False)) for c in self.g.deck() if c.get("in_deck")]
        table = Table(s["hand_levels"], s["hands_left"], s["discards_left"], s["money"], s["joker_slots"], blind,
                      self.round_hands, plasma=s.get("deck") == "Plasma Deck")
        need = max(1, s["target"] - s["score"])
        what, cards, predicted, name = self.decide.hand(hand, jokers, table, deck, need, s.get("hand_size") or 8)
        idx = ",".join(str(c.i) for c in cards)
        text = " ".join(("%s%s" % (c.natural if c.natural < 11 else "JQKA"[c.natural - 11], c.suit[0])) if c.known else "??"
                        for c in cards)
        if what == "discard":
            self.say("   discard %s" % text)
            ok, n = self.act("discard", cards=idx)
            return n if ok else self.fallback(n)
        ok, n = self.act("play", cards=idx)
        if not ok:
            return self.fallback(n)
        self.round_hands.add(name)
        gained = None
        if n.get("round") == s["round"] and (n.get("score") or 0) >= s["score"]:
            gained = n["score"] - s["score"]
            if gained == 0 and n.get("phase") != "SELECTING_HAND":
                gained = None
        self.say("   play %-16s %-18s predicted %s, got %s (need %s)" % (
            text, name, fmt(predicted), "?" if gained is None else fmt(gained), fmt(need)))
        self.log(kind="hand", ante=s["ante"], blind=blind, hand=name, cards=text, predicted=round(predicted), actual=gained,
                 jokers=[j.key for j in jokers], enh=[c.enh for c in cards if c.enh != "c_base"],
                 random=bool({j.key for j in jokers} & RANDOM) or any(c.enh == "lucky" for c in cards))
        return n

    def fallback(self, s):
        """A play was refused: try the simplest legal thing so the run never stalls."""
        if s.get("phase") != "SELECTING_HAND" or s.get("overlay"):
            return s
        forced = [c["i"] for c in s["hand"] if c.get("sel")]
        rest = [c["i"] for c in s["hand"] if c["i"] not in forced]
        return self.act("play", cards=",".join(map(str, (forced + rest)[:5])))[1]

    # -- consumables --
    def use_consumables(self, s):
        """Uses one held consumable if it's a good time. Returns the new state, or None."""
        for c in s.get("consumables") or []:
            tag = (c["key"], s["phase"], s["round"])
            if tag in self.skip_use:
                continue
            args = self.usable(c, s)
            if args is None:
                continue
            self.skip_use.add(tag)
            ok, n = self.act("use", idx=c["i"], **args)
            if ok:
                self.skip_use.discard(tag)
                self.say("   use %s" % c["name"])
            return n
        return None

    def usable(self, c, s):
        k, n = c["key"], c.get("targets")
        room = s["joker_slots"] - len(s["jokers"])
        if c.get("set") == "Planet" or k == "c_black_hole":
            return {}
        if n:
            if not s.get("hand"):
                return None
            t = pick_targets(k, [Card(x) for x in s["hand"]], n["min"], n["max"], self.main_suit(s))
            return {"cards": ",".join(str(x.i) for x in t)} if t else None
        if k == "c_hermit":
            return {} if s["money"] >= 10 or s["phase"] == "SHOP" and s["money"] >= 5 else None
        if k in ("c_judgement", "c_soul"):
            return {} if room > 0 else None
        if k == "c_wraith":
            return {} if room > 0 and s["money"] <= 8 else None
        if k in ("c_temperance", "c_wheel_of_fortune"):
            return {} if s["jokers"] else None
        if k in ("c_emperor", "c_high_priestess", "c_fool"):
            return {} if len(s["consumables"]) <= s["consumable_slots"] else None
        if k in ("c_immolate", "c_sigil", "c_grim"):
            return {} if s.get("hand") else None
        return None

    def main_suit(self, s):
        n = collections.Counter(c.get("suit") for c in getattr(self, "deck_cards", []) if c.get("suit"))
        return n.most_common(1)[0][0] if n else None

    # -- shop --
    def view(self, s):
        self.deck_cards = self.g.deck()
        self.jokers(s)
        return Appraiser(s, self.deck_cards)

    def price(self, cost, money, strength):
        """What spending this much is worth not doing: cheap when we're weak, dear when we're comfortable."""
        per = .004 if strength < .7 else .009 if strength < 1.5 else .016 if strength < 4 else .02
        lost = min(5, max(0, money) // 5) - min(5, max(0, money - cost) // 5)
        per *= TUNE["price"]
        return cost * per + lost * per * 1.6

    def swap_out(self, ap, new):
        """Best joker to sell to make room: (gain in value, joker to sell)."""
        now, best = ap.total(ap.jokers), (-9, None)
        for j in ap.jokers:
            if not j.keep:
                left = [x for x in ap.jokers if x is not j]
                gain = ap.total(left + [new]) - now
                if gain > best[0]:
                    best = (gain, j)
        return best

    def shop(self, s):
        used = self.use_consumables(s)
        if used:
            return used
        ap = self.view(s)
        for j in ap.jokers:      # DeepSeek is a savings account: empty it once it's big
            if j.key == "aijokers_deepseek" and j.sell >= 60 and not j.keep:
                self.say("   sell %s for $%s" % (j.name, j.sell))
                return self.act("sell", area="joker", idx=j.i)[1]
        strength, money = ap.strength(), s["spendable"]
        room = s["joker_slots"] - len(s["jokers"])
        base = ap.total(ap.jokers)
        options = []
        for c in s["shop"]:
            if self.fails[("SHOP", "buy", c["key"])] > 1:
                continue
            cost, kind, sell = c["cost"], c["kind"], None
            if kind == "voucher":
                v = VOUCHERS.get(c["key"], .03) * (1 if ap.ante <= 5 else .6)
            elif kind == "booster":
                v = self.pack_value(c["key"], room, ap, strength)
            elif c["set"] == "Joker":
                new = Joker(c)
                if room > 0 or new.ed == "negative":
                    v = ap.total(ap.jokers + [new]) - base
                    if len(ap.jokers) < 3:
                        v += .1          # an empty board is worse than sample hands suggest
                else:
                    v, out = self.swap_out(ap, new)
                    if not out or v < .08:
                        continue
                    sell, cost = out, cost - out.sell
            elif c["set"] == "Planet":
                v = ap.planet(c["key"])
            elif c["key"] == "c_hermit":
                v = .012 * min(20, max(0, s["money"] - cost))
            elif c["key"] == "c_temperance":
                v = .012 * min(50, sum(j.sell for j in ap.jokers))
            elif c["set"] in ("Tarot", "Spectral"):
                full = len(s["consumables"]) >= s["consumable_slots"]
                v = 0 if full else FREE_VALUE.get(c["key"], 0)
                if c["key"] == "c_judgement" and room <= 0:
                    v = 0
            else:
                v = .01
            if cost > money:
                continue
            v -= self.price(max(0, cost), s["money"], strength)
            if v > .004:
                options.append((v, c, sell))
        if options:
            v, c, sell = max(options, key=lambda o: o[0])
            return self.buy(s, c, sell)
        # nothing worth buying: look again?
        cost = 0 if s.get("free_rerolls") else s["reroll_cost"]
        spare = s["money"] - cost - (0 if strength < .7 else 10 if strength < 1.3 else TUNE["reserve"])
        if cost <= money and (cost == 0 or (spare >= 4 and self.rerolls < (8 if strength < 1.3 else TUNE["rerolls"]))):
            self.rerolls += 1
            ok, n = self.act("reroll")
            if ok:
                return n
        s, moved = self.sort_jokers(s)
        return self.act("shop_next")[1]

    def pack_value(self, key, room, ap, strength):
        size = 1.6 if "mega" in key else 1.25 if "jumbo" in key else 1
        if "buffoon" in key:
            return size * (.3 if room >= 1 and len(ap.jokers) < 4 else .16 if room >= 1 else .05)
        if "celestial" in key:
            return size * TUNE["celestial"]
        if "arcana" in key:
            return size * .055
        if "spectral" in key:
            return size * .04
        return size * .015

    def buy(self, s, c, sell):
        if sell:
            self.say("   sell %s for $%s" % (sell.name, sell.sell))
            ok, s = self.act("sell", area="joker", idx=sell.i)
            if not ok:
                self.fails[("SHOP", "buy", c["key"])] += 2
                return s
            match = [x for x in s["shop"] if x["key"] == c["key"] and x["kind"] == c["kind"]]
            if not match:
                return s
            c = match[0]
        use = c["kind"] == "card" and (c["set"] == "Planet" or c["key"] in ("c_hermit", "c_temperance"))
        ok, n = self.act("buy", kind=c["kind"], idx=c["i"], use=1 if use else None)
        if ok:
            self.say("   buy %s for $%s" % (c["name"], c["cost"]))
        else:
            self.fails[("SHOP", "buy", c["key"])] += 2
        return n

    # -- packs --
    def pack(self, s):
        ap = self.view(s)
        room = s["joker_slots"] - len(s["jokers"])
        hand = [Card(c) for c in s.get("hand") or []]
        base, best = ap.total(ap.jokers), (.004, None, {}, None)
        for c in s["pack"]:
            if ("pack", c.get("key"), c["i"], s["round"]) in self.skip_use:
                continue
            args, sell, v = {}, None, 0
            if "value" in c:
                v = .012 + (.03 if c.get("enh") not in (None, "c_base", "m_stone") else 0) + (.05 if c.get("edition") else 0) \
                    + (.04 if c.get("seal") else 0) + (.01 if RANKS.get(c["value"], 0) >= 10 else -.02)
            elif c["set"] == "Joker":
                new = Joker(c)
                if room > 0 or new.ed == "negative":
                    v = ap.total(ap.jokers + [new]) - base + (.1 if len(ap.jokers) < 4 else 0)
                else:
                    v, sell = self.swap_out(ap, new)
                    v -= .04
            elif c["set"] == "Planet" or c["key"] == "c_black_hole":
                v = max(.005, ap.planet(c["key"]))
            else:
                args = self.usable(c, dict(s, consumables=[], phase="PACK"))
                if args is None:
                    continue
                v = FREE_VALUE.get(c["key"], .01)
                if c["key"] == "c_hermit":
                    v = .012 * min(20, max(0, s["money"]))
                elif c["key"] == "c_temperance":
                    v = .012 * min(50, sum(j.sell for j in ap.jokers))
            if v > best[0]:
                best = (v, c, args, sell)
        _, c, args, sell = best
        if not c:
            return self.act("skip_booster")[1]
        if sell:
            self.say("   sell %s for $%s" % (sell.name, sell.sell))
            ok, s = self.act("sell", area="joker", idx=sell.i)
            if not ok:
                self.skip_use.add(("pack", c.get("key"), c["i"], s["round"]))
                return s
        ok, n = self.act("pick", idx=c["i"], **args)
        if ok:
            self.say("   take %s" % c["name"])
        else:
            self.skip_use.add(("pack", c.get("key"), c["i"], s["round"]))
        return n


def fmt(n):
    return "{:,}".format(int(n))


def show_stats():
    try:
        rows = [json.loads(line) for line in open(LOG, encoding="utf-8") if line.strip()]
    except OSError:
        print("No runs logged yet.")
        return
    runs = [r for r in rows if r["kind"] == "run"]
    if runs:
        wins = sum(r["won"] for r in runs)
        print("%d runs, %d won (%d%%), average ante %.1f" % (len(runs), wins, 100 * wins / len(runs),
                                                            sum(r["ante"] for r in runs) / len(runs)))
        died = collections.Counter("ante %s %s" % (r["ante"], r["blind"]) for r in runs if not r["won"])
        print("Most common deaths:", ", ".join("%s (%d)" % d for d in died.most_common(5)) or "none")
    hands = [r for r in rows if r["kind"] == "hand" and r["actual"] and not r["random"]]
    if not hands:
        return
    off = [r for r in hands if abs(r["actual"] - r["predicted"]) > .02 * r["actual"] + 1]
    print("Score predictions: %d of %d right" % (len(hands) - len(off), len(hands)))
    seen, bad = collections.Counter(), collections.Counter()
    for r in hands:
        for k in set(r["jokers"]) | set("card:" + e for e in r["enh"]) | {"boss:" + r["blind"]}:
            seen[k] += 1
    for r in off:
        for k in set(r["jokers"]) | set("card:" + e for e in r["enh"]) | {"boss:" + r["blind"]}:
            bad[k] += 1
    rate = sorted(((bad[k] / seen[k], bad[k], seen[k], k) for k in bad if bad[k] > 1), reverse=True)[:8]
    if rate:
        print("Most often involved when it's wrong:")
        for _, b, n, k in rate:
            print("   %-22s wrong %d of %d" % (k, b, n))


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--new", action="store_true")
    p.add_argument("--deck", default="red")
    p.add_argument("--stake", type=int, default=1)
    p.add_argument("--seed")
    p.add_argument("--runs", type=int, default=1)
    p.add_argument("--endless", action="store_true")
    p.add_argument("--quiet", action="store_true")
    p.add_argument("--stats", action="store_true")
    o = p.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if o.stats:
        return show_stats()
    game, wins = Game(), 0
    try:
        for n in range(o.runs):
            bot = Bot(game, o)
            if n:
                o.new = True        # later runs always start fresh
            s = bot.play_run()
            won = bool(s.get("won")) or s.get("overlay") == "win"
            wins += won
            bot.log(kind="run", won=won, ante=s.get("ante"), round=s.get("round"), blind=s.get("blind"), deck=s.get("deck"),
                    stake=s.get("stake"), seed=s.get("seed"), score=s.get("score"), target=s.get("target"),
                    jokers=[j.key for j in bot.last_jokers])
            print("\n%s at ante %s, %s (%s of %s chips)" % ("WON" if won else "Died", s.get("ante"), s.get("blind"),
                                                        fmt(s.get("score") or 0), fmt(s.get("target") or 0)))
        if o.runs > 1:
            print("%d of %d runs won" % (wins, o.runs))
    except Stop as e:
        print("\nStopped: %s" % e)
        return 1
    except KeyboardInterrupt:
        print("\nStopped by you. The run is still open in the game; run the bot again to carry on.")
        return 130


if __name__ == "__main__":
    sys.exit(main())
