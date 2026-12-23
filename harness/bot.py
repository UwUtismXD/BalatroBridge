"""Simple rule-based player. Steps in when the LLM can't give a legal move, and is the --bot baseline."""
import hands


def decide(s, stuck=False):
    """A move for this state. With stuck=True, one that is sure to move the game on."""
    phase = s["phase"]
    if phase == "BLIND_SELECT":
        return {"action": "select_blind"}
    if phase == "SHOP":
        return {"action": "shop_next"} if stuck else shop(s)
    if phase == "PACK_OPEN":
        return {"action": "skip_booster"} if stuck else pack(s)
    return hand(s, stuck)


def csv(idx):
    return ",".join(str(i) for i in idx)


def hand(s, stuck):
    options = hands.best_plays(s)
    if not options:  # everything is face down
        return {"action": "play", "cards": csv(range(1, min(5, len(s["hand"])) + 1))}
    best = options[0]
    need = (s["target"] - s["score"]) / max(s["hands_left"], 1)
    if stuck or best["score"] >= need or not s["discards_left"]:
        return {"action": "play", "cards": csv(best["cards"])}
    keep = set(best["cards"]) if best["hand"] != "High Card" else set()
    for suit in hands.SUITS:
        same = [c["i"] for c in s["hand"] if c.get("suit") == suit]
        if len(same) >= 4 and best["score"] < 300:
            keep = set(same)
    forced = [c["i"] for c in s["hand"] if c.get("sel")] if s.get("blind_key") == "bl_final_bell" else []
    junk = sorted((c for c in s["hand"] if c["i"] not in keep and c["i"] not in forced),
                  key=lambda c: c.get("nominal", 0))
    drop = (forced + [c["i"] for c in junk])[:5]
    return {"action": "discard", "cards": csv(drop)} if drop else {"action": "play", "cards": csv(best["cards"])}


def shop(s):
    cash, room = s["spendable"], s["joker_slots"] - len(s["jokers"])
    for c in s["shop"]:
        if c["kind"] == "card" and c.get("cost", 99) <= cash:
            if c.get("set") == "Joker" and room > 0:
                return {"action": "buy", "kind": "card", "idx": c["i"]}
            if c.get("set") == "Planet":
                return {"action": "buy", "kind": "card", "idx": c["i"], "use": 1}
    return {"action": "shop_next"}


def pack(s):
    room = s["joker_slots"] - len(s["jokers"])
    for c in s["pack"]:
        if not c.get("targets") and (c.get("set") != "Joker" or room > 0) and c.get("set") != "Spectral":
            return {"action": "pick", "idx": c["i"]}
    return {"action": "skip_booster"}
