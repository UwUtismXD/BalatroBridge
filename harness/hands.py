"""Poker hand maths, following the game's own rules (game_src/functions/misc_functions.lua).

Scores are BEFORE jokers: hand level + card chips + enhancements, editions and seals.
"""
from itertools import combinations
from math import comb

RANKS = {**{str(n): n for n in range(2, 11)}, "Jack": 11, "Queen": 12, "King": 13, "Ace": 14}
SUITS = ("Spades", "Hearts", "Clubs", "Diamonds")
RED = ("Hearts", "Diamonds")
MAX_POOL = 22  # with a giant hand (Kimi), only search this many cards


def rules(state):
    keys = {j.get("key") for j in state.get("jokers") or [] if not j.get("debuff")}
    return {"need": 4 if "j_four_fingers" in keys else 5, "shortcut": "j_shortcut" in keys,
            "smeared": "j_smeared" in keys, "splash": "j_splash" in keys}


def _suits(c, smeared):
    if c.get("enh") == "m_stone":
        return ()
    if c.get("enh") == "m_wild" and not c.get("debuff"):
        return SUITS
    if smeared:
        return tuple(s for s in SUITS if (s in RED) == (c["suit"] in RED))
    return (c["suit"],)


def _rank(c):
    return 0 if c.get("enh") == "m_stone" else RANKS.get(c.get("value"), 0)


def _straight(ranks, need, shortcut):
    if len(ranks) < need:
        return None
    by = {}
    for i, r in enumerate(ranks):
        if r:
            by.setdefault(r, []).append(i)
    if len(by) < need:
        return None
    run, length, skipped, found = [], 0, False, False
    for j in range(1, 15):
        r = 14 if j == 1 else j
        if r in by:
            length += 1
            skipped = False
            run += by[r]
        elif shortcut and not skipped and j != 14:
            skipped = True
        else:
            if found:
                break
            length, skipped, run = 0, False, []
        if length >= need:
            found = True
    return set(run) if found else None


def classify(cards, need=5, shortcut=False, smeared=False, splash=False):
    """(hand name, set of scoring positions) for 1-5 face-up cards."""
    ranks = [_rank(c) for c in cards]
    groups = {}
    for i, r in enumerate(ranks):
        if r:
            groups.setdefault(r, []).append(i)
    same = sorted(groups.items(), key=lambda g: (-len(g[1]), -g[0]))
    sizes = [len(g[1]) for g in same]
    flush = None
    if len(cards) >= need:
        have = [_suits(c, smeared) for c in cards]
        for s in SUITS:
            t = {i for i, ss in enumerate(have) if s in ss}
            if len(t) >= need:
                flush = t
                break
    straight = _straight(ranks, need, shortcut) if sizes and sizes[0] < 3 else None
    top = sizes[0] if sizes else 0
    full = sizes[:2] == [3, 2]
    pick = lambda n: {i for g in same[:n] for i in g[1]}
    if top == 5 and flush:
        name, score = "Flush Five", pick(1)
    elif full and flush:
        name, score = "Flush House", pick(2)
    elif top == 5:
        name, score = "Five of a Kind", pick(1)
    elif flush and straight:
        name, score = "Straight Flush", flush | straight
    elif top == 4:
        name, score = "Four of a Kind", pick(1)
    elif full:
        name, score = "Full House", pick(2)
    elif flush:
        name, score = "Flush", flush
    elif straight:
        name, score = "Straight", straight
    elif top == 3:
        name, score = "Three of a Kind", pick(1)
    elif sizes[:2] == [2, 2]:
        name, score = "Two Pair", pick(2)
    elif top == 2:
        name, score = "Pair", pick(1)
    else:
        name, score = "High Card", ({same[0][1][0]} if same else set())
    score = set(score) | {i for i, c in enumerate(cards) if c.get("enh") == "m_stone"}
    return name, (set(range(len(cards))) if splash else score)


def score(cards, held, levels, rule, flint=False):
    """(name, scoring positions, estimated score before jokers)."""
    name, scoring = classify(cards, **rule)
    lv = levels.get(name) or {}
    chips, mult = lv.get("chips", 0), lv.get("mult", 0)
    if flint:
        chips, mult = int(chips * .5 + .5), max(int(mult * .5 + .5), 1)
    for i in sorted(scoring):
        c = cards[i]
        if c.get("debuff"):
            continue
        enh, ed = c.get("enh"), c.get("edition")
        for _ in range(2 if c.get("seal") == "Red" else 1):
            chips += (50 if enh == "m_stone" else c.get("nominal", 0)) + c.get("bonus_chips", 0)
            chips += 30 * (enh == "m_bonus") + 50 * (ed == "foil")
            mult += 4 * (enh in ("m_mult", "m_lucky")) + 10 * (ed == "holo")  # lucky: +20 1 in 5
            mult *= (2 if enh == "m_glass" else 1) * (1.5 if ed == "polychrome" else 1)
    for c in held:
        if c.get("enh") == "m_steel" and not c.get("debuff"):
            mult *= 1.5 ** (2 if c.get("seal") == "Red" else 1)
    return name, scoring, int(chips * mult)


def best_plays(state):
    """Best play for each hand type available: [{hand, cards (1-based), score}], best first."""
    hand = [c for c in state.get("hand") or [] if not c.get("facedown")]
    rule, levels = rules(state), state.get("hand_levels") or {}
    blind = state.get("blind_key") if state.get("blind_desc") != "(disabled)" else ""
    forced = {c["i"] for c in hand if c.get("sel")} if blind == "bl_final_bell" else set()
    pool = hand
    if len(hand) > MAX_POOL:
        suit = max(SUITS, key=lambda s: sum(c["suit"] == s for c in hand))
        count = {}
        for c in hand:
            count[c["value"]] = count.get(c["value"], 0) + 1
        pool = sorted(hand, key=lambda c: (c["i"] in forced, count[c["value"]] >= 3, c["suit"] == suit,
                                           count[c["value"]], c.get("nominal", 0)), reverse=True)[:MAX_POOL]
        pool.sort(key=lambda c: c["i"])
    best = {}
    for n in ([5] if blind == "bl_psychic" else range(1, 6)):
        for combo in combinations(pool, n):
            idx = [c["i"] for c in combo]
            if not forced <= set(idx):
                continue
            held = [c for c in hand if c["i"] not in idx]
            name, _, s = score(combo, held, levels, rule, blind == "bl_flint")
            if name not in best or s > best[name]["score"]:
                best[name] = {"hand": name, "cards": idx, "score": s}
    return sorted(best.values(), key=lambda b: -b["score"])


def flush_draws(state, deck):
    """Chance of completing each flush after one discard: [(suit, held, odds)]."""
    hand = [c for c in state.get("hand") or [] if not c.get("facedown")]
    rule = rules(state)
    left = [c for c in (deck or {}).get("cards", []) if c.get("in_deck")]
    out = []
    for s in SUITS:
        mine = [c for c in hand if s in _suits(c, rule["smeared"])]
        miss = rule["need"] - len(mine)
        if not 1 <= miss <= 2 or not left:
            continue
        good = sum(s in _suits(c, rule["smeared"]) for c in left)
        draw = min(5, len(state["hand"]) - len(mine), len(left))
        fail = sum(comb(good, k) * comb(len(left) - good, draw - k) for k in range(min(miss, draw + 1)))
        out.append((s, [c["i"] for c in mine], 1 - fail / comb(len(left), draw)))
    return sorted(out, key=lambda x: -x[2])
