-- HTTP server for Balatro Bridge. Runs inside the game: main.lua calls step() every frame,
-- and nothing in here ever blocks, so the game keeps its frame rate.
--
-- Endpoints (all except /health need  Authorization: Bearer <token>):
--   GET  /health
--   GET  /state[?wait_phase=PHASE[,PHASE]][&timeout=N]
--   GET  /collection[?set=joker][&filter=discovered|undiscovered|locked]
--   GET  /profiles
--   GET  /deck
--   POST /action  {"action": "...", ...params}  -> {"result": "...", "state": {...}}
--        Replies once animations finish, unless the body has "wait": false.
--   POST /action  {"moves": [{"action": "...", ...params}, ...]}
--        Plays the moves in order and passes screens with nothing to decide (see turns.lua).
--        One action with "auto": true does the same.
-- GET /state?info=1 and both forms above add best_hands and draw_pile to the state.
--
-- new(o) takes:
--   host, port, token
--   encode, decode   JSON
--   arr(t)           marks a table as a JSON array
--   log(msg)
--   state()          latest state table and its age in seconds, or nil
--   submit(cmd, cb)  start a command, false if one is already running; cb(result, data) when done
--   turns, areas()   turns.lua and what it needs
--   info()           extra state fields for players: best_hands, draw_pile

local socket = require("socket")
local now = socket.gettime

local MAX_MOVES = 20
local MAX_CLIENTS = 32
local MAX_HEADER = 16384
local MAX_BODY = 65536
local READ_TIMEOUT = 10    -- seconds to receive the whole request
local WRITE_TIMEOUT = 10
local QUEUE_TIMEOUT = 45   -- waiting for other clients' actions
local SETTLE_TIMEOUT = 30  -- waiting for the result to finish animating
local CALM = 0.35          -- the game must stay idle this long to count as finished
local STALE = 5
local BIND_RETRY = 5

local ACTIONS = {}
for name in ([[play discard select sort move select_blind skip_blind reroll_boss cash_out shop_next
  reroll buy sell use pick skip_booster dismiss menu continue_run new_run load_profile
  create_profile]]):gmatch("%S+") do ACTIONS[name] = true end

local TURN_ACTIONS = { next = true }  -- only in a list of moves, or with "auto"

local QUERIES = { collection = { "set", "filter" }, profiles = {}, deck = {} }

local REASONS = { [200] = "OK", [400] = "Bad Request", [401] = "Unauthorized", [404] = "Not Found",
  [500] = "Internal Server Error", [503] = "Service Unavailable" }

local NO_GAME = { error = "game_not_responding", hint = "the game is still loading, or the mod hit an error: see bridge.log" }

local function unescape(s)
  return (s:gsub("+", " "):gsub("%%(%x%x)", function(h) return string.char(tonumber(h, 16)) end))
end

local function parse_query(s)
  local t = {}
  for k, v in (s or ""):gmatch("([^&=]+)=([^&]*)") do
    k = unescape(k)
    if t[k] == nil then t[k] = unescape(v) end
  end
  return t
end

-- Compares every byte, so the time taken doesn't reveal how much of a guess was right.
local function same(a, b)
  if #a ~= #b then return false end
  local diff = 0
  for i = 1, #a do
    if a:byte(i) ~= b:byte(i) then diff = diff + 1 end
  end
  return diff == 0
end

