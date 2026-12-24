# Balatro Bridge API reference (bridge 2.2)

Contents: requests, actions, errors, state fields, game tables.

## Requests

All requests except `/health` need `Authorization: Bearer <token>` (or `X-API-Key: <token>`).

| request | returns |
|---|---|
| `GET /health` | `{"ok": true, "game_responding": bool}` |
| `GET /state` | current state |
| `GET /state?wait_phase=SHOP,ROUND_EVAL&timeout=20` | waits (max 30s) for one of the phases; `timed_out` is true if it gave up |
| `GET /collection?set=joker&filter=undiscovered` | collection. Without `set`: totals and career stats only. Filters: `discovered`, `undiscovered`, `locked` |
| `GET /profiles` | the three profile slots |
| `GET /deck` | every card you own; `in_deck` says whether it can still be drawn. Not in draw order |
| `POST /action` | body `{"action": "...", ...params}`, returns `{"result": "...", "state": {...}}` |
| `POST /action` | body `{"moves": [{"action": "...", ...}, ...]}`: up to 20 moves in one request, see below |

Add `info=1` to `/state` for `best_hands` and `draw_pile`. Lists of moves always include them.

`POST /action` waits for animations before replying (up to about a minute). Set your HTTP timeout to 70s,
or send `"wait": false` for an immediate reply and poll `/state` until `busy` is empty.

## Lists of moves

```json
{"moves": [{"action": "sell", "idx": 1}, {"action": "buy", "idx": 2}, {"action": "next"}]}
```

returns

```json
{"result": "ok", "not_done": 0, "state": {},
 "moves": [{"move": "sell 1", "result": "ok"}, {"move": "buy 2", "result": "ok"}, {"move": "next", "result": "ok"}]}
```

- Numbers mean what they meant when the list started. Items gained on the way are numbered after those.
- `next` works only here. It leaves the shop and starts the next blind, or skips it with `"skip": 1`.
- Cashing out and closing unlock popups happen by themselves.
- One action with `"auto": true` is treated as a list of one. Without it, an action does only what it says.
- The list stops at the first move that fails, and `result` is its reason. It also stops with `stopped:<why>`
  when something new appears: `new_cards`, a phase like `PACK_OPEN`, `overlay_win`, or `out_of_time`.
  `not_done` counts the moves that weren't played.
- A move's `note` has the score of a hand and the money cashed out.

## Actions

| action | params | phase | client command |
|---|---|---|---|
| `play` | `cards="1,3,5"` | SELECTING_HAND | `play 1,3,5` |
| `discard` | `cards` | SELECTING_HAND | `discard 2,4` |
| `select` | `cards` (empty clears) | SELECTING_HAND, PACK_OPEN | `select 1,3` |
| `sort` | `by=rank` or `suit` | when holding a hand | `sort suit` |
| `move` | `area=joker/consumable/hand`, `from`, `to` | any | `move joker 4 1` |
| `select_blind` | | BLIND_SELECT | `blind` |
| `skip_blind` | | BLIND_SELECT, not the boss | `skip` |
| `reroll_boss` | costs $10, needs Director's Cut or Retcon | BLIND_SELECT | `rerollboss` |
| `cash_out` | | ROUND_EVAL | `cashout` |
| `shop_next` | | SHOP | `shopnext` |
| `reroll` | | SHOP | `reroll` |
| `buy` | `kind=card/voucher/booster`, `idx`, optional `use=1` | SHOP | `buy booster:1`, `buyuse 2` |
| `sell` | `area=joker/consumable`, `idx` | any | `sell 1`, `sell consumable:1` |
| `use` | `idx`, `cards` if it needs targets | any | `use 1 3,4` |
| `pick` | `idx`, `cards` if it needs targets | PACK_OPEN | `pick 2 1,5` |
| `skip_booster` | | PACK_OPEN | `skippack` |
| `dismiss` | | win screen or popup | `dismiss` |
| `menu` | leaves the run; it stays saved | in a run | `menu` |
| `continue_run` | | MAIN_MENU | `continue` |
| `new_run` | `deck`, `stake` (1-8), `seed`, `challenge`, `force=1` | MAIN_MENU, GAME_OVER | `newrun deck=blue stake=2` |
| `load_profile` | `slot` | MAIN_MENU | `loadprofile 3` |
| `create_profile` | `name`, optional `slot` | MAIN_MENU | `newprofile Hermes` |

`idx` is the `i` value from the matching list, and shop kinds are numbered separately.
`new_run` defaults to Red Deck, stake 1.

`menu` saves at the last checkpoint, such as the start of the current hand. An opened pack may reopen.

## Results

`ok`, or a reason (nothing was done):

