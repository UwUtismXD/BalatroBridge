#!/usr/bin/env python3
"""Command-line client for a Balatro Bridge server (standard library only).

First time only (checks the details, then saves them for every later command):
  login URL TOKEN                e.g. login http://192.168.1.50:8765 abc123
  logout                         forget the saved details

They are saved in ~/.config/balatro-player.json (set BALATRO_CONFIG to use another file).
BALATRO_URL and BALATRO_TOKEN environment variables override the saved values.
The token is in token.txt, which the mod creates in its folder on the game PC.

Playing (nearly everything you need):
  state                          current game state
  play 1,3,5                     a winning hand also cashes out and opens the shop
  discard 2,4
  next                           leave the shop and start the next blind
  next skip                      leave the shop and skip that blind for its tag
  do "MOVE; MOVE; ..."           several moves at once, e.g. do "sell 1; buy 2; next"

Shop:
  buy 1 | voucher:1 | booster:1            buyuse 2 (buy a consumable and use it)
  sell 1 | consumable:1                    reroll

Consumables, packs and order:
  use IDX [CARDS]    e.g. use 1 3,4
  pick IDX [CARDS]   e.g. pick 2 1,5       skippack
  move AREA FROM TO  (AREA: joker, consumable, hand)

In a list, numbers keep meaning what they mean in the last state you saw, even after a sale or
purchase. Items you gain are numbered after the ones you had. The list stops if a move fails or
something new appears (a pack, a reroll, new cards), and the rest isn't played.

Rarely needed:
  select 1,3 (preview a hand)    sort rank|suit
  shopnext (leave the shop without starting the blind)    blind    skip    rerollboss    cashout
  deck                           every card left in the deck
  wait PHASE[,PHASE] [--timeout N]
  collection [SET] [FILTER]      e.g. collection joker undiscovered
  profiles                       the three profile slots

Runs and profiles:
  newrun [deck=blue] [stake=1] [seed=ABC123] [challenge=ID] [force=1]
  continue        menu             dismiss (win screen / popups)
  loadprofile SLOT                 newprofile NAME [SLOT]

Anything else:  raw ACTION [key=value ...]   (does only that action, and never cashes out for you)
The normal output has everything needed to play. For scripts, add --json (compact, empty
fields left out) or --json-full (every field, very long).
"""
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

CONFIG = os.environ.get("BALATRO_CONFIG") or os.path.join(os.path.expanduser("~"), ".config", "balatro-player.json")


def load_config():
    try:
        with open(CONFIG, "r", encoding="utf-8") as f:
            cfg = json.load(f)
        return cfg if isinstance(cfg, dict) else {}
    except (OSError, ValueError):
        return {}


_cfg = load_config()
URL = (os.environ.get("BALATRO_URL") or _cfg.get("url") or "http://127.0.0.1:8765").rstrip("/")
TOKEN = os.environ.get("BALATRO_TOKEN") or _cfg.get("token") or ""
SUITS = {"Spades": "S", "Hearts": "H", "Clubs": "C", "Diamonds": "D"}


def call(method, path, body=None, timeout=70):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(URL + path, data=data, method=method)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    if TOKEN:
        req.add_header("Authorization", "Bearer " + TOKEN)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            return json.loads(e.read().decode("utf-8"))
        except Exception:
            return {"error": "http_%d" % e.code}
    except Exception as e:
        return {"error": "connection_failed", "detail": str(e), "url": URL}


# --- saved login ------------------------------------------------------------

