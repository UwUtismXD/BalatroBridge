"""Turns a game state into the message the LLM sees, and its reply into a bridge command."""
import re

import hands

SUIT = {"Spades": "S", "Hearts": "H", "Clubs": "C", "Diamonds": "D"}
VAL = {"Jack": "J", "Queen": "Q", "King": "K", "Ace": "A"}


def tokens(text):
    return len(text) // 3  # deliberately pessimistic


# --- rendering --------------------------------------------------------------

def code(c):
    return VAL.get(c.get("value"), str(c.get("value", "?"))) + SUIT.get(c.get("suit"), "?")


def tags(c):
    t = ["debuffed"] if c.get("debuff") else []
    if c.get("enh") and c["enh"] != "c_base":
        t.append(c["enh"].removeprefix("m_"))
    t += [c["edition"]] if c.get("edition") else []
    t += [c["seal"] + " seal"] if c.get("seal") else []
    t += c.get("stickers") or []
    return "[" + ",".join(t) + "]" if t else ""


def card(c, forced=False):
    if c.get("facedown"):
        return "%s:??" % c["i"]
    name = "Stone" if c.get("enh") == "m_stone" else code(c)
    return "%s:%s%s%s" % (c["i"], name, tags(c), "[FORCED: must be included]" if forced else "")


def item(c, sell=False):
    if c.get("facedown"):
        return "%s: (face down)" % c["i"]
    if c.get("suit"):
        return card(c) + (" $%s" % c["cost"] if "cost" in c else "")
    s = "%s: %s%s" % (c["i"], c.get("name"), tags(c))
    if "cost" in c:
        s += " $%s" % c["cost"]
    if c.get("set") and c["set"] != "Joker":
        s += " (%s)" % c["set"]
    if c.get("targets"):
        s += " {needs %s-%s hand cards}" % (c["targets"]["min"], c["targets"]["max"])
    if c.get("desc"):
        s += " - " + c["desc"]
    return s + (" (sells $%s)" % c["sell"] if sell and "sell" in c else "")


def listing(title, items, sell=False):
    return title + "\n" + "\n".join("  " + item(c, sell) for c in items)


def levels(s):
    lv = s.get("hand_levels") or {}
    order = sorted(lv.items(), key=lambda kv: -kv[1]["chips"] * kv[1]["mult"])
    return "HAND LEVELS: " + "; ".join(
        "%s L%s %sx%s%s" % (k, v["level"], v["chips"], v["mult"], " (played %s)" % v["played"] if v["played"] else "")
        for k, v in order)


def deck_counts(deck):
    left = [c for c in deck["cards"] if c.get("in_deck")]
    suits, ranks = {}, {}
    for c in left:
        suits[c.get("suit")] = suits.get(c.get("suit"), 0) + 1
        ranks[c.get("value")] = ranks.get(c.get("value"), 0) + 1
    order = sorted(ranks, key=lambda v: -hands.RANKS.get(v, 0))
    return "DECK (%d left to draw): %s | %s" % (
        len(left), " ".join("%s=%d" % (SUIT.get(k, "?"), n) for k, n in suits.items()),
        " ".join("%s=%d" % (VAL.get(v, v), ranks[v]) for v in order))


def actions(s):
    phase, out = s["phase"], []
    if phase == "SELECTING_HAND":
        out.append('{"action":"play","cards":[1,2,3]}  1-5 cards')
        if s.get("discards_left"):
            out.append('{"action":"discard","cards":[1,2]}  1-5 cards')
    elif phase == "SHOP":
        if s.get("shop"):
            out.append('{"action":"buy","kind":"card|voucher|booster","idx":1}  add "use":1 to buy a consumable and use it at once')
        cost = "free" if s.get("free_rerolls") else "$%s" % s.get("reroll_cost")
        out += ['{"action":"reroll"}  %s' % cost, '{"action":"shop_next"}  leave the shop']
    elif phase == "PACK_OPEN":
        out += ['{"action":"pick","idx":1}  add "cards":[..] if the item needs hand cards',
                '{"action":"skip_booster"}  take nothing more']
    elif phase == "BLIND_SELECT":
        out.append('{"action":"select_blind"}  play the blind')
        if s.get("blind_on_deck") != "Boss":
            out.append('{"action":"skip_blind"}  skip it for its tag')
        if s.get("can_reroll_boss"):
            out.append('{"action":"reroll_boss"}  $10')
    if s.get("consumables"):
        out.append('{"action":"use","idx":1}  use a consumable; add "cards":[..] if it needs hand cards')
        out.append('{"action":"sell","area":"consumable","idx":1}')
    if s.get("jokers"):
        out.append('{"action":"sell","area":"joker","idx":1}')
    if len(s.get("jokers") or []) > 1:
        out.append('{"action":"move","area":"joker","from":1,"to":2}  reorder jokers')
    return "ACTIONS (reply with exactly one)\n" + "\n".join("  " + a for a in out)


