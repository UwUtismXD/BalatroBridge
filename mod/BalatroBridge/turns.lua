-- Plays a list of moves as one request, so an AI needs fewer turns.
--
-- * Numbers keep meaning what they meant when the list started. Items that arrive during the list
--   are numbered after the ones that were already there.
-- * The list stops when a move fails, or when something shows up that the player hasn't seen yet.
-- * Screens with nothing to decide are passed: cashing out, and "new unlock" popups.
-- * The extra action "next" goes from the shop straight into the next blind (skip=1 skips that blind).
--
-- new(o, moves) returns step(). Call it every frame until it returns a table:
--   { result, moves = { { move, result, note } }, not_done = <moves left out>, timed_out }
--
-- o has:
--   now()             seconds
--   state()           latest state table and its age in seconds
--   submit(cmd, cb)   start an action, false if one is already running; cb(result) when done
--   areas()           { hand = cards, joker = cards, ... } with the game's own card objects
--   arr(t)            marks a table as a JSON array

local CALM = 0.35      -- the game must stay idle this long to count as finished
local WIN_CALM = 1.5   -- the win screen opens a moment after the round ends
local SETTLE = 30      -- longest wait for one move's animations
local LIMIT = 50       -- longest a whole list may take
local STALE = 5

local function find(list, card)
  for i, c in ipairs(list or {}) do if c == card then return i end end
end

local function snapshot(areas)
  local snap = {}
  for name, cards in pairs(areas) do
    snap[name] = {}
    for i, c in ipairs(cards) do snap[name][i] = c end
  end
  return snap
end

-- Add cards that arrived since the snapshot. True if any of them is new to the player, and
-- not just something that changed place, like a joker that was bought.
local function absorb(snap, areas)
  local known, fresh = {}, false
  for _, cards in pairs(snap) do for _, c in ipairs(cards) do known[c] = true end end
  for name, cards in pairs(areas) do
    snap[name] = snap[name] or {}
    for _, c in ipairs(cards) do
      if not known[c] then fresh = true end
      if not find(snap[name], c) then table.insert(snap[name], c) end
    end
  end
  return fresh
end

local KIND = { card = "card", joker = "card", voucher = "voucher", booster = "booster" }