def login(args):
    global URL, TOKEN
    if len(args) != 2:
        print("usage: login URL TOKEN")
        return 2
    URL, TOKEN = args[0].rstrip("/"), args[1].strip()
    if "://" not in URL:
        URL = "http://" + URL
    r = call("GET", "/state", timeout=10)
    # no_state means the token was accepted but the game isn't running, which is fine here.
    if "error" in r and r["error"] != "no_state":
        show_error(r)
        print("Nothing saved.")
        return 1
    os.makedirs(os.path.dirname(os.path.abspath(CONFIG)), exist_ok=True)
    tmp = CONFIG + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump({"url": URL, "token": TOKEN}, f, indent=1)
    os.replace(tmp, CONFIG)
    print("Connected to %s. Login saved to %s" % (URL, CONFIG))
    for k in ("BALATRO_URL", "BALATRO_TOKEN"):
        if os.environ.get(k):
            print("Note: %s is set in this shell and overrides the saved value. Unset it." % k)
    return 0


def logout():
    try:
        os.remove(CONFIG)
        print("Saved login removed.")
    except FileNotFoundError:
        print("No saved login.")
    return 0


# --- printing ---------------------------------------------------------------

def extras(c):
    tags = []
    if c.get("sel"):
        tags.append("SEL")
    if c.get("debuff"):
        tags.append("debuffed")
    if c.get("enh") and c["enh"] != "c_base":
        tags.append(c["enh"])
    for k in ("edition", "seal"):
        if c.get(k):
            tags.append(c[k])
    tags += c.get("stickers") or []
    return "[" + ",".join(tags) + "]" if tags else ""


def fmt_card(c):
    if c.get("facedown"):
        return "%s:??" % c.get("i")
    return "%s:%s%s%s" % (c.get("i"), c.get("value", "?"), SUITS.get(c.get("suit", ""), "?"), extras(c))


def fmt_item(c, prefix=""):
    if c.get("facedown"):
        return "  %s%s: (face down)" % (prefix, c.get("i"))
    out = "  %s%s: %s%s" % (prefix, c.get("i"), c.get("name"), extras(c))
    if c.get("cost") is not None:
        out += " $%s" % c["cost"]
    if c.get("sell") is not None:
        out += " (sells $%s)" % c["sell"]
    if c.get("targets"):
        out += " {needs %s-%s hand cards}" % (c["targets"]["min"], c["targets"]["max"])
    if c.get("desc"):
        out += " - " + c["desc"]
    return out


def show_error(r):
    print("ERROR:", r.get("error"), r.get("hint") or r.get("detail") or "")
    if r.get("error") in ("unauthorized", "connection_failed"):
        print("Using %s, %s. To change it: login URL TOKEN" % (URL, "with a token" if TOKEN else "no token set"))


def show_moves(r):
    """What a list of moves did, and which moves weren't played."""
    for m in r.get("moves") or []:
        print("- %s: %s%s" % (m.get("move"), m.get("result"), " (%s)" % m["note"] if m.get("note") else ""))
    if r.get("not_done"):
        print("NOT PLAYED: the last %s move(s). Look at the new state and decide again." % r["not_done"])


def show_draw_pile(cards):
    suits = []
    for suit in ("Spades", "Hearts", "Clubs", "Diamonds"):
        got = [c for c in cards if c.get("suit") == suit]
        suits.append("%s(%d) %s" % (SUITS[suit], len(got), " ".join(
            {"Jack": "J", "Queen": "Q", "King": "K", "Ace": "A"}.get(c["value"], c["value"]) + extras(c) for c in got)))
    print("left to draw: " + " | ".join(suits))


DUPLICATES = ("consumeables", "hands_max")


def slim(v):
    """Drop empty and false fields, old duplicate names, and noise on plain playing cards."""
    if isinstance(v, list):
        return [slim(x) for x in v]
    if not isinstance(v, dict):
        return v
    out = {k: slim(x) for k, x in v.items() if k not in DUPLICATES}
    if "suit" in out:
        for k in ("name", "set", "key", "nominal"):
            out.pop(k, None)
        if out.get("enh") == "c_base":
            del out["enh"]
    return {k: x for k, x in out.items() if x not in ("", None, [], {}) and x is not False}