def build(s, ctx, notes="", recent=(), deck=None):
    """The user message. Optional parts are dropped, least useful first, to fit max_prompt_tokens."""
    phase = s["phase"]
    parts = []  # (keep priority, text); 0 = always kept

    def add(text, prio=0):
        if text:
            parts.append((prio, text))

    add("%s, stake %s | ante %s of %s, round %s | $%s%s | jokers %s/%s | consumables %s/%s" % (
        s.get("deck"), s.get("stake"), s.get("ante"), s.get("win_ante"), s.get("round"), s.get("money"),
        " (can spend $%s)" % s["spendable"] if s.get("spendable") != s.get("money") else "",
        len(s["jokers"]), s.get("joker_slots"), len(s["consumables"]), s.get("consumable_slots")))
    add("NOTES (yours): " + (notes or "(none yet)"), 2)
    if recent:
        add("RECENT\n" + "\n".join("  " + r for r in recent), 3)
    add(listing("JOKERS (left to right)", s["jokers"], True) if s["jokers"] else "JOKERS: none")
    if s["consumables"]:
        add(listing("CONSUMABLES", s["consumables"], True))
    if s.get("vouchers"):
        add("VOUCHERS: " + ", ".join(s["vouchers"]), 5)
    if s.get("tags"):
        add("TAGS HELD: " + "; ".join("%s - %s" % (t["name"], t["desc"]) for t in s["tags"]), 5)
    add(levels(s), 1)

    if phase in ("BLIND_SELECT", "SHOP"):
        rows = []
        for k in ("Small", "Big", "Boss"):
            b = (s.get("blind_choices") or {}).get(k)
            if b and b["state"] not in ("Defeated", "Skipped"):
                row = "%s: %s, target %s, pays $%s" % (k, b["name"], b["chips"], b["dollars"])
                row += " - " + b["desc"] if b.get("desc") else ""
                if phase == "BLIND_SELECT" and b.get("skip_tag"):
                    row += " | skip tag: %s - %s" % (b["skip_tag"]["name"], b["skip_tag"]["desc"])
                if phase == "BLIND_SELECT" and k == s.get("blind_on_deck"):
                    row += "  <- NOW"
                rows.append("  " + row)
        add("BLINDS AHEAD\n" + "\n".join(rows) if rows else "", 1)
    if phase == "SHOP":
        for kind, title in (("card", "SHOP CARDS (kind card)"), ("voucher", "VOUCHERS FOR SALE (kind voucher)"),
                            ("booster", "BOOSTER PACKS (kind booster)")):
            got = [c for c in s["shop"] if c["kind"] == kind]
            if got:
                add(listing(title, got))
    if phase == "PACK_OPEN":
        add(listing("OPEN PACK: %s, choose %s" % (s.get("pack_name"), s.get("pack_choices")), s["pack"]))

    playing = phase == "SELECTING_HAND"
    if playing:
        need = max(s["target"] - s["score"], 0)
        add("BLIND: %s%s\n  score %s of %s: need %s more, about %s per hand | hands left %s | discards left %s" % (
            s["blind"], " - " + s["blind_desc"] if s.get("blind_desc") else "", s["score"], s["target"], need,
            -(-need // max(s["hands_left"], 1)), s["hands_left"], s["discards_left"]))
    if s.get("hand") and phase in ("SELECTING_HAND", "PACK_OPEN"):
        bell = playing and s.get("blind_key") == "bl_final_bell"
        add("HAND: " + "  ".join(card(c, bell and c.get("sel")) for c in s["hand"]))
    if playing and ctx.get("assist", True):
        best = hands.best_plays(s)[:ctx.get("best_plays", 5)]
        if best:
            by = {c["i"]: c for c in s["hand"]}
            add("BEST PLAYS (score before jokers)\n" + "\n".join("  %s: cards %s (%s) = %s" % (
                b["hand"], b["cards"], " ".join(code(by[i]) for i in b["cards"]), b["score"]) for b in best), 1)
        draws = hands.flush_draws(s, deck) if deck and s.get("discards_left") else []
        if draws and not any("Flush" in b["hand"] for b in best):
            add("FLUSH ODDS after one discard: " + "; ".join(
                "%s %d%% keeping %s" % (su, round(p * 100), idx) for su, idx, p in draws), 4)
    if playing and deck and ctx.get("deck_counts", True):
        add(deck_counts(deck), 4)
    add(actions(s))

    limit = ctx.get("max_prompt_tokens", 6000)
    while sum(tokens(t) for _, t in parts) > limit:
        worst = max(p for p, _ in parts)
        if worst == 0:
            break
        parts = [x for x in parts if x[0] != worst]
    return "\n\n".join(t for _, t in parts)


# --- reply -> command -------------------------------------------------------

ALIASES = {"leave_shop": "shop_next", "next": "shop_next", "leave": "shop_next", "skip_pack": "skip_booster",
           "play_blind": "select_blind", "play_hand": "play"}
ALLOWED = {
    "SELECTING_HAND": {"play", "discard", "use", "sell", "move"},
    "SHOP": {"buy", "reroll", "shop_next", "use", "sell", "move"},
    "PACK_OPEN": {"pick", "skip_booster", "use", "sell", "move"},
    "BLIND_SELECT": {"select_blind", "skip_blind", "reroll_boss", "use", "sell", "move"},
}


def number(v):
    m = re.search(r"\d+", str(v if v is not None else ""))
    return int(m.group()) if m else None


def card_list(raw, hand):
    """Accepts [1,3], "1,3" or card names like "KS"."""
    if raw is None:
        return []
    raw = raw if isinstance(raw, list) else re.split(r"[,\s]+", str(raw).strip("[] "))
    out = []
    for x in raw:
        x = str(x).strip().upper()
        if not x:
            continue
        if x.isdigit():
            i = int(x)
        else:
            i = next((c["i"] for c in hand if not c.get("facedown") and code(c) == x and c["i"] not in out), None)
        if i is None or not any(c["i"] == i for c in hand):
            raise ValueError("there is no card %s in your hand (cards are numbered 1-%d)" % (x, len(hand)))
        if i not in out:
            out.append(i)
    return out


def to_command(d, s):
    """Model's JSON -> bridge command. Raises ValueError with a message for the model."""
    a = str(d["action"]).strip().lower()
    a = ALIASES.get(a, a)
    ok = ALLOWED.get(s["phase"], set())
    if a not in ok:
        raise ValueError("action %r is not possible now; use one of: %s" % (a, ", ".join(sorted(ok))))
    cmd = {"action": a}
    if a in ("play", "discard"):
        cards = card_list(d.get("cards"), s["hand"])
        if not 1 <= len(cards) <= 5:
            raise ValueError("%s needs 1 to 5 cards, you gave %d" % (a, len(cards)))
        cmd["cards"] = ",".join(map(str, cards))
    elif a in ("use", "pick", "sell", "buy"):
        cmd["idx"] = number(d.get("idx", d.get("index")))
        if cmd["idx"] is None:
            raise ValueError('%s needs "idx"' % a)
        if a == "sell":
            cmd["area"] = "consumable" if "cons" in str(d.get("area")).lower() else "joker"
        if a == "buy":
            kind = str(d.get("kind") or "card").lower()
            cmd["kind"] = kind if kind in ("voucher", "booster") else "card"
            if str(d.get("use")).lower() in ("1", "true"):
                cmd["use"] = 1
        if a in ("use", "pick") and d.get("cards"):
            cmd["cards"] = ",".join(map(str, card_list(d["cards"], s.get("hand") or [])))
    elif a == "move":
        cmd.update(area="joker", **{"from": number(d.get("from")), "to": number(d.get("to"))})
        if "consum" in str(d.get("area")).lower() or "hand" in str(d.get("area")).lower():
            cmd["area"] = "hand" if "hand" in str(d["area"]).lower() else "consumable"
        if cmd["from"] is None or cmd["to"] is None:
            raise ValueError('move needs "from" and "to"')
    return cmd


REASONS = {
    "no_space": "no free slot; sell something first",
    "too_expensive": "you can't afford that",
    "no_shop_card": "nothing is for sale at that kind and idx",
    "cannot_use_now": "its conditions aren't met right now",
    "no_hand_cards": "that needs hand cards and you have none right now",
    "cannot_sell": "that can't be sold",
    "no_discards_left": "you have no discards left",
    "too_many_cards": "too many cards (a FORCED card counts towards the limit of 5)",
}


def explain(result):
    return "%s%s" % (result, " - " + REASONS[result] if result in REASONS else "")
