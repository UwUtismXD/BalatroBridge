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
local server = dofile(root .. "/mod/BalatroBridge/server.lua").new({
  host = "127.0.0.1", port = tonumber(port), token = "secret",
  encode = encode, decode = json.decode, arr = arr,
  log = function(m) io.stdout:write(m, "\n"); io.stdout:flush() end,
  state = function() return state, 0 end,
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
  if pending and t >= pending.at then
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