local function new(o)
  local S = { clients = {}, queue = {}, job = nil, listener = nil, next_bind = 0, last_error = nil }

  local function reply(c, code, obj)
    if c.out then return end
    local body = o.encode(obj)
    c.out = table.concat({
      "HTTP/1.1 " .. code .. " " .. (REASONS[code] or "Error"),
      "Content-Type: application/json; charset=utf-8",
      "Content-Length: " .. #body,
      "Connection: close",
      "", body }, "\r\n")
    c.sent = 0
    c.poll = nil
    c.deadline = now() + WRITE_TIMEOUT
  end

  local function with_meta(s, age, timed_out, info)
    local out = {}
    for k, v in pairs(s) do out[k] = v end
    if info then
      local ok, extra = pcall(o.info)
      if ok then for k, v in pairs(extra) do out[k] = v end
      else o.log("info error: " .. tostring(extra)) end
    end
    out.age_s = math.floor(age * 100 + 0.5) / 100
    if age > STALE then out.stale = true end
    if timed_out then out.timed_out = true end
    return out
  end

  local function game_ready()
    local s, age = o.state()
    return s and age <= STALE
  end

  -- Jobs run one at a time, in order, and each holds its turn until the game has settled.
  local function enqueue(c, job)
    if not game_ready() then return reply(c, 503, NO_GAME) end
    job.c, job.deadline = c, now() + QUEUE_TIMEOUT
    S.queue[#S.queue + 1] = job
    c.poll = function() end  -- the queue answers this one
  end

  local function finish_job(job, timed_out)
    S.job = nil
    local s, age = o.state()
    reply(job.c, 200, { result = job.result, state = with_meta(s, age, timed_out) })
  end

  local function step_turn(job)
    local out = job.turn()
    if not out then return end
    S.job = nil
    local s, age = o.state()
    out.state = with_meta(s, age, out.timed_out, true)
    out.timed_out = nil
    -- One line per request, so the log shows how many an AI needed.
    o.log(("request: %d moves -> %s, %d not played"):format(#job.moves, out.result, out.not_done))
    reply(job.c, 200, out)
  end

  local function step_jobs(t)
    for i = #S.queue, 1, -1 do
      local job = S.queue[i]
      if t > job.deadline then
        table.remove(S.queue, i)
        reply(job.c, 503, { error = "busy", hint = "another client's action is still running" })
      end
    end
    local job = S.job
    if job then
      if job.turn then return step_turn(job) end
      if not job.result then return end
      local s, age = o.state()
      if not (s.busy == "" or s.overlay ~= "") then job.calm_since = nil
      elseif not job.calm_since then job.calm_since = t end
      if (job.calm_since and t - job.calm_since >= CALM) or age > STALE then return finish_job(job) end
      if t > job.settle_until then return finish_job(job, true) end
      return
    end
    job = S.queue[1]
    if not job then return end
    if job.moves then
      table.remove(S.queue, 1)
      S.job = job
      job.turn = o.turns.new({ now = now, state = o.state, submit = o.submit, areas = o.areas, arr = o.arr }, job.moves)
      return
    end
    local taken = o.submit(job.cmd, function(result, data)
      job.result = result
      if job.is_query then
        S.job = nil
        if result == "ok" and data then return reply(job.c, 200, data) end
        return reply(job.c, 400, { error = result ~= "ok" and result or "no_reply" })
      end
      if not job.wait or result ~= "ok" then return finish_job(job) end
      job.settle_until = now() + SETTLE_TIMEOUT
    end)
    if taken then
      table.remove(S.queue, 1)
      S.job = job
    end
  end

  local function get_state(c, q)
    local phases, any = {}, false
    for p in (q.wait_phase or ""):gmatch("[^,%s]+") do phases[p:upper()] = true; any = true end
    local give_up = now() + math.min(tonumber(q.timeout or "10") or 10, 30)
    c.poll = function(t)
      local s, age = o.state()
      if not s then return reply(c, 503, { error = "no_state", hint = NO_GAME.hint }) end
      if not any or phases[tostring(s.phase):upper()] then
        return reply(c, 200, with_meta(s, age, false, q.info == "1"))
      end
      if t >= give_up then return reply(c, 200, with_meta(s, age, true)) end
    end
  end

  local function truthy(v)
    return not (v == nil or v == false or v == 0 or v == "0" or v == "false")
  end

  -- One action from a request as the plain strings the mod works with, or nil and its name if unknown.
  local function to_command(data, turn)
    if type(data) ~= "table" then return nil, tostring(data) end
    local action = tostring(data.action or ""):match("^%s*(.-)%s*$")
    if not (ACTIONS[action] or (turn and TURN_ACTIONS[action])) then return nil, action end
    local cmd = {}
    for k, v in pairs(data) do
      if type(k) == "string" and k:match("^[%w_]+$") and k ~= "wait" and k ~= "seq" and k ~= "auto" then
        if type(v) == "boolean" then v = v and "1" or "0"
        elseif type(v) == "table" then v = table.concat(v, ",") end  -- "cards": [1, 3]
        cmd[k] = tostring(v):gsub("[\r\n]", " ")
      end
    end
    cmd.action = action
    return cmd
  end

  local function post_action(c, body)
    if body == "" then return reply(c, 400, { error = "bad_length" }) end
    local ok, data = pcall(o.decode, body)
    if not ok or type(data) ~= "table" or not body:match("^%s*{") then
      return reply(c, 400, { error = "bad_json", detail = ok and "body must be a JSON object" or tostring(data) })
    end
    local list = data.moves
    if list ~= nil and (type(list) ~= "table" or #list == 0 or #list > MAX_MOVES) then
      return reply(c, 400, { error = "bad_moves", hint = "moves must be a list of 1 to " .. MAX_MOVES .. " actions" })
    end
    local turn = list ~= nil or truthy(data.auto)
    local moves = {}
    for i, m in ipairs(list or { data }) do
      local cmd, bad = to_command(m, turn)
      if not cmd then
        local allowed = o.arr({})
        for _, set in ipairs({ ACTIONS, turn and TURN_ACTIONS or {} }) do
          for name in pairs(set) do allowed[#allowed + 1] = name end
        end
        table.sort(allowed)
        return reply(c, 400, { error = "unknown_action", action = bad, allowed = allowed })
      end
      moves[i] = cmd
    end
    if turn then return enqueue(c, { moves = moves }) end
    enqueue(c, { cmd = moves[1], wait = data.wait == nil or truthy(data.wait) })
  end

  local function authorized(h)
    local tok = (h.authorization or ""):match("^[Bb][Ee][Aa][Rr][Ee][Rr]%s+(%S+)%s*$") or h["x-api-key"] or ""
    return tok ~= "" and same(tok, o.token)
  end

  local function route(c, method, target, headers, body)
    local path, qs = target:match("^([^?#]*)%??([^#]*)")
    if method == "GET" and path == "/health" then
      return reply(c, 200, { ok = true, service = "balatro-bridge", game_responding = game_ready() and true or false })
    end
    local name = path:match("^/(%w*)$")
    local get = method == "GET" and (name == "" or name == "state" or QUERIES[name])
    if not get and not (method == "POST" and name == "action") then
      return reply(c, 404, { error = "not_found" })
    end
    if not authorized(headers) then
      return reply(c, 401, { error = "unauthorized", hint = "send Authorization: Bearer <token>" })
    end
    if method == "POST" then return post_action(c, body) end
    local q = parse_query(qs)
    if not QUERIES[name] then return get_state(c, q) end
    local cmd = { action = name }
    for _, k in ipairs(QUERIES[name]) do cmd[k] = q[k] end
    enqueue(c, { cmd = cmd, is_query = true })
  end

  local function read_request(c)
    local data, err, partial = c.sock:receive(8192)
    c.buf = c.buf .. (data or partial or "")
    if not c.headers then
      local head, stop = c.buf:match("^(.-)\r?\n\r?\n()")
      if head then
        c.method, c.target = head:match("^(%u+) (%S+) HTTP/1%.%d")
        if not c.method then return reply(c, 400, { error = "bad_request" }) end
        c.headers = {}
        for k, v in head:gmatch("\n([^:\r\n]+):[ \t]*([^\r\n]*)") do c.headers[k:lower()] = v end
        c.length = tonumber(c.headers["content-length"] or "0") or -1
        c.buf = c.buf:sub(stop)
        if c.length < 0 or c.length > MAX_BODY then return reply(c, 400, { error = "bad_length" }) end
      elseif #c.buf > MAX_HEADER then
        return reply(c, 400, { error = "headers_too_long" })
      end
    end
    if c.headers and #c.buf >= c.length then
      c.poll = function() end
      return route(c, c.method, c.target, c.headers, c.buf:sub(1, c.length))
    end
    if err == "closed" then c.done = true end
  end

  local function step_client(c, t)
    if c.out then
      local last, err, partial = c.sock:send(c.out, c.sent + 1)
      c.sent = last or partial or c.sent
      if c.sent >= #c.out or (err and err ~= "timeout") or t > c.deadline then c.done = true end
    elseif c.poll then
      c.poll(t)
    else
      read_request(c)
      if not c.out and not c.poll and t > c.deadline then c.done = true end
    end
  end

  local function listen()
    -- Windows lets "every address" and 127.0.0.1 be taken by two programs at once, and local
    -- clients would then reach the other one. Checking 127.0.0.1 first catches that.
    local probe = assert(socket.tcp())
    local ok, err = probe:bind("127.0.0.1", o.port)
    probe:close()
    if not ok then return nil, err end
    local sock = assert(socket.tcp())
    if package.config:sub(1, 1) == "/" then sock:setoption("reuseaddr", true) end
    ok, err = sock:bind(o.host, o.port)
    if ok then ok, err = sock:listen(16) end
    if not ok then sock:close(); return nil, err end
    sock:settimeout(0)
    return sock
  end

  local function step_listener(t)
    if not S.listener then
      if t < S.next_bind then return end
      S.next_bind = t + BIND_RETRY
      local sock, err = listen()
      if not sock then
        if err ~= S.last_error then
          o.log(("ERROR: server can't use %s:%s (%s), will keep trying"):format(o.host, o.port, tostring(err)))
        end
        S.last_error = err
        return
      end
      S.listener, S.last_error = sock, nil
      o.log(("server listening on %s:%s"):format(o.host, o.port))
    end
    while #S.clients < MAX_CLIENTS do
      local sock = S.listener:accept()
      if not sock then return end
      sock:settimeout(0)
      S.clients[#S.clients + 1] = { sock = sock, buf = "", deadline = t + READ_TIMEOUT }
    end
  end

  function S.step()
    local t = now()
    step_listener(t)
    step_jobs(t)
    for i = #S.clients, 1, -1 do
      local c = S.clients[i]
      local ok, err = pcall(step_client, c, t)
      if not ok then
        o.log("server error: " .. tostring(err))
        if c.out then c.done = true else reply(c, 500, { error = "server_error", detail = tostring(err) }) end
      end
      if c.done then
        c.sock:close()
        table.remove(S.clients, i)
      end
    end
  end

  -- Drops every connection, so clients find out straight away when the game crashes.
  function S.close()
    if S.listener then S.listener:close() end
    for _, c in ipairs(S.clients) do c.sock:close() end
    S.listener, S.clients, S.queue, S.job = nil, {}, {}, nil
    S.next_bind = math.huge
  end

  return S
end

return { new = new }