def show(s):
    if "error" in s and "phase" not in s:
        return show_error(s)
    flags = "".join([
        " BUSY:" + s["busy"] if s.get("busy") else "",
        " OVERLAY:" + s["overlay"] if s.get("overlay") else "",
        " STALE" if s.get("stale") else "",
        " TIMED_OUT" if s.get("timed_out") else "",
    ])
    p = s.get("profile") or {}
    print("result=%s phase=%s%s profile=%s:%s" % (s.get("result") or "-", s.get("phase"), flags, p.get("slot"), p.get("name")))
    if s.get("money") is None:
        print("saved_game=%s" % s.get("saved_game"))
        return
    print("%s stake=%s ante=%s/%s round=%s money=$%s jokers=%s/%s consumables=%s/%s deck=%s/%s" % (
        s.get("deck"), s.get("stake"), s.get("ante"), s.get("win_ante"), s.get("round"), s.get("money"),
        len(s.get("jokers") or []), s.get("joker_slots"), len(s.get("consumables") or []), s.get("consumable_slots"),
        s.get("deck_left"), s.get("deck_total")))
    if s.get("blind"):
        print("blind=%s score=%s/%s hands=%s discards=%s %s" % (
            s["blind"], s.get("score"), s.get("target"), s.get("hands_left"), s.get("discards_left"), s.get("blind_desc") or ""))
    if s.get("hand_levels"):
        lv = sorted(s["hand_levels"].items(), key=lambda kv: -kv[1]["chips"] * kv[1]["mult"])
        print("levels: " + ", ".join("%s L%s %sx%s" % (k, h["level"], h["chips"], h["mult"]) for k, h in lv))
    if s.get("hand"):
        print("hand: " + "  ".join(fmt_card(c) for c in s["hand"]))
    if s.get("best_hands"):
        print("best hands (score before jokers): " + "; ".join("%s %s = %s%s" % (
            b["hand"], ",".join(map(str, b["cards"])), b["score"], " BLOCKED BY THE BLIND" if b.get("blocked") else "")
            for b in s["best_hands"]))
    if s.get("draw_pile"):
        show_draw_pile(s["draw_pile"])
    if s.get("selected"):
        x = s["selected"]
        print("selected: %s lvl %s = %s x %s, scoring cards %s%s" % (
            x.get("hand"), x.get("level"), x.get("chips"), x.get("mult"), x.get("scoring"),
            "  ** BLOCKED BY THE BLIND, SCORES 0 **" if x.get("blocked_by_blind") else ""))
    for key in ("jokers", "consumables"):
        if s.get(key):
            print(key + ":")
            for c in s[key]:
                print(fmt_item(c))
    if s.get("pack"):
        print("pack: %s, choose %s" % (s.get("pack_name"), s.get("pack_choices")))
        for c in s["pack"]:
            print(fmt_item(c))
    if s.get("shop") or s.get("shop_waiting"):
        print("%s (reroll $%s, %s free):" % ("shop" if s.get("shop") else "shop, open again after this pack",
                                             s.get("reroll_cost"), s.get("free_rerolls")))
        for c in s.get("shop") or s["shop_waiting"]:
            print(fmt_item(c, c["kind"] + ":"))
    # Reminders at the moment they matter: agents tend to forget they can combine moves.
    if s.get("shop_waiting"):
        print('TIP: add your next moves to the last pick, e.g. do "pick 1; next" or do "pick 1; buy booster:1"')
    elif s.get("shop"):
        print('TIP: send the whole visit at once, e.g. do "sell 1; buy 2; next". A pack goes last: do "buy 2; buy booster:1"')
    if s.get("blind_choices") and s.get("phase") in ("BLIND_SELECT", "SHOP", "PACK_OPEN"):
        print("blinds (next: %s):" % (s.get("next_blind") or s.get("blind_on_deck")))
        for k in ("Small", "Big", "Boss"):
            b = s["blind_choices"].get(k)
            if b:
                tag = b.get("skip_tag")
                print("  %s: %s, %s chips, $%s [%s] %s%s" % (
                    k, b["name"], b["chips"], b["dollars"], b["state"], b.get("desc") or "",
                    " | skip tag: %s - %s" % (tag["name"], tag["desc"]) if tag else ""))
    if s.get("vouchers"):
        print("vouchers: " + ", ".join(s["vouchers"]))
    if s.get("tags"):
        print("tags: " + ", ".join(t["name"] for t in s["tags"]))


