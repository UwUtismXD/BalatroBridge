-- The best way to play each poker hand from the cards held, scored before jokers.
--
-- best(cards, o) returns up to o.top entries, best first: { hand, cards = {1, 3}, score, blocked }.
-- o has:
--   evaluate(cards)      the game's evaluate_poker_hand, so jokers like Four Fingers count
--   order                hand names, strongest first (G.handlist)
--   levels               { [hand] = { chips, mult } }
--   splash               every played card scores
--   halve                The Flint: base chips and mult are halved
--   min, max             how many cards the boss blind lets you play
--   blocked(cards, results, hand)   true if the boss blind would make it score nothing
--   num(v)               plain number
--   arr(t)               marks a table as a JSON array
--   top

local POOL = 10  -- with a bigger hand, only search this many cards, to keep the game smooth

local function center(c) return c.config.center_key end

-- Keep forced cards, sets, the longest suit and high cards.
local function shortlist(cards)
  if #cards <= POOL then return cards end
  local ranks, suits, value, place = {}, {}, {}, {}
  for _, c in ipairs(cards) do
    ranks[c.base.value] = (ranks[c.base.value] or 0) + 1
    suits[c.base.suit] = (suits[c.base.suit] or 0) + 1
  end
  local most = 0
  for _, n in pairs(suits) do most = math.max(most, n) end
  local sorted = {}
  for i, c in ipairs(cards) do
    sorted[i], place[c] = c, i
    value[c] = (c.ability.forced_selection and 10000 or 0) + (ranks[c.base.value] >= 3 and 1000 or 0)
      + (suits[c.base.suit] == most and 500 or 0) + ranks[c.base.value] * 50 + (c.base.nominal or 0)
  end
  table.sort(sorted, function(a, b)
    if value[a] ~= value[b] then return value[a] > value[b] end
    return place[a] < place[b]
  end)
  local out = {}
  for i = 1, POOL do out[i] = sorted[i] end
  table.sort(out, function(a, b) return place[a] < place[b] end)
  return out
end

local function score(combo, results, name, held, o)
  local scores = {}
  for _, c in ipairs(results[name][1]) do scores[c] = true end
  local chips, mult = o.num(o.levels[name].chips), o.num(o.levels[name].mult)
  if o.halve then
    chips, mult = math.floor(chips * 0.5 + 0.5), math.max(math.floor(mult * 0.5 + 0.5), 1)
  end
  for _, c in ipairs(combo) do
    local key, edition = center(c), c.edition and c.edition.type
    if (scores[c] or o.splash or key == "m_stone") and not c.debuff then
      for _ = 1, c.seal == "Red" and 2 or 1 do
        chips = chips + c:get_chip_bonus() + (edition == "foil" and 50 or 0)
        -- Lucky cards give +20 mult 1 time in 5, so +4 on average. Asking the game would roll its dice.
        mult = mult + ((key == "m_mult" or key == "m_lucky") and 4 or 0) + (edition == "holo" and 10 or 0)
        mult = mult * (key == "m_glass" and 2 or 1) * (edition == "polychrome" and 1.5 or 1)
      end
    end
  end
  for _, c in ipairs(held) do
    if center(c) == "m_steel" and not c.debuff then mult = mult * (c.seal == "Red" and 2.25 or 1.5) end
  end
  return math.floor(chips * mult)
end

local function best(cards, o)
  local seen, place = {}, {}
  for i, c in ipairs(cards) do
    if c.facing ~= "back" then seen[#seen + 1], place[c] = c, i end
  end
  local pool, found = shortlist(seen), {}
  local forced = 0
  for _, c in ipairs(seen) do if c.ability.forced_selection then forced = forced + 1 end end

  local function try(combo)
    local used, need = {}, forced
    for _, c in ipairs(combo) do
      used[c] = true
      if c.ability.forced_selection then need = need - 1 end
    end
    if need > 0 then return end
    local results, name = o.evaluate(combo), nil
    for _, h in ipairs(o.order) do
      if results[h] and next(results[h]) then name = h; break end
    end
    if not name or not o.levels[name] then return end
    local held = {}
    for _, c in ipairs(seen) do if not used[c] then held[#held + 1] = c end end
    local points = score(combo, results, name, held, o)
    if not found[name] or points > found[name].score then
      local copy, idx = {}, o.arr({})
      for i, c in ipairs(combo) do copy[i], idx[i] = c, place[c] end
      found[name] = { hand = name, cards = idx, score = points, combo = copy, results = results }
    end
  end

  local function pick(from, combo, size)
    if #combo == size then return try(combo) end
    for i = from, #pool - (size - #combo) + 1 do
      combo[#combo + 1] = pool[i]
      pick(i + 1, combo, size)
      combo[#combo] = nil
    end
  end
  for size = o.min or 1, math.min(o.max or 5, 5, #pool) do pick(1, {}, size) end

  local list = {}
  for name, f in pairs(found) do
    if o.blocked(f.combo, f.results, name) then f.blocked, f.score = true, 0 end
    f.combo, f.results = nil, nil
    list[#list + 1] = f
  end
  table.sort(list, function(a, b)
    if a.score ~= b.score then return a.score > b.score end
    return a.hand < b.hand
  end)
  local out = o.arr({})
  for i = 1, math.min(#list, o.top or 5) do out[i] = list[i] end
  return out
end

return { best = best }