| result | meaning |
|---|---|
| `busy:<why>` | animations still running after 10s; retry |
| `overlay_open:win/popup/game_over` | deal with the overlay first |
| `wrong_state`, `not_shop`, `not_blind_select`, `not_round_eval`, `no_pack`, `not_main_menu` | wrong phase |
| `no_cards`, `bad_card_index:N`, `too_many_cards`, `no_hand_cards` | card selection problem |
| `needs_targets:1-2` | the card needs that many hand cards selected |
| `cannot_use_now` | conditions not met, e.g. no free slot or no valid joker |
| `no_space` | no free joker or consumable slot |
| `too_expensive`, `no_shop_card`, `cannot_sell` | shop problem (`cannot_sell` includes eternal jokers) |
| `stopped:...` | the moves so far worked, but something new appeared. The rest of the list wasn't played |
| `already_gone:...` | an earlier move in the list used up that card |
| `cannot_leave:PHASE`, `cannot_skip_boss` | `next` isn't possible here |
| `cannot_play`, `cannot_discard`, `no_discards_left` | the game has that button disabled |
| `saved_game_exists:...` | continue it, or get permission to use `force=1` |
| `deck_locked`, `stake_locked`, `challenge_locked` | not unlocked on this profile |
| `empty_slot:...`, `slot_in_use`, `no_free_slot`, `needs_name` | profile problem |
| `err:...` | a bug in the mod: report it to the human with the text |

HTTP errors look like `{"error": "...", "hint": "..."}`: 401 bad token, 400 bad request,
503 game still loading or another action in progress. No connection at all means the game is closed.

## State fields

**General:** `phase`, `busy` (empty when ready), `overlay` (`""`, `win`, `popup`, `game_over`),
`result` (last action), `profile` `{slot, name}`, `saved_game` (main menu only), `stale` (game not updating).

**Run:** `deck`, `stake`, `seed`, `seeded`, `challenge`, `ante`, `win_ante`, `won`, `round`, `money`,
`spendable` (money including allowed debt), `vouchers[]`, `tags[]`, `joker_slots`, `consumable_slots`,
`hand_size`, `deck_left`, `deck_total`, `hand_levels` `{hand: {level, chips, mult, played}}`.

**Round:** `blind`, `blind_desc`, `score`, `target`, `hands_left`, `discards_left`,
`selected` `{hand, level, chips, mult, scoring[], blocked_by_blind}` for the highlighted cards.
`selected` shows base values before card chips and jokers.

**Extra info for players:** `best_hands[]` `{hand, cards[], score, blocked}`, best first, scored before jokers.
`draw_pile[]`: the cards left to draw, not in draw order.

**Blinds:** `next_blind`, `blind_on_deck` (only right on the blind screen), `can_reroll_boss`, `blind_choices.{Small,Big,Boss}`
`{name, chips, dollars, desc, state, skip_tag}`.

**Card lists:**

- `hand[]`: `i, value, suit, nominal, enh, edition, seal, debuff, sel`, plus `bonus_chips` if any.
  Face-down cards only have `facedown: true`.
- `jokers[]`, `consumables[]`: `i, name, key, set, desc, edition, stickers[], sell, debuff, targets`
- `shop[]`: the same plus `kind` and `cost`. Also `reroll_cost`, `free_rerolls`.
- `pack[]`: the same, or playing-card fields in a Standard Pack. Also `pack_name`, `pack_choices`,
  and `shop_waiting[]` if the shop is still open behind the pack.

`desc` is the game's own text with current values. It can be empty while `busy` is set.

## Game tables

Level 1 hands (`hand_levels` has the current values):

| hand | chips x mult | | hand | chips x mult |
|---|---|---|---|---|
| High Card | 5 x 1 | | Full House | 40 x 4 |
| Pair | 10 x 2 | | Four of a Kind | 60 x 7 |
| Two Pair | 20 x 2 | | Straight Flush | 100 x 8 |
| Three of a Kind | 30 x 3 | | Five of a Kind | 120 x 12 |
| Straight | 30 x 4 | | Flush House | 140 x 14 |
| Flush | 35 x 4 | | Flush Five | 160 x 16 |

Card chips: 2-10 face value, J/Q/K 10, Ace 11. Aces are high or low in straights.

| enhancement | effect | | edition | effect |
|---|---|---|---|---|
| `m_bonus` | +30 chips | | `foil` | +50 chips |
| `m_mult` | +4 mult | | `holo` | +10 mult |
| `m_wild` | counts as every suit | | `polychrome` | x1.5 mult |
| `m_glass` | x2 mult, 1 in 4 chance to break | | `negative` | +1 slot of its type |
| `m_steel` | x1.5 mult while held in hand | | | |
| `m_stone` | +50 chips, no rank or suit, always scores | | | |
| `m_gold` | $3 if held at end of round | | | |
| `m_lucky` | 1 in 5: +20 mult; 1 in 15: $20 | | | |

| seal | effect |
|---|---|
| Red | card triggers one extra time |
| Gold | $3 when played and scored |
| Blue | makes the planet for your final hand if held at end of round and there's room |
| Purple | makes a tarot when discarded, if there's room |

| sticker | effect |
|---|---|
| eternal | can't be sold or destroyed |
| perishable:N | debuffed after N more rounds |
| rental | costs $3 each round |
| pinned | stuck in the leftmost position |
