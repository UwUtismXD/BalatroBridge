---
name: balatro-player
description: "Play Balatro on another machine through the Balatro Bridge HTTP API: play hands, shop, open booster packs, use consumables, start runs, switch profiles and read the collection. Use when asked to play, take over, check on or debug a Balatro run."
---

# Balatro Player

A Balatro game on someone's PC is exposed as a small HTTP API. You read JSON state,
send one action, and get the new state back. There are no screenshots or clicks.

## Connect

The server runs inside the game, so it's up whenever the game is. Ask the human for the address and
token if you don't have them (the mod saves the token in `token.txt` in its folder on the game PC):

```bash
export BALATRO_URL=http://<host-ip>:8765
export BALATRO_TOKEN=<token>
python3 scripts/client.py state
```

`scripts/client.py` needs only Python 3 (on Windows use `python` or `uv run`). Run it with
`--help` for every command, or add `--json` for the raw data. To call the API directly, see
`references/api.md`.

If the client reports `connection_failed`, `game_not_responding` or `STALE`, the game is closed, has
crashed, or the mod isn't loaded. Stop and tell the human instead of retrying.

## Ground rules

- **Check the profile first.** `state` shows the active profile. The other slots are
  probably the human's own saves, so only switch to or create a profile if you were told to.
- **Never use `force=1` on `newrun` without permission.** It throws away a saved run.
- **One player at a time.** There is one game. If the state changes without you acting, another
  agent or the human is playing: stop and ask.
- **Keep the token private.** Don't put it in logs, files or messages.

## The loop

An action's reply normally arrives after the animations finish, so its state is ready to use.
Decide from `phase`:

| phase | what to do |
|---|---|
| `MAIN_MENU` | `continue` if `saved_game` is true, otherwise `newrun` |
| `BLIND_SELECT` | read the boss and skip tags, then `blind` or `skip` |
| `SELECTING_HAND` | `use` consumables, `discard`, or `play` |
| `ROUND_EVAL` | `cashout` |
| `SHOP` | `buy`, `sell`, `use`, `reroll`, then `shopnext` |
| `PACK_OPEN` | `pick` until `pack_choices` runs out, or `skippack` |
| `GAME_OVER` | the run is lost: report it, then `newrun` or `menu` if asked |

If `OVERLAY` shows:

- `win`: you beat the run. `dismiss` continues into endless mode, `menu` leaves.
- `popup`: usually an unlock message. `dismiss` it.
- `game_over`: see the table.

**Indexes start at 1 and shift after every action.** Always take them from the latest state.

If a result isn't `ok`, nothing was done. Read the reason, look at the state, and choose again.
`busy:...` means animations ran long: wait a second and retry.

## Playing a hand

Score = chips x mult. Only cards that are part of the poker hand score. Extra cards add nothing,
though playing them does cycle them out of your hand.

1. Compare options using `hand_levels` (your current chips and mult for each hand type).
2. Unsure what a set of cards counts as? `select 1,3,5` previews the hand without playing it.
   It also warns if the boss blind would block that hand.
3. `deck` shows what's left to draw, which tells you if a flush or straight is worth chasing.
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