def show_collection(d):
    for name, s in d.get("sets", {}).items():
        print("%s: %s total%s%s" % (
            name, s["total"],
            ", %s discovered" % s["discovered"] if "discovered" in s else "",
            ", %s unlocked" % s["unlocked"] if "unlocked" in s else ""))
        for it in s.get("items") or []:
            state = "LOCKED" if it.get("unlocked") is False else "undiscovered" if it.get("discovered") is False else ""
            print("  %s (%s)%s%s" % (it.get("name"), it.get("key"), " " + state if state else "",
                                     " - " + it["desc"] if it.get("desc") else ""))


def show_profiles(d):
    for p in d.get("profiles", []):
        if p.get("empty"):
            print("%s: (empty)" % p["slot"])
        else:
            disc = p.get("discovered") or {}
            print("%s: %s%s wins=%s losses=%s discovered=%s/%s saved_run=%s" % (
                p["slot"], p.get("name"), " (active)" if p.get("active") else "", p.get("wins"), p.get("losses"),
                disc.get("done", "?"), disc.get("of", "?"), p.get("saved_game")))


def show_deck(d):
    print("%s of %s cards left in the deck" % (d.get("left"), d.get("total")))
    if d.get("facedown_in_hand"):
        print("(%s face-down hand cards are counted among these)" % d["facedown_in_hand"])
    for suit in ("Spades", "Hearts", "Clubs", "Diamonds"):
        cards = [c for c in d.get("cards", []) if c.get("suit") == suit and c.get("in_deck")]
        print("%-9s %2d: %s" % (suit, len(cards), " ".join(c["value"] + extras(c) for c in cards)))


# --- command line -> request --------------------------------------------------

SIMPLE = {
    "skip": "skip_blind", "rerollboss": "reroll_boss", "cashout": "cash_out", "shopnext": "shop_next",
    "reroll": "reroll", "skippack": "skip_booster", "continue": "continue_run", "menu": "menu", "dismiss": "dismiss",
}


def parse_list(text):
    """The moves in "sell 1; buy 2; next". Raises ValueError with the part that isn't a move."""
    moves = []
    for part in filter(None, (p.strip() for p in text.split(";"))):
        try:
            parsed = parse(part.split())
        except IndexError:
            parsed = None
        if not parsed or parsed[0] != "action":
            raise ValueError(part)
        moves.append(parsed[1])
    return moves


def parse(args):
    """Return ("query", name, params) or ("action", body). Raises IndexError on missing arguments."""
    cmd, rest = args[0].lower(), args[1:]
    if cmd in ("deck", "profiles"):
        return ("query", cmd, {})
    if cmd == "collection":
        return ("query", cmd, dict(zip(("set", "filter"), rest)))
    if cmd in SIMPLE:
        return ("action", {"action": SIMPLE[cmd]})
    if cmd == "next":
        return ("action", {"action": "next", "skip": 1} if rest and rest[0].lower() == "skip" else {"action": "next"})
    if cmd in ("play", "discard", "select"):
        return ("action", {"action": cmd, "cards": rest[0]})
    if cmd == "sort":
        return ("action", {"action": "sort", "by": rest[0] if rest else "rank"})
    if cmd == "move":
        return ("action", {"action": "move", "area": rest[0], "from": rest[1], "to": rest[2]})
    if cmd == "blind":
        body = {"action": "select_blind"}
        if rest:
            body["blind"] = rest[0]
        return ("action", body)
    if cmd == "buy":
        kind, _, idx = rest[0].rpartition(":")
        return ("action", {"action": "buy", "kind": kind or "card", "idx": idx})
    if cmd == "buyuse":
        return ("action", {"action": "buy", "kind": "card", "idx": rest[0].rpartition(":")[2], "use": 1})
    if cmd == "sell":
        area, _, idx = rest[0].rpartition(":")
        return ("action", {"action": "sell", "area": area or "joker", "idx": idx})
    if cmd in ("use", "pick"):
        body = {"action": cmd, "idx": rest[0]}
        if len(rest) > 1:
            body["cards"] = rest[1]
        return ("action", body)
    if cmd == "loadprofile":
        return ("action", {"action": "load_profile", "slot": rest[0]})
    if cmd == "newprofile":
        body = {"action": "create_profile", "name": rest[0]}
        if len(rest) > 1:
            body["slot"] = rest[1]
        return ("action", body)
    if cmd in ("newrun", "raw"):
        body = {"action": "new_run" if cmd == "newrun" else rest[0]}
        for a in rest if cmd == "newrun" else rest[1:]:
            k, _, v = a.partition("=")
            body[k] = v
        return ("action", body)
    return None


