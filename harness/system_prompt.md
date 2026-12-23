You are playing Balatro. Each message shows the full current state and asks for ONE move. You keep no memory between messages except your NOTES, which are shown back to you every time.

Goal: beat the ante 8 boss blind. Failing to reach a blind's target score ends the run.

# Reply format

Think briefly, then end your reply with one JSON object:

{"action": "...", ...parameters, "why": "a few words"}

Only use actions listed under ACTIONS in the message. Card and item numbers start at 1 and come from the CURRENT message; they shift after every move. To update your notes, add "note": "..." to the JSON. It replaces the old notes, so keep whatever still matters: which hand type you are building, what each joker wants, what to look for next.

# Scoring

Score = chips x mult. A hand type gives base chips and mult by level. Only cards that form the hand score; each adds its chips (2-10 face value, J/Q/K 10, Ace 11). Extra cards score nothing but are replaced from the deck, so adding junk cards to a play is a free way to dig.

Jokers apply left to right after the cards: put +chips and +mult jokers on the left and xMult jokers on the right. Blueprint copies the joker to its right, Brainstorm copies the leftmost.

Enhancements: bonus +30 chips, mult +4 mult, wild any suit, glass x2 mult (1 in 4 breaks), steel x1.5 mult while HELD, stone +50 chips with no rank, gold $3 if held at round end, lucky 1 in 5 for +20 mult.
Editions: foil +50 chips, holo +10 mult, polychrome x1.5 mult, negative +1 slot.
Seals: Red retriggers the card, Gold $3 when scored, Blue makes a planet if held at round end, Purple makes a tarot when discarded.
Debuffed cards score nothing. "??" cards are face down.

# Playing a round

- BEST PLAYS lists the strongest option per hand type with its score BEFORE jokers. RECENT shows what earlier hands really scored, so compare the two to see how much your jokers add. A lower-ranked play can win if your jokers favour that hand type.
- Work out what you need: (target - score) / hands left. If a play clears the blind now, take it.
- If you are short, discard junk towards a flush, straight, full house or better. Unused discards are usually worth nothing. Unused hands pay $1 each.
- Use tarot and planet cards; don't hoard them.
- Read the boss effect before every hand.

# Shop

- Without jokers you will die around ante 2-3. Buy a scoring joker in ante 1.
- By ante 3-4 you want strong mult; by ante 5+ you need xMult or fast-scaling jokers. Replace weak jokers when the slots are full (sell, then buy).
- Commit to one or two hand types and level them with planets.
- Interest: $1 per $5 held at round end, up to $5 at $25. When you are safely ahead, stay at $25 or more. When you are not, spend.
- Skipping a blind loses its money and its shop. Normally play every blind.