-- Turn the player's numbers into the numbers the cards have now. Returns nil and a reason if one is gone.
local function translate(snap, areas, move)
  local cmd = {}
  for k, v in pairs(move) do cmd[k] = v end
  local a = move.action

  -- A number that never existed is passed on as it is: the action itself explains what's wrong.
  local function current(area, i)
    local card = snap[area] and snap[area][tonumber(i) or 0]
    if not card then return i end
    return find(areas[area], card)
  end

  local area = (a == "use" and "consumable") or (a == "pick" and "pack") or (a == "buy" and KIND[move.kind or "card"])
    or ((a == "sell" or a == "move") and (move.area or "joker"))
  local key = a == "move" and "from" or "idx"
  if area and move[key] then
    cmd[key] = current(area, move[key])
    if not cmd[key] then return nil, "already_gone:" .. area .. " " .. move[key] end
    cmd[key] = tostring(cmd[key])
  end
  if move.cards then
    local out = {}
    for i in move.cards:gmatch("%d+") do
      local at = current("hand", i)
      if not at then return nil, "already_gone:hand " .. i end
      out[#out + 1] = at
    end
    cmd.cards = table.concat(out, ",")
  end
  return cmd
end

local function describe(m)
  local out = { m.action }
  for _, k in ipairs({ "area", "kind", "idx", "from", "to", "cards", "use", "skip" }) do
    if m[k] and m[k] ~= "" then out[#out + 1] = (k == "use" or k == "skip" or k == "to" or k == "cards") and k .. "=" .. m[k] or m[k] end
  end
  return table.concat(out, " ")
end

local function run(o, moves)
  local wait = coroutine.yield
  local out = { result = "ok", moves = o.arr({}), not_done = 0 }
  local stop_at = o.now() + LIMIT
  local entry

  local function note(text) entry.note = entry.note and entry.note .. ", " .. text or text end

  -- Wait until the game has been idle for a moment. Returns the state, and false if it never was.
  local function settle(calm)
    local give_up, since = math.min(o.now() + SETTLE, stop_at), nil
    while true do
      wait()
      local s, age = o.state()
      if s.busy == "" or s.overlay ~= "" then since = since or o.now() else since = nil end
      if since and o.now() - since >= (calm or CALM) then return s, true end
      if age > STALE or o.now() > give_up then
        out.timed_out = true
        return s, false
      end
    end
  end

  local function act(cmd)
    local result
    while not o.submit(cmd, function(r) result = r end) do
      if o.now() > stop_at then return "busy:another_command" end
      wait()
    end
    while not result do wait() end
    return result
  end

  -- Pass screens that need no decision. Returns the state after them.
  local function pass_screens(s)
    for _ = 1, 8 do
      if out.timed_out then return s end
      if s.overlay == "popup" and s.unlock_popup then
        if act({ action = "dismiss" }) ~= "ok" then return s end
        note("closed an unlock popup")
        s = settle()
      elseif s.phase == "ROUND_EVAL" and s.overlay == "" then
        if s.won then s = settle(WIN_CALM) end
        if s.phase ~= "ROUND_EVAL" or s.overlay ~= "" or out.timed_out then return s end
        local money = s.money
        if act({ action = "cash_out" }) ~= "ok" then return s end
        s = settle()
        note("cashed out $" .. string.format("%.0f", s.money - money))
      else
        return s
      end
    end
    return s
  end

  -- Leave the current screen for the next blind.
  local function go_next(skip)
    local s = o.state()
    if s.overlay ~= "" then return "overlay_open:" .. s.overlay end
    if s.phase == "ROUND_EVAL" then return act({ action = "cash_out" }) end
    if s.phase ~= "SHOP" and s.phase ~= "BLIND_SELECT" then return "cannot_leave:" .. s.phase end
    if skip and s.next_blind == "Boss" then return "cannot_skip_boss" end
    if s.phase == "SHOP" then
      local result = act({ action = "shop_next" })
      if result ~= "ok" then return result end
      s = pass_screens((settle()))
      if out.timed_out then return "ok" end
      if s.phase ~= "BLIND_SELECT" or s.overlay ~= "" then
        note("left the shop, but the blind hasn't started")
        return "stopped:" .. (s.overlay ~= "" and "overlay_" .. s.overlay or s.phase)
      end
    end
    return act({ action = skip and "skip_blind" or "select_blind" })
  end

  -- Why the rest of the list should wait for the player, or nil.
  local function news(before, s, snap)
    if s.overlay ~= "" then return "overlay_" .. s.overlay end
    if s.phase ~= before.phase and not (before.phase == "PACK_OPEN" and (s.phase == "SHOP" or s.phase == "BLIND_SELECT")) then
      return s.phase
    end
    if absorb(snap, o.areas()) then return "new_cards" end
  end

  local snap = snapshot(o.areas())
  for i, move in ipairs(moves) do
    local before = o.state()
    entry = { move = describe(move) }
    out.moves[i] = entry
    local result
    if move.action == "next" then
      result = go_next(move.skip == "1")
    else
      local cmd, gone = translate(snap, o.areas(), move)
      result = cmd and act(cmd) or gone
    end
    entry.result = result
    out.not_done = #moves - i
    if result ~= "ok" then
      out.result = result
      break
    end
    local s, calm = settle()
    if calm and move.action == "play" and s.score then
      note(string.format("scored %.0f, total %.0f of %.0f", s.score - before.score, s.score, s.target))
    end
    s = pass_screens(s)
    if i < #moves then
      local why = out.timed_out and "out_of_time" or news(before, s, snap)
      if why then
        out.result = "stopped:" .. why
        break
      end
    end
  end
  return out
end

local function new(o, moves)
  local co = coroutine.create(run)
  return function()
    local ok, out = coroutine.resume(co, o, moves)
    if not ok then return { result = "err:" .. tostring(out), moves = o.arr({}), not_done = #moves } end
    return out
  end
end

return { new = new }