SHOWERS = {"collection": show_collection, "profiles": show_profiles, "deck": show_deck}


def main(argv, request=None):
    """request(kind, name_or_body, params) can be swapped out; bridge.py does this to skip HTTP."""
    args = argv[1:]
    full = "--json-full" in args
    as_json = full or "--json" in args
    args = [a for a in args if a not in ("--json", "--json-full")]
    timeout = 20.0
    if "--timeout" in args:
        i = args.index("--timeout")
        timeout = float(args[i + 1])
        del args[i:i + 2]
    if not args or args[0] in ("-h", "--help", "help"):
        print(__doc__)
        return 0

    if args[0].lower() == "login":
        return login(args[1:])
    if args[0].lower() == "logout":
        return logout()

    def http(kind, what, params=None):
        if kind == "state":
            return call("GET", "/state" + ("?" + urllib.parse.urlencode(params) if params else ""))
        if kind == "query":
            return call("GET", "/" + what + ("?" + urllib.parse.urlencode(params) if params else ""))
        return call("POST", "/action", what)

    # The server plays lists of moves and passes empty screens. bridge.py talks to the mod's files, which can't.
    turns = request is None
    request = request or http
    cmd = args[0].lower()
    shower = show
    if cmd in ("state", "show"):
        r = request("state", None, {"info": 1} if turns else None)
    elif cmd == "wait":
        r = request("state", None, {"wait_phase": args[1] if len(args) > 1 else "SELECTING_HAND", "timeout": int(timeout),
                                    **({"info": 1} if turns else {})})
    elif cmd in ("do", "next") and not turns:
        print("%r needs the mod's server; use client.py" % cmd)
        return 2
    else:
        try:
            if cmd == "do":
                moves = parse_list(" ".join(args[1:]))
                parsed = ("action", {"moves": moves}) if moves else None
            else:
                parsed = parse(args)
                if turns and cmd != "raw" and parsed and parsed[0] == "action":
                    parsed[1]["auto"] = True
        except ValueError as e:
            print("not a move: %r. Nothing was played; run with --help" % str(e))
            return 2
        except IndexError:
            print("missing argument for %r; run with --help" % cmd)
            return 2
        if parsed is None:
            print("unknown command %r; run with --help" % cmd)
            return 2
        if parsed[0] == "query":
            r = request("query", parsed[1], parsed[2])
            shower = SHOWERS[parsed[1]]
        else:
            r = request("action", parsed[1])
            if not as_json and "state" in r:
                show_moves(r)
                r = dict(r["state"], result=r.get("result"))
    if full:
        print(json.dumps(r, indent=1, ensure_ascii=False))
    elif as_json:
        print(json.dumps(slim(r), ensure_ascii=False, separators=(",", ":")))
    elif "error" in r:
        show_error(r)
    else:
        shower(r)
    ok = "error" not in r and r.get("result", "ok") in ("ok", "", None)
    return 0 if ok or shower is show and cmd in ("state", "show", "wait") and "error" not in r else 1


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main(sys.argv))
