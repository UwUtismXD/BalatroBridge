-- Runs mod/BalatroBridge/server.lua against a pretend game. Started by test_server.py.
local socket = require("socket")
local root, port, json_path = ...
local json = dofile(json_path)

local ARR = {}
local function arr(t) return setmetatable(t, ARR) end
local function encode(v)  -- like the mod's own encoder: only marked tables are arrays
  if type(v) == "string" then return json.encode(v) end
  if type(v) ~= "table" then return tostring(v) end
  local out = {}
  if getmetatable(v) == ARR then
    for i, x in ipairs(v) do out[i] = encode(x) end
    return "[" .. table.concat(out, ",") .. "]"
  end
  for k, x in pairs(v) do out[#out + 1] = json.encode(tostring(k)) .. ":" .. encode(x) end
  return "{" .. table.concat(out, ",") .. "}"
end

local state = { phase = "SHOP", busy = "", overlay = "", moves = 0, last = "" }
local pending

-- A tiny game for lists of moves. "new_run" with a scenario name sets it up. Cards are { name = ... }.
local areas = {}
local function cards(s)
  local t = {}
  for name in s:gmatch("%S+") do t[#t + 1] = { name = name } end
  return t
end
local function put(area, card) table.insert(areas[area], card) end

local function deal(scenario)
  areas = { joker = cards("J1 J2 J3"), consumable = cards("C1 C2"), card = cards("S1 S2 S3"),
    voucher = cards("V1"), booster = cards("P1 P2"), hand = {} }
  state.phase, state.next_blind, state.overlay, state.unlock_popup = "SHOP", "Big", "", nil
  state.money, state.score, state.target, state.won = 10, 0, 100, false
  if scenario == "round" or scenario == "final" or scenario == "unlock" then
    state.phase, areas.hand = "SELECTING_HAND", cards("H1 H2 H3 H4 H5")
    state.won = scenario == "final"
  elseif scenario == "boss" then state.next_blind = "Boss" end
  state.scenario = scenario
end

local GAME = {}
local function take(area, i) return table.remove(areas[area], tonumber(i)) end
function GAME.buy(c)
  if c.kind == "booster" then
    if not take("booster", c.idx) then return "no_shop_card" end
    state.phase, areas.pack = "PACK_OPEN", cards("K1 K2")
    return "ok"
  end
  local card = areas.card[tonumber(c.idx)]
  if not card then return "no_shop_card" end
  if card.name == "S3" then return "too_expensive" end
  put("joker", take("card", c.idx))
  return "ok"
end
function GAME.sell(c) return take(c.area or "joker", c.idx) and "ok" or "no_joker" end
function GAME.use(c)
  local card = take("consumable", c.idx)
  if not card then return "no_consumable" end
  if card.name == "C2" then put("consumable", { name = "C9" }) end  -- makes a card nobody has seen
  if c.cards then state.last = "used " .. card.name .. " on " .. areas.hand[tonumber(c.cards)].name; take("hand", c.cards) end
  return "ok"
end
function GAME.reroll() areas.card = cards("S7 S8"); return "ok" end
function GAME.pick(c) put("joker", take("pack", c.idx)); state.phase, areas.pack = "SHOP", nil; return "ok" end
function GAME.move(c) table.insert(areas.joker, tonumber(c.to), take("joker", c.from)); return "ok" end
function GAME.shop_next() state.phase = state.scenario == "tag" and "PACK_OPEN" or "BLIND_SELECT"; return "ok" end
function GAME.select_blind() state.phase, areas.hand = "SELECTING_HAND", cards("H1 H2 H3"); return "ok" end
function GAME.skip_blind() state.next_blind = "Boss"; return "ok" end
function GAME.cash_out() state.phase, state.money, state.score = "SHOP", state.money + 7, 0; return "ok" end
function GAME.dismiss() state.overlay = ""; return "ok" end
function GAME.play(c)
  local names = {}
  for i in c.cards:gmatch("%d+") do names[#names + 1] = areas.hand[tonumber(i)].name end
  state.last, state.score, state.phase = table.concat(names, " "), 120, "ROUND_EVAL"
  if state.scenario == "unlock" then state.overlay, state.unlock_popup = "popup", true end
  return "ok"
end
local win_at
local server = dofile(root .. "/mod/BalatroBridge/server.lua").new({
  host = "127.0.0.1", port = tonumber(port), token = "secret",
  encode = encode, decode = json.decode, arr = arr,
  log = function(m) io.stdout:write(m, "\n"); io.stdout:flush() end,
  turns = dofile(root .. "/mod/BalatroBridge/turns.lua"),
  areas = function() return areas end,
  info = function() return { best_hands = arr({}) } end,
  state = function()
    for name, list in pairs(areas) do
      local names = {}
      for i, c in ipairs(list) do names[i] = c.name end
      state[name] = table.concat(names, " ")
    end
    local copy = {}  -- the mod builds a new table every time too
    for k, v in pairs(state) do copy[k] = v end
    return copy, 0
  end,
  submit = function(cmd, cb)
    if pending then return false end
    pending = { cmd = cmd, cb = cb, at = socket.gettime() + 0.1 }
    return true
  end,
})

local idle_at
while true do
  local t = socket.gettime()
  if idle_at and t >= idle_at then state.busy, idle_at = "", nil end
  if win_at and t >= win_at then state.overlay, win_at = "win", nil end
  if pending and t >= pending.at and pending.cmd.action == "new_run" and pending.cmd.scenario then
    deal(pending.cmd.scenario)
    pending.cb("ok")
    pending = nil
  elseif pending and t >= pending.at and state.scenario then
    local p = pending
    pending = nil
    local result = GAME[p.cmd.action](p.cmd)
    if result == "ok" then state.busy, idle_at = "animating", t + 0.1 end
    if p.cmd.action == "play" and state.scenario == "final" then win_at = t + 1 end
    p.cb(result)
  elseif pending and t >= pending.at then
    local p = pending
    pending = nil
    if p.cmd.action == "deck" then p.cb("ok", { left = 52, cards = arr({}) })
    elseif p.cmd.action == "collection" then p.cb("unknown_set:" .. tostring(p.cmd.set))
    elseif p.cmd.action == "sell" then p.cb("cannot_sell")
    else
      state.moves = state.moves + 1
      state.last = tostring(p.cmd.cards or p.cmd.name)
      state.big = p.cmd.action == "sort" and ("x"):rep(3000000) or nil
      state.busy, idle_at = "animating", t + 0.5
      p.cb("ok")
    end
  end
  server.step()
  socket.sleep(0.005)
end
