---
name: balatro-player
description: "Play Balatro on another machine through the Balatro Bridge HTTP API: play hands, shop, open booster packs, use consumables, start runs, switch profiles and read the collection. Use when asked to play, take over, check on or debug a Balatro run."
---

# Balatro Player

A Balatro game on someone's PC is exposed as a small HTTP API. You read JSON state,
send one or more moves, and get the new state back. There are no screenshots or clicks.

## Connect

The server runs inside the game, so it's up whenever the game is. Log in once. The client checks the
details and saves them, so later commands need nothing extra:

```bash
python3 scripts/client.py login http://<host-ip>:8765 <token>
python3 scripts/client.py state
```

Try `state` first: a login may already be saved. If it isn't, ask the human for the address and
token (the mod saves the token in `token.txt` in its folder on the game PC). **Don't add `export`
lines or the token to later commands.** Log in again only if you get `unauthorized` or the address changes.

`scripts/client.py` needs only Python 3 (on Windows use `python` or `uv run`). Run it with
`--help` for every command. To call the API directly, see `references/api.md`.

**Use the normal output, not `--json`.** It shows everything you need to play in about 15 lines, and
every action already prints the new state, so don't call `state` after one.

If your home folder is wiped between sessions, set `BALATRO_CONFIG` to a file that persists.

If the client reports `connection_failed`, `game_not_responding` or `STALE`, the game is closed, has
crashed, or the mod isn't loaded. Stop and tell the human instead of retrying.

## Ground rules

- **Check the profile first.** `state` shows the active profile. The other slots are
  probably the human's own saves, so only switch to or create a profile if you were told to.
- **Never use `force=1` on `newrun` without permission.** It throws away a saved run.
- **One player at a time.** There is one game. If the state changes without you acting, another
  agent or the human is playing: stop and ask.
- **Keep the token private.** The client's own saved login is fine; don't put it in
  other files, logs or messages.

## The loop

**Use as few turns as you can.** Each reply has everything for the next decision, so decide on all the
moves you're sure of and send them together. A round usually takes a few hands plus one shop visit.

| phase | what to do |
|---|---|
| `MAIN_MENU` | `continue` if `saved_game` is true, otherwise `newrun` |
| `BLIND_SELECT` | `next` to play the blind, `next skip` to take its tag instead |
| `SELECTING_HAND` | `play` or `discard`, with any `use` first: `do "use 1 3,4; play 1,2,3"` |
| `SHOP` | everything in one go: `do "sell 2; buy 1; buyuse 2; next"` |
| `PACK_OPEN` | `pick` until `pack_choices` runs out, or `skippack`. Carry on shopping in the same list: `do "pick 2; buy 1; next"` |
| `GAME_OVER` | the run is lost: report it, then `newrun` or `menu` if asked |

- **Winning a hand cashes out for you.** You land in the shop, with the score and the money earned in the reply.
- **`next` goes from the shop straight into the next blind.** The shop already lists the coming blinds, their
  boss effect and skip tags, so decide there.
- **Numbers start at 1 and come from the last state you saw.** They stay valid for the whole list, even
  after you sell or buy something. Items you gain are numbered after the ones you had.
- **A list stops early** if a move fails, or if something appears that you haven't seen: a pack, a reroll or
  new cards. The reply says what was done and what wasn't. So put `reroll` and `buy booster:1` last.
- **A shop visit is 1 turn, plus 1 for each pack or reroll.** Picking from a pack shows nothing new, so never
  send a last `pick` alone. With two packs, that's three turns:
  1. `do "sell 1; buy 2; buy booster:1"`
  2. `do "pick 3; buy booster:1"`. The first pack is gone, so use the numbers in the shop list shown with this one
  3. `do "pick 1; next"`
- To reroll the boss (needs a voucher), leave with `shopnext`, then `rerollboss`.

If `OVERLAY` shows `win`, you beat the run: `dismiss` continues into endless mode, `menu` leaves.
Unlock popups close by themselves. If `popup` shows, the human probably has a menu open: ask before you `dismiss` it.

If a move isn't `ok`, that move did nothing. Read the reason, look at the state, and choose again.
`busy:...` means animations ran long: wait a second and retry.

## Playing a hand

Score = chips x mult. Only cards that are part of the poker hand score. Extra cards add nothing,
though playing them does cycle them out of your hand.

1. `best hands` lists the strongest way to play each hand type, with its score **before jokers**. A lower
   one can win if your jokers favour it. `BLOCKED` ones score nothing against this boss.
2. `left to draw` shows what's still in the deck, which tells you if a flush or straight is worth chasing.
3. Work out what you need: (target - score) / hands left. If a play wins now, take it.
4. Discard towards a better hand while discards remain. Unused discards are usually worth nothing.
5. Read every joker's `desc`. The text includes current values for scaling jokers.

Jokers trigger left to right, so put +chips and +mult jokers left and xMult jokers right:
`move joker 4 1`. Blueprint copies the joker to its right; Brainstorm copies the leftmost.

Cards shown as `??` are face down because of a boss blind. Nobody can see them until played.

## Consumables and packs

- Buying a tarot, planet or spectral puts it in a consumable slot. Use it later with `use 1`.
  `buyuse 2` buys and uses it in one go, which also works with full slots.
- Items marked `{needs 1-2 hand cards}` need targets: `use 1 3,4`. Outside a round you have no
  hand, so these only work while selecting a hand or inside a Tarot or Spectral pack.
- `buy booster:1` opens the pack straight away. In a Tarot or Spectral pack you're dealt a hand, so
  you can target cards: `pick 2 1,5`.
- Picked tarots, planets and spectrals are used immediately. Jokers need a free slot. Standard Pack
  cards join your deck.
- Death turns the **left** selected card into the **right** one. Use `move hand FROM TO` to arrange them.

## Shop and economy

- You earn $1 interest per $5 held at the end of a round, normally up to $5 at $25. Once
  you're stable, try to stay at $25 or more.
- Early on you need mult. Get a joker or two in ante 1, then look for scaling and xMult jokers.
- Planet cards permanently level a hand type. Pick one or two hand types and commit to them.
- Vouchers last the whole run and are applied as soon as you buy them.
- Rerolls get more expensive within the same shop.
- Skipping a blind gives a tag but loses that blind's cash and its shop. Default to playing.
- Read the boss's `desc` at the start of each ante and prepare for it.

## Collection and profiles

- `collection` summarises what's discovered and unlocked, plus career stats.
- `collection joker undiscovered` lists items to look for. `collection deck locked` shows how to
  unlock each one. Sets: joker, tarot, planet, spectral, voucher, deck, booster, edition,
  enhancement, seal, tag, blind, stake, challenge.
- Seeded and challenge runs don't count towards discoveries or unlocks.
- From the main menu, `newprofile NAME` uses the first empty slot. It never overwrites a profile.
  There is no way to delete a profile through this API.

For all state fields, actions, errors, and tables of hands, enhancements, editions and seals, read
`references/api.md`.
