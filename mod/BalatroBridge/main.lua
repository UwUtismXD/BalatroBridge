-- Balatro Bridge 2: control bridge for automation, over HTTP (server.lua) or files.
--
-- Files, all inside DIR:
--   state.json    game state, rewritten about every 0.2s
--   cmd.txt       one command as key=value lines; runs once per new seq=
--   reply.json    answer to query actions (collection, profiles, deck)
--   last_seq.txt  last accepted seq, so a restart never replays a command
--   bridge.log    action log
--   token.txt     the HTTP server's access token, created on first start
--
-- Environment variables, all optional:
--   BALATRO_BOT_DIR  DIR (default below)
--   BALATRO_HOST     address the server listens on (default 0.0.0.0 = whole LAN)
--   BALATRO_PORT     port (default 8765, 0 turns the server off)
--   BALATRO_TOKEN    access token to use instead of token.txt

local DEFAULT_DIR = "C:/Projects/AI/balatro-bot"

local env_dir = os.getenv("BALATRO_BOT_DIR")
local DIR = ((env_dir and env_dir ~= "") and env_dir or DEFAULT_DIR):gsub("\\", "/"):gsub("/+$", "")

local STATE_PATH = DIR .. "/state.json"
local CMD_PATH   = DIR .. "/cmd.txt"
local REPLY_PATH = DIR .. "/reply.json"
local LOG_PATH   = DIR .. "/bridge.log"
local SEQ_PATH   = DIR .. "/last_seq.txt"
local TOKEN_PATH = DIR .. "/token.txt"

local BRIDGE_VERSION = "2.2.0"
local WAIT_READY = 10  -- seconds a command waits for animations before giving up

------------------------------------------------------------------------
-- small helpers
------------------------------------------------------------------------

local function read_file(path)
  local f = io.open(path, "r")
  if not f then return nil end
  local s = f:read("*a")
  f:close()
  return s
end

local function write_file(path, s, mode)
  local f = io.open(path, mode or "w")
  if not f then return false end
  f:write(s)
  f:close()
  return true
end

local function log(msg)
  pcall(write_file, LOG_PATH, os.date("%H:%M:%S ") .. tostring(msg) .. "\n", "a")
end

local function read_last_seq()
  local s = read_file(SEQ_PATH)
  s = s and s:match("^[^\r\n]+")
  return s
end

local B = {
  seq = read_last_seq(),   -- last finished command
  accepted = nil,          -- last command taken from cmd.txt
  pending = nil,
  result = "",
  wt = 0, rt = 0, errors = 0,
  was_busy = true,
}
B.accepted = B.seq

local ARR = {}
local function arr(t) return setmetatable(t or {}, ARR) end

local escapes = { ['"'] = '\\"', ["\\"] = "\\\\", ["\n"] = "\\n", ["\r"] = "\\r", ["\t"] = "\\t" }
local function encode(v)
  local tv = type(v)
  if tv == "string" then
    return '"' .. v:gsub('[%c"\\]', function(c)
      return escapes[c] or string.format("\\u%04x", c:byte())
    end) .. '"'
  elseif tv == "number" then
    if v ~= v then return "0" end
    if v == math.huge then return "1e308" end
    if v == -math.huge then return "-1e308" end
    if v == math.floor(v) and math.abs(v) < 1e15 then return string.format("%.0f", v) end
    return string.format("%.14g", v)
  elseif tv == "boolean" then
    return v and "true" or "false"
  elseif tv == "table" then
    local out = {}
    if getmetatable(v) == ARR then
      for i = 1, #v do out[i] = encode(v[i]) end
      return "[" .. table.concat(out, ",") .. "]"
    end
    local keys = {}
    for k in pairs(v) do keys[#keys + 1] = tostring(k) end
    table.sort(keys)
    for i, k in ipairs(keys) do
      local val = v[k]
      if val == nil then val = v[tonumber(k)] end
      out[i] = encode(k) .. ":" .. encode(val)
    end
    return "{" .. table.concat(out, ",") .. "}"
  end
  return "null"
end

-- Balatro numbers can be plain numbers or (with some mods) big-number tables.
local function num(v)
  if type(v) == "number" then return v end
  return tonumber(tostring(v or 0)) or 0
end

-- Run fn and swallow errors, so one odd card never breaks the whole state file.
-- Each distinct error is logged once (first 30) to keep problems findable.
local logged, logged_n = {}, 0
local function try(fn, default)
  local ok, res = pcall(fn)
  if ok and res ~= nil then return res end
  if not ok and logged_n < 30 then
    local msg = tostring(res)
    if not logged[msg] then
      logged[msg] = true
      logged_n = logged_n + 1
      log("read error: " .. msg)
    end
  end
  return default
end

local function profile()
  return (G.PROFILES and G.SETTINGS and G.PROFILES[G.SETTINGS.profile]) or {}
end

------------------------------------------------------------------------
-- text: names and descriptions exactly as the game shows them
------------------------------------------------------------------------

local function clean(s)
  s = tostring(s or ""):gsub("%s+", " "):gsub("^ ", ""):gsub(" $", "")
  return s
end

local function dyna_text(obj)
  local parts = {}
  for _, s in ipairs(obj.strings or {}) do
    if type(s) == "table" and type(s.string) == "string" then parts[#parts + 1] = s.string end
  end
  if #parts > 3 then return parts[1] .. ".." .. parts[#parts] end
  return parts[1] or ""
end

-- Collect the text of a UI definition and free the text/sprite objects it made.
local function harvest(node, out, seen)
  if type(node) ~= "table" or seen[node] then return end
  seen[node] = true
  local cfg = node.config
  if node.n ~= nil and type(cfg) == "table" then
    if cfg.text ~= nil then
      out[#out + 1] = tostring(cfg.text)
    elseif type(cfg.ref_table) == "table" and cfg.ref_value and node.n == G.UIT.T then
      out[#out + 1] = tostring(cfg.ref_table[cfg.ref_value] or "")
    end
    local obj = cfg.object
    if type(obj) == "table" then
      if obj.strings then out[#out + 1] = dyna_text(obj) end
      if type(obj.remove) == "function" then pcall(obj.remove, obj) end
    end
    if type(node.nodes) == "table" then harvest(node.nodes, out, seen) end
    return
  end
  for i = 1, #node do harvest(node[i], out, seen) end
end

local function lines_text(lines)
  local rows = {}
  for i = 1, #(lines or {}) do
    local out = {}
    harvest(lines[i], out, {})
    local s = clean(table.concat(out))
    if s ~= "" then rows[#rows + 1] = s end
  end
  return table.concat(rows, " ")
end

local function ui_table_text(t)
  if type(t) ~= "table" then return "" end
  local text = lines_text(t.main)
  for _, box in ipairs(t.multi_box or {}) do
    local more = lines_text(box)
    if more ~= "" then text = text .. " | " .. more end
  end
  -- Name and tooltip nodes are not reported, but their objects still need freeing.
  if type(t.name) == "table" then harvest(t.name, {}, {}) end
  for _, info in ipairs(t.info or {}) do
    harvest(info, {}, {})
    if type(info) == "table" and type(info.name_styled) == "table" then harvest(info.name_styled, {}, {}) end
  end
  return clean(text)
end

local function center_name(c)
  if not c then return "?" end
  local s = try(function() return localize({ type = "name_text", set = c.set, key = c.key }) end)
  if type(s) == "string" and s ~= "ERROR" and s ~= "" then return clean(s) end
  return c.name or c.key or "?"
end

local MISPRINT = "+0 to +23 Mult (random every hand)"

local desc_cache = setmetatable({}, { __mode = "k" })
local function card_desc(card)
  if not desc_cache[card] then
    local text = try(function() return ui_table_text(card:generate_UIBox_ability_table()) end, "")
    if card.config.center_key == "j_misprint" and not card.debuff then text = MISPRINT end
    desc_cache[card] = text
  end
  return desc_cache[card]
end
local function forget_descs()
  for k in pairs(desc_cache) do desc_cache[k] = nil end
end

local function blind_desc(def)
  return try(function()
    local vars = def.vars
    if def.name == "The Ox" and G.GAME and G.GAME.current_round then
      vars = { localize(G.GAME.current_round.most_played_poker_hand, "poker_hands") }
    end
    local t = { type = "raw_descriptions", key = def.key, set = "Blind", vars = vars or {} }
    if type(def.loc_vars) == "function" then
      local res = def:loc_vars() or {}
      t.vars = res.vars or t.vars
      t.key = res.key or t.key
      t.set = res.set or t.set
    end
    return clean(table.concat(localize(t) or {}, " "))
  end, "")
end

local function tag_desc(key, live)
  return try(function()
    local proto = G.P_TAGS[key]
    local fake = live or {
      name = proto.name, key = key, config = proto.config or {},
      ability = { orbital_hand = "[" .. localize("k_poker_hand") .. "]" },
    }
    local vars = Tag.get_uibox_table(fake, {}, true)
    if type(proto.loc_vars) == "function" then
      vars = (proto:loc_vars({}, fake) or {}).vars or vars
    end
    return clean(table.concat(localize({ type = "raw_descriptions", set = "Tag", key = key, vars = vars or {} }) or {}, " "))
  end, "")
end

------------------------------------------------------------------------
-- readiness: can the game take an input right now?
------------------------------------------------------------------------

local function overlay_kind()
  if type(G.OVERLAY_MENU) ~= "table" then return "" end
  if G.STAGE == G.STAGES.RUN then
    if G.STATE == G.STATES.GAME_OVER then return "game_over" end
    local won = try(function() return G.OVERLAY_MENU:get_UIE_by_ID("from_game_won") end)
      or try(function() return G.OVERLAY_MENU:get_UIE_by_ID("win_cta") end)
    if won then return "win" end
  end
  return "popup"
end

-- True for the game's "new unlock" popup, as opposed to a menu the human opened.
local function is_unlock_popup()
  return try(function()
    local back = G.OVERLAY_MENU:get_UIE_by_ID("overlay_menu_back_button")
    return back ~= nil and back.config.button == "continue_unlock"
  end, false)
end

local function in_pack()
  local s, S = G.STATE, G.STATES
  return s == S.SMODS_BOOSTER_OPENED or s == S.TAROT_PACK or s == S.PLANET_PACK
    or s == S.SPECTRAL_PACK or s == S.STANDARD_PACK or s == S.BUFFOON_PACK
end

-- Returns "" when ready, else a short reason. "events" means only queued
-- animations are left, which a waiting command may override after WAIT_READY.
local function busy_reason()
  if not (G and G.STATES and G.CONTROLLER) then return "loading" end
  if overlay_kind() ~= "" then return "" end
  if G.screenwipe then return "transition" end
  for k, v in pairs(G.CONTROLLER.locks or {}) do
    if v then return "lock_" .. tostring(k) end
  end
  if G.STAGE == G.STAGES.MAIN_MENU then
    if G.STATE ~= G.STATES.MENU then return "splash" end
    return ""
  end
  if G.STAGE ~= G.STAGES.RUN then return "loading" end
  local s, S = G.STATE, G.STATES
  if s == S.GAME_OVER then return "game_over_screen" end
  if G.GAME and (G.GAME.STOP_USE or 0) > 0 then return "stop_use" end
  if G.play and G.play.cards and G.play.cards[1] then return "cards_in_play" end
  if s == S.SELECTING_HAND then
    if not (G.hand and G.hand.cards and G.hand.cards[1]) then return "drawing" end
  elseif s == S.SHOP then
    if not (G.shop and G.shop_jokers and G.shop_booster) then return "shop_opening" end
  elseif s == S.BLIND_SELECT then
    if not G.blind_select then return "blinds_opening" end
  elseif s == S.ROUND_EVAL then
    if not G.round_eval then return "round_eval_opening" end
  elseif in_pack() then
    if not (G.booster_pack and G.pack_cards and G.pack_cards.cards and G.pack_cards.cards[1]) then
      return "pack_opening"
    end
  else
    return "animating"
  end
  if not G.STATE_COMPLETE then return "animating" end
  local q = G.E_MANAGER and G.E_MANAGER.queues and G.E_MANAGER.queues.base or {}
  for _, ev in ipairs(q) do
    if ev.blocking and not ev.complete then return "events" end
  end
  return ""
end

------------------------------------------------------------------------
-- state.json
------------------------------------------------------------------------

local function stickers(c)
  local out = arr()
  local a = c.ability or {}
  if a.eternal then out[#out + 1] = "eternal" end
  if a.perishable then out[#out + 1] = "perishable:" .. tostring(a.perish_tally or "?") end
  if a.rental then out[#out + 1] = "rental" end
  if c.pinned then out[#out + 1] = "pinned" end
  return out
end

local function is_playing_card(c)
  local set = c.ability and c.ability.set
  return set == "Default" or set == "Enhanced"
end

local function card_info(i, c, opts)
  opts = opts or {}
  if c.facing == "back" and not opts.peek then
    return { i = i, facedown = true, name = "?", key = "", value = "?", suit = "?",
      sel = c.highlighted and true or false, sell = opts.sell and num(c.sell_cost) or nil }
  end
  local center = c.config and c.config.center or {}
  local t = {
    i = i,
    key = c.config and c.config.center_key or center.key or "",
    set = c.ability and c.ability.set or "",
    edition = c.edition and c.edition.type or "",
    debuff = c.debuff and true or false,
  }
  if is_playing_card(c) and c.base then
    t.value = c.base.value or "?"
    t.suit = c.base.suit or "?"
    t.nominal = c.base.nominal or 0
    t.enh = t.key
    t.seal = c.seal or ""
    t.name = t.value .. " of " .. t.suit
    t.sel = c.highlighted and true or false
    local bonus = c.ability.perma_bonus or 0
    if bonus ~= 0 then t.bonus_chips = bonus end
    if t.enh ~= "c_base" and opts.desc then t.desc = card_desc(c) end
  else
    t.name = center_name(center)
    t.stickers = stickers(c)
    if opts.desc then t.desc = card_desc(c) end
    local cons = c.ability and c.ability.consumeable
    if type(cons) == "table" and cons.max_highlighted then
      t.targets = { min = cons.min_highlighted or 1, max = cons.max_highlighted }
    end
  end
  if opts.sell then t.sell = num(c.sell_cost) end
  if opts.cost then t.cost = num(c.cost) end
  return t
end

local function area_info(area, opts)
  local out = arr()
  for i, c in ipairs(area and area.cards or {}) do
    out[#out + 1] = try(function() return card_info(i, c, opts) end, { i = i, name = "?" })
  end
  return out
end

local function blind_choices()
  local out = {}
  local rr = G.GAME.round_resets or {}
  for _, slot in ipairs({ "Small", "Big", "Boss" }) do
    local key = rr.blind_choices and rr.blind_choices[slot]
    local def = key and G.P_BLINDS[key]
    if def then
      local b = {
        key = key, name = center_name({ set = "Blind", key = key, name = def.name }),
        mult = def.mult or 1, dollars = def.dollars or 0,
        state = rr.blind_states and rr.blind_states[slot] or "",
        desc = blind_desc(def),
        chips = try(function()
          return get_blind_amount(rr.blind_ante or rr.ante or 1) * (def.mult or 1)
            * (G.GAME.starting_params.ante_scaling or 1)
        end, 0),
      }
      local tag = slot ~= "Boss" and rr.blind_tags and rr.blind_tags[slot]
      if tag and G.P_TAGS[tag] then
        local live = try(function()
          return G.blind_select and G.blind_select_opts and G.blind_select_opts[string.lower(slot)]:get_UIE_by_ID("tag_container").config.ref_table
        end)
        b.skip_tag = { key = tag, name = center_name({ set = "Tag", key = tag, name = G.P_TAGS[tag].name }), desc = tag_desc(tag, live) }
      end
      out[slot] = b
    end
  end
  return out
end

local function hand_preview()
  local hl = G.hand and G.hand.highlighted
  if not (hl and hl[1]) then return nil end
  for _, c in ipairs(hl) do if c.facing == "back" then return { hand = "?" } end end
  local key, _, poker_hands, scoring = G.FUNCS.get_poker_hand_info(hl)
  local h = key and G.GAME.hands[key]
  if not h then return nil end
  local idx = arr()
  for i, c in ipairs(G.hand.cards) do
    for _, s in ipairs(scoring or {}) do if s == c then idx[#idx + 1] = i end end
  end
  return { hand = key, level = num(h.level), chips = num(h.chips), mult = num(h.mult), scoring = idx,
    blocked_by_blind = G.boss_throw_hand and true or false }
end

local function has_save()
  return try(function()
    return love.filesystem.getInfo(tostring(G.SETTINGS.profile) .. "/save.jkr") ~= nil
  end, false)
end

local function build_state()
  local t = {
    t = os.time(), bridge = BRIDGE_VERSION, seq = B.seq or "", result = B.result,
    state = G.STATE or -1, stage = G.STAGE or -1,
    paused = G.SETTINGS and G.SETTINGS.paused and true or false,
    overlay = overlay_kind(),
    busy = busy_reason(),
  }
  if t.overlay == "popup" then t.unlock_popup = is_unlock_popup() end
  t.phase = "?"
  for k, v in pairs(G.STATES) do if v == G.STATE then t.phase = k end end
  if G.STAGE == G.STAGES.MAIN_MENU and G.STATE == G.STATES.MENU then t.phase = "MAIN_MENU" end
  if G.STAGE == G.STAGES.RUN and in_pack() then t.phase = "PACK_OPEN" end

  t.profile = { slot = G.SETTINGS and G.SETTINGS.profile or 1, name = profile().name or "" }

  -- Descriptions change after every action, so refresh them once things settle.
  if B.was_busy and t.busy == "" then forget_descs() end
  B.was_busy = t.busy ~= ""
  local desc = t.busy == ""

  if G.STAGE == G.STAGES.MAIN_MENU then t.saved_game = has_save() end
  local g = G.GAME
  if G.STAGE ~= G.STAGES.RUN or not g then return t end

  local cr, rr = g.current_round or {}, g.round_resets or {}
  t.ante = num(rr.ante)
  t.win_ante = g.win_ante or 8
  t.won = g.won and true or false
  t.round = num(g.round)
  t.money = num(g.dollars)
  t.spendable = num(g.dollars) - num(g.bankrupt_at)
  t.score = num(g.chips)
  t.target = num(g.blind and g.blind.chips)
  t.blind = g.blind and g.blind.name or ""
  local bdef = g.blind and g.blind.config and g.blind.config.blind
  t.blind_key = bdef and bdef.key or ""
  if t.blind ~= "" and bdef and bdef.key then
    t.blind_desc = g.blind.disabled and "(disabled)" or blind_desc(bdef)
  end
  t.blind_on_deck = g.blind_on_deck or ""
  -- blind_on_deck is only updated on the blind screen. This is right in the shop too.
  t.next_blind = "Boss"
  for _, slot in ipairs({ "Big", "Small" }) do
    local st = rr.blind_states and rr.blind_states[slot]
    if st ~= "Defeated" and st ~= "Skipped" and st ~= "Hide" then t.next_blind = slot end
  end
  t.hands_left = num(cr.hands_left)
  t.discards_left = num(cr.discards_left)
  t.hands_played = num(cr.hands_played)
  t.reroll_cost = num(cr.reroll_cost)
  t.free_rerolls = num(cr.free_rerolls)
  t.deck_left = G.deck and G.deck.cards and #G.deck.cards or 0
  t.deck_total = G.playing_cards and #G.playing_cards or 0
  t.hand_size = G.hand and G.hand.config and num(G.hand.config.card_limit) or 0
  t.hands_max = t.hand_size
  t.joker_slots = G.jokers and G.jokers.config and num(G.jokers.config.card_limit) or 0
  t.consumable_slots = G.consumeables and G.consumeables.config and num(G.consumeables.config.card_limit) or 0
  t.deck = try(function() return center_name(g.selected_back.effect.center) end, "")
  t.stake = g.stake or 1
  t.seed = g.pseudorandom and g.pseudorandom.seed or ""
  t.seeded = g.seeded and true or false
  t.challenge = g.challenge or ""

  t.hand = area_info(G.hand, { desc = desc })
  t.selected = try(hand_preview)
  t.jokers = area_info(G.jokers, { desc = desc, sell = true })
  t.consumables = area_info(G.consumeables, { desc = desc, sell = true })
  t.consumeables = t.consumables

  -- The shop stays open behind a pack bought there: list it as shop_waiting.
  local shop = arr()
  local waiting = in_pack() and G.shop ~= nil
  if G.STATE == G.STATES.SHOP or waiting then
    for _, src in ipairs({ { "card", G.shop_jokers }, { "voucher", G.shop_vouchers }, { "booster", G.shop_booster } }) do
      for _, c in ipairs(area_info(src[2], { desc = desc, cost = true })) do
        c.kind = src[1]
        shop[#shop + 1] = c
      end
    end
  end
  t.shop = waiting and arr() or shop
  if waiting then t.shop_waiting = shop end

  t.pack = arr()
  t.pack_choices = 0
  if in_pack() then
    t.pack = area_info(G.pack_cards, { desc = desc })
    t.pack_choices = num(g.pack_choices)
    t.pack_name = try(function() return center_name(SMODS.OPENED_BOOSTER.config.center) end, "")
  end

  t.blind_choices = try(blind_choices, {})
  t.can_reroll_boss = try(function()
    return G.blind_select ~= nil and g.dollars - g.bankrupt_at >= 10
      and (g.used_vouchers.v_retcon or (g.used_vouchers.v_directors_cut and not rr.boss_rerolled)) and true or false
  end, false)

  t.hand_levels = {}
  for k, h in pairs(g.hands or {}) do
    if h.visible then
      t.hand_levels[k] = { level = num(h.level), chips = num(h.chips), mult = num(h.mult), played = num(h.played) }
    end
  end
  t.vouchers = arr()
  for k, v in pairs(g.used_vouchers or {}) do
    if v and G.P_CENTERS[k] then t.vouchers[#t.vouchers + 1] = center_name(G.P_CENTERS[k]) end
  end
  table.sort(t.vouchers)
  t.tags = arr()
  for _, tag in ipairs(g.tags or {}) do
    t.tags[#t.tags + 1] = { key = tag.key, name = center_name({ set = "Tag", key = tag.key, name = tag.name }), desc = tag_desc(tag.key, tag) }
  end
  return t
end

local function write_state()
  if not (G and G.STATES and G.STAGES) then return end
  B.state = build_state()
  B.state_at = love.timer.getTime()
  write_file(STATE_PATH, encode(B.state))
end

------------------------------------------------------------------------
-- queries: collection, profiles, deck (answered over HTTP or through reply.json)
------------------------------------------------------------------------

local FAKE_ZERO = { "bonus", "perma_bonus", "perma_x_chips", "perma_mult", "perma_x_mult", "perma_h_chips",
  "perma_h_x_chips", "perma_h_mult", "perma_h_x_mult", "perma_p_dollars", "perma_h_dollars", "perma_repetitions",
  "perma_score", "perma_h_score", "perma_x_score", "perma_h_x_score", "perma_blind_size", "perma_h_blind_size",
  "perma_x_blind_size", "perma_h_x_blind_size", "card_limit", "extra_slots_used", "h_size", "d_size", "mult",
  "h_mult", "h_x_mult", "h_dollars", "p_dollars", "t_mult", "t_chips", "h_chips" }

-- A card-shaped table for the description code. Real Card objects are avoided:
-- creating one mid-run advances the run's RNG and marks jokers as already seen.
local function fake_card(center)
  local a = {}
  for _, k in ipairs(FAKE_ZERO) do a[k] = 0 end
  for k, v in pairs(center.config or {}) do a[k] = type(v) == "table" and copy_table(v) or v end
  a.name, a.set, a.effect, a.order = center.name or center.key, center.set, center.effect, center.order
  a.x_mult = a.Xmult or a.x_mult or 1
  a.type = a.type or ""
  if center.consumeable then a.consumeable = center.config end
  if a.name == "Invisible Joker" then a.invis_rounds = 0 end
  if a.name == "To Do List" then a.to_do_poker_hand = "High Card" end
  if a.name == "Caino" then a.caino_xmult = 1 end
  if a.name == "Yorick" then a.yorick_discards = a.extra.discards end
  if a.name == "Loyalty Card" then a.loyalty_remaining = a.extra.every end
  return setmetatable({ ability = a, base = {}, children = {}, states = {},
    config = { center = center, center_key = center.key, card = {} } }, { __index = Card })
end

local function center_desc(c)
  if c.key == "j_misprint" and c.discovered and c.unlocked then return MISPRINT end
  local text = try(function() return ui_table_text(fake_card(c):generate_UIBox_ability_table()) end, "")
  if text == "" then
    text = try(function() return ui_table_text(generate_card_ui(c)) end, "")
  end
  return text
end

local function back_desc(c)
  return try(function()
    local out = {}
    harvest(Back.generate_UI({ name = c.name, effect = { center = c, config = c.config or {} } }), out, {})
    return clean(table.concat(out, " "))
  end, "")
end

local POOLS = {
  { "joker", "Joker" }, { "tarot", "Tarot" }, { "planet", "Planet" }, { "spectral", "Spectral" },
  { "voucher", "Voucher" }, { "deck", "Back" }, { "booster", "Booster" }, { "edition", "Edition" },
  { "enhancement", "Enhanced" }, { "seal", "Seal" }, { "tag", "Tag" }, { "blind" }, { "stake", "Stake" }, { "challenge" },
}

local function pool_centers(name, pool)
  local list = {}
  if name == "blind" then
    for k, v in pairs(G.P_BLINDS) do list[#list + 1] = v; v.key = v.key or k end
    table.sort(list, function(a, b) return (a.order or 0) < (b.order or 0) end)
  elseif name == "challenge" then
    for _, v in ipairs(G.CHALLENGES or {}) do list[#list + 1] = v end
  else
    for _, v in ipairs(G.P_CENTER_POOLS[pool] or {}) do list[#list + 1] = v end
    if name == "deck" then table.sort(list, function(a, b) return (a.order or 0) < (b.order or 0) end) end
  end
  local out = {}
  for _, v in ipairs(list) do
    local hidden = v.omit or v.wip or try(function() return SMODS.hide_from_collection(v) end, false)
    if not hidden then out[#out + 1] = v end
  end
  return out
end

local function challenge_unlocked(c, i)
  return try(function() return SMODS.challenge_is_unlocked(c, i) and true or false end, false)
end

local function stake_unlocked(stake_key, deck_key)
  return try(function() return SMODS.stake_is_unlocked(stake_key, deck_key) and true or false end, false)
end

local RARITY = { "common", "uncommon", "rare", "legendary" }

local function collection_item(name, c, i, with_desc)
  if name == "challenge" then
    return { key = c.id, index = i, unlocked = challenge_unlocked(c, i),
      name = try(function() return localize(c.id, "challenge_names") end, c.name or c.id),
      completed = try(function() return profile().challenge_progress.completed[c.id] and true or false end, false) }
  end
  local set = ({ blind = "Blind", tag = "Tag", stake = "Stake" })[name] or c.set
  local item = { key = c.key, name = center_name({ set = set, key = c.key, name = c.name }) }
  if name == "seal" then
    item.name = try(function()
      return clean(localize({ type = "name_text", set = "Other", key = string.lower(c.key) .. "_seal" }))
    end, c.key)
  end
  if name == "stake" then
    item.index = i
  elseif name ~= "enhancement" and name ~= "seal" then
    item.discovered = c.discovered and true or false
  end
  if name == "joker" or name == "deck" or name == "voucher" then item.unlocked = c.unlocked ~= false end
  if name == "joker" then
    item.rarity = RARITY[c.rarity] or tostring(c.rarity)
    item.cost = c.cost
    item.won_stake = try(function() return get_joker_win_sticker(c, true) end, 0)
  elseif name == "deck" then
    item.won_stake = try(function() return get_deck_win_stake(c.key) end, 0)
    local best = 0
    for n, s in ipairs(G.P_CENTER_POOLS.Stake or {}) do if stake_unlocked(s.key, c.key) then best = n end end
    item.max_stake = item.unlocked and best or 0
  end
  if with_desc then
    if name == "blind" then
      item.desc = c.discovered and blind_desc(c) or "Not discovered yet: defeat this blind"
      item.boss = c.boss and true or false
    elseif name == "tag" then
      item.desc = c.discovered and tag_desc(c.key) or "Not discovered yet"
    elseif name == "deck" then
      item.desc = back_desc(c)
    elseif name == "seal" then
      item.desc = try(function()
        return clean(table.concat(localize({ type = "raw_descriptions", set = "Other", key = string.lower(c.key) .. "_seal", vars = {} }), " "))
      end, "")
    elseif name == "stake" then
      item.desc = try(function()
        local vars = type(c.loc_vars) == "function" and (c:loc_vars({}) or {}).vars or {}
        return clean(table.concat(localize({ type = "raw_descriptions", set = "Stake", key = c.key, vars = vars }), " "))
      end, "")
    else
      item.desc = center_desc(c)
    end
  end
  return item
end

local function query_collection(cmd)
  local want = string.lower(cmd.set or "")
  if want == "back" then want = "deck" end
  if want == "consumable" then want = "tarot" end
  local filter = string.lower(cmd.filter or "")
  if filter ~= "" and filter ~= "discovered" and filter ~= "undiscovered" and filter ~= "locked" then
    return "bad_filter:" .. filter
  end
  pcall(set_discover_tallies)
  pcall(set_profile_progress)
  local p = profile()
  local data = { profile = { slot = G.SETTINGS.profile, name = p.name or "" }, sets = {} }
  local found = want == ""
  for _, def in ipairs(POOLS) do
    local name = def[1]
    if want == "" or want == name then
      found = true
      local items, total, disc, unl = arr(), 0, 0, 0
      for i, c in ipairs(pool_centers(name, def[2])) do
        local it = try(function() return collection_item(name, c, i, want ~= "") end, { key = tostring(c.key or c.id) })
        total = total + 1
        if it.discovered then disc = disc + 1 end
        if it.unlocked then unl = unl + 1 end
        if filter == "" or (filter == "discovered" and it.discovered)
          or (filter == "undiscovered" and it.discovered == false)
          or (filter == "locked" and it.unlocked == false) then
          items[#items + 1] = it
        end
      end
      local s = { total = total, items = want ~= "" and items or nil }
      if name ~= "stake" and name ~= "challenge" and name ~= "enhancement" and name ~= "seal" then s.discovered = disc end
      if name == "joker" or name == "deck" or name == "voucher" or name == "challenge" then s.unlocked = unl end
      data.sets[name] = s
    end
  end
  if not found then return "unknown_set:" .. want end
  local stats = {}
  for k, v in pairs(p.career_stats or {}) do if type(v) == "number" then stats[k] = v end end
  data.career = stats
  data.high_scores = {}
  for k, v in pairs(p.high_scores or {}) do
    if type(v) == "table" then data.high_scores[k] = num(v.amt) end
  end
  data.progress = {}
  for k, v in pairs(p.progress or {}) do
    if type(v) == "table" and v.of then data.progress[k] = { done = num(v.tally), of = num(v.of) } end
  end
  return "ok", data
end

local function read_profile(slot)
  return try(function()
    local s = get_compressed(slot .. "/profile.jkr")
    return s and STR_UNPACK(s)
  end)
end

local function query_profiles()
  local out = arr()
  for slot = 1, 3 do
    local p = slot == G.SETTINGS.profile and profile() or read_profile(slot)
    local item = { slot = slot, active = slot == G.SETTINGS.profile, empty = p == nil }
    if p then
      item.name = (p.name and p.name ~= "") and p.name or ("P" .. slot)
      item.wins = p.career_stats and num(p.career_stats.c_wins) or 0
      item.losses = p.career_stats and num(p.career_stats.c_losses) or 0
      local d = p.progress and p.progress.discovered
      if d then item.discovered = { done = num(d.tally), of = num(d.of) } end
      item.saved_game = try(function() return love.filesystem.getInfo(slot .. "/save.jkr") ~= nil end, false)
    end
    out[#out + 1] = item
  end
  return "ok", { active = G.SETTINGS.profile, profiles = out }
end

-- Same information as the in-game deck view: what is left, never the draw order.
local function query_deck()
  if G.STAGE ~= G.STAGES.RUN or not G.playing_cards then return "not_in_run" end
  local cards = arr()
  local list = {}
  local facedown = {}
  for _, c in ipairs(G.hand and G.hand.cards or {}) do if c.facing == "back" then facedown[c] = true end end
  for _, c in ipairs(G.playing_cards) do list[#list + 1] = c end
  table.sort(list, function(a, b)
    if a.base.suit ~= b.base.suit then return tostring(a.base.suit) < tostring(b.base.suit) end
    return (a.base.id or 0) > (b.base.id or 0)
  end)
  local hidden = 0
  for i, c in ipairs(list) do
    local t = card_info(i, c, { peek = true })
    t.i, t.sel = nil, nil
    -- Face-down cards in hand look like deck cards, so the view gives nothing away.
    t.in_deck = c.area == G.deck or facedown[c] or false
    if facedown[c] then hidden = hidden + 1 end
    cards[#cards + 1] = t
  end
  return "ok", { total = #cards, left = #G.deck.cards, facedown_in_hand = hidden, cards = cards }
end

------------------------------------------------------------------------
-- extra info for players: best hands and what's left to draw
------------------------------------------------------------------------

local best_hands = assert(SMODS.load_file("hands.lua"))().best

local function get_best_hands()
  local blind = G.GAME.blind
  local boss = blind and not blind.disabled and blind or nil
  local limits = boss and boss.debuff or {}
  return best_hands(G.hand.cards, {
    evaluate = evaluate_poker_hand, order = G.handlist, levels = G.GAME.hands, num = num, arr = arr,
    splash = next(find_joker("Splash")) ~= nil,
    halve = boss and boss.name == "The Flint" or false,
    min = limits.h_size_ge, max = limits.h_size_le,
    blocked = function(cards, results, hand)
      if not boss then return false end
      -- The last argument means "only checking", like the game's own warning when cards are selected.
      local triggered = blind.triggered
      local ok, res = pcall(blind.debuff_hand, blind, cards, results, hand, true)
      blind.triggered = triggered
      return ok and res and true or false
    end,
  })
end

local function player_info()
  local info = {}
  if G.STAGE ~= G.STAGES.RUN or busy_reason() ~= "" or overlay_kind() ~= "" then return info end
  if not (G.hand and G.hand.cards and G.hand.cards[1]) then return info end
  if G.STATE == G.STATES.SELECTING_HAND then info.best_hands = try(get_best_hands) end
  if G.STATE == G.STATES.SELECTING_HAND or in_pack() then
    info.draw_pile = try(function()
      local _, deck = query_deck()
      local left = arr()
      for _, c in ipairs(deck.cards) do if c.in_deck then left[#left + 1] = c end end
      return left
    end)
  end
  return info
end

-- The game's own card objects, for keeping track of them while a list of moves runs.
local function card_areas()
  local out = {}
  if G.STAGE ~= G.STAGES.RUN then return out end
  local function add(name, area) if area and area.cards then out[name] = area.cards end end
  add("hand", G.hand)
  add("joker", G.jokers)
  add("consumable", G.consumeables)
  if G.shop then
    add("card", G.shop_jokers)
    add("voucher", G.shop_vouchers)
    add("booster", G.shop_booster)
  end
  if in_pack() then add("pack", G.pack_cards) end
  return out
end

local QUERIES = { collection = query_collection, profiles = query_profiles, deck = query_deck }

------------------------------------------------------------------------
-- actions
------------------------------------------------------------------------

local function parse_cmd()
  local s = read_file(CMD_PATH)
  if not s or s == "" then return nil end
  local t = {}
  for k, v in s:gmatch("([%w_]+)=([^\r\n]*)") do t[k] = v end
  return t
end

local function index_of(c, key)
  return tonumber(c[key or "idx"] or c.i or "") or 0
end

-- Highlight exactly these hand cards. Returns nil on success, else an error.
local function select_cards(s)
  local cards = G.hand and G.hand.cards or {}
  local want, count = {}, 0
  for d in tostring(s or ""):gmatch("%d+") do
    local i = tonumber(d)
    if not cards[i] then return "bad_card_index:" .. d end
    if not want[i] then want[i] = true; count = count + 1 end
  end
  if count > (G.hand and G.hand.config.highlighted_limit or 5) then return "too_many_cards" end
  local list = {}
  for i in pairs(want) do list[#list + 1] = cards[i] end
  G.hand:unhighlight_all()
  for _, c in ipairs(list) do
    if not c.highlighted then G.hand:add_to_highlighted(c, true) end
  end
  for _, c in ipairs(list) do if not c.highlighted then return "too_many_cards" end end
  return nil
end

-- Ask one of the game's own can_* button checks whether the button is live.
local function button_live(check, card)
  local e = { config = { ref_table = card }, states = {}, children = {}, UIBox = { states = {}, alignment = { offset = {} } } }
  local ok = pcall(G.FUNCS[check], e)
  return ok and e.config.button ~= nil
end

local function as_button(card, id)
  return { config = { ref_table = card, id = id }, children = {}, states = {} }
end

-- Shared by "use" (held consumable) and "pick" (pack card).
local function prepare_consumable(card, c)
  if c.cards and c.cards ~= "" then
    if not (G.hand and G.hand.cards and G.hand.cards[1]) then return "no_hand_cards" end
    local err = select_cards(c.cards)
    if err then return err end
  elseif G.hand and G.hand.highlighted and G.hand.highlighted[1] then
    G.hand:unhighlight_all()
  end
  if not card:can_use_consumeable() then
    local cons = card.ability.consumeable
    local mh = type(cons) == "table" and cons.max_highlighted
    local got = G.hand and G.hand.highlighted and #G.hand.highlighted or 0
    if mh and (got < (cons.min_highlighted or 1) or got > mh) then
      return "needs_targets:" .. tostring(cons.min_highlighted or 1) .. "-" .. tostring(mh)
    end
    return "cannot_use_now"
  end
  if card:check_use() then return "no_space" end
  return nil
end

local function find_deck(s)
  if not s or s == "" then return G.P_CENTERS.b_red end
  s = string.lower(s)
  for _, d in ipairs(G.P_CENTER_POOLS.Back) do
    local name = string.lower(d.name or "")
    if s == string.lower(d.key) or "b_" .. s == string.lower(d.key) or s == name or s .. " deck" == name
      or s == string.lower(center_name(d)) then
      return d
    end
  end
end

-- Anything still queued for disk belongs to the current profile, so flush first.
local function flush_saves()
  local h = G.FILE_HANDLER
  if h and (h.run or h.progress or h.settings or h.metrics) then
    h.force = true
    h.update_queued = true
    return false
  end
  return true
end

local function switch_profile(slot, name)
  if type(G.OVERLAY_MENU) == "table" then G.FUNCS.exit_overlay_menu() end
  G.focused_profile = slot
  G.PROFILES[slot] = G.PROFILES[slot] or {}
  G.PROFILES[slot].name = name
  G.FUNCS.load_profile()
  return "ok"
end

local function at_menu()
  return G.STAGE == G.STAGES.MAIN_MENU and G.STATE == G.STATES.MENU
end

local A = {}

local function play_or_discard(c, check, func)
  if G.STATE ~= G.STATES.SELECTING_HAND then return "wrong_state:" .. tostring(G.STATE) end
  if not (c.cards or ""):find("%d") then return "no_cards" end
  local err = select_cards(c.cards)
  if err then return err end
  if not button_live(check) then
    if #G.hand.highlighted > 5 then return "too_many_cards" end
    return check == "can_play" and "cannot_play" or "cannot_discard"
  end
  G.FUNCS[func]({ config = {} })
  return "ok"
end

function A.play(c) return play_or_discard(c, "can_play", "play_cards_from_highlighted") end

function A.discard(c)
  if G.STATE == G.STATES.SELECTING_HAND and num(G.GAME.current_round.discards_left) <= 0 then return "no_discards_left" end
  return play_or_discard(c, "can_discard", "discard_cards_from_highlighted")
end

function A.select(c)
  if G.STATE ~= G.STATES.SELECTING_HAND and not in_pack() then return "wrong_state:" .. tostring(G.STATE) end
  return select_cards(c.cards) or "ok"
end

function A.sort(c)
  if not (G.hand and G.hand.cards and G.hand.cards[1]) then return "no_hand_cards" end
  if c.by == "suit" then G.FUNCS.sort_hand_suit({}) else G.FUNCS.sort_hand_value({}) end
  return "ok"
end

function A.move(c)
  local area = ({ joker = G.jokers, consumable = G.consumeables, hand = G.hand })[c.area or "joker"]
  if not (area and area.cards) then return "bad_area" end
  local from, to = index_of(c, "from"), index_of(c, "to")
  if not area.cards[from] or not area.cards[to] then return "bad_index" end
  local card = area.cards[from]
  if card.pinned then return "card_pinned" end
  table.remove(area.cards, from)
  table.insert(area.cards, to, card)
  area:set_ranks()
  area:align_cards()
  return "ok"
end

function A.select_blind(c)
  if not (G.STATE == G.STATES.BLIND_SELECT and G.blind_select) then return "not_blind_select" end
  local key = G.GAME.blind_on_deck or "Small"
  if c.blind and c.blind ~= "" and c.blind ~= key then return "only_on_deck_now:" .. tostring(key) end
  local box = G.blind_select_opts and G.blind_select_opts[string.lower(key)]
  local el = box and box.get_UIE_by_ID and box:get_UIE_by_ID("select_blind_button")
  if not el then return "select_button_not_found" end
  G.FUNCS.select_blind(el)
  return "ok"
end

function A.skip_blind()
  if not (G.STATE == G.STATES.BLIND_SELECT and G.blind_select) then return "not_blind_select" end
  local key = G.GAME.blind_on_deck or "Small"
  if key == "Boss" then return "cannot_skip_boss" end
  local box = G.blind_select_opts and G.blind_select_opts[string.lower(key)]
  local tag = box and box.get_UIE_by_ID and box:get_UIE_by_ID("tag_container")
  if not tag then return "skip_button_not_found" end
  G.FUNCS.skip_blind({ UIBox = box, config = {} })
  return "ok"
end

function A.reroll_boss()
  if not (G.STATE == G.STATES.BLIND_SELECT and G.blind_select) then return "not_blind_select" end
  local v = G.GAME.used_vouchers
  if not (v.v_retcon or v.v_directors_cut) then return "needs_directors_cut_voucher" end
  if not v.v_retcon and G.GAME.round_resets.boss_rerolled then return "already_rerolled_this_ante" end
  if G.GAME.dollars - G.GAME.bankrupt_at < 10 then return "too_expensive" end
  G.FUNCS.reroll_boss({ config = {}, children = {} })
  return "ok"
end

function A.cash_out()
  if not (G.STATE == G.STATES.ROUND_EVAL and G.round_eval) then return "not_round_eval" end
  G.FUNCS.cash_out({ config = {} })
  return "ok"
end

function A.shop_next()
  if not (G.STATE == G.STATES.SHOP and G.shop) then return "not_shop" end
  G.FUNCS.toggle_shop({ config = {} })
  return "ok"
end

function A.reroll()
  if G.STATE ~= G.STATES.SHOP then return "not_shop" end
  if not button_live("can_reroll") then return "too_expensive" end
  G.FUNCS.reroll_shop({ config = {} })
  return "ok"
end

function A.buy(c)
  if not (G.STATE == G.STATES.SHOP and G.shop) then return "not_shop" end
  local kind = c.kind or "card"
  local area = ({ card = G.shop_jokers, joker = G.shop_jokers, voucher = G.shop_vouchers, booster = G.shop_booster })[kind]
  if not area then return "bad_kind" end
  local card = area.cards and area.cards[index_of(c)]
  if not card then return "no_shop_card" end
  local cost = num(card.cost)
  if cost > 0 and cost > num(G.GAME.dollars) - num(G.GAME.bankrupt_at) then return "too_expensive" end
  -- Boosters and vouchers are opened/redeemed on the spot, which is the "use" path.
  if kind == "booster" or kind == "voucher" then
    G.FUNCS.use_card(as_button(card))
    return "ok"
  end
  if c.use == "1" then
    if not card.ability.consumeable then return "not_a_consumable" end
    if not card:can_use_consumeable() then return "cannot_use_now" end
    if card:check_use() then return "no_space" end
    G.FUNCS.buy_from_shop(as_button(card, "buy_and_use"))
    return "ok"
  end
  if G.FUNCS.buy_from_shop(as_button(card, "buy")) == false then return "no_space" end
  return "ok"
end

function A.sell(c)
  local where = c.area or "joker"
  local area = ({ joker = G.jokers, consumable = G.consumeables })[where]
  if not area then return "bad_area" end
  local card = area.cards and area.cards[index_of(c)]
  if not card then return where == "joker" and "no_joker" or "no_consumable" end
  if not card:can_sell_card() then return "cannot_sell" end
  G.FUNCS.sell_card(as_button(card))
  return "ok"
end

function A.use(c)
  local card = G.consumeables and G.consumeables.cards and G.consumeables.cards[index_of(c)]
  if not card then return "no_consumable" end
  local err = prepare_consumable(card, c)
  if err then return err end
  G.FUNCS.use_card(as_button(card))
  return "ok"
end

function A.pick(c)
  if not (in_pack() and G.booster_pack) then return "no_pack" end
  local card = G.pack_cards and G.pack_cards.cards and G.pack_cards.cards[index_of(c)]
  if not card then return "no_pack_card" end
  if card.ability.consumeable then
    local to_slot = try(function() return booster_obj and card:selectable_from_pack(booster_obj) end)
    if to_slot then
      if not button_live("can_select_from_booster", card) then return "no_space" end
    else
      local err = prepare_consumable(card, c)
      if err then return err end
    end
  elseif card.ability.set == "Joker" and not button_live("can_select_card", card) then
    return "no_space"
  end
  G.FUNCS.use_card(as_button(card))
  return "ok"
end

function A.skip_booster()
  if not (in_pack() and G.booster_pack) then return "no_pack" end
  if not button_live("can_skip_booster") then return "cannot_skip_now" end
  G.FUNCS.skip_booster({ config = {} })
  return "ok"
end

function A.dismiss()
  local kind = overlay_kind()
  if kind == "" then return "no_overlay" end
  if kind == "game_over" then return "run_is_over:use_new_run_or_menu" end
  if kind == "popup" then G.FUNCS.continue_unlock() else G.FUNCS.exit_overlay_menu() end
  return "ok"
end

function A.menu()
  if at_menu() then return "ok" end
  if G.STAGE ~= G.STAGES.RUN then return "wrong_state:" .. tostring(G.STATE) end
  if type(G.OVERLAY_MENU) == "table" then G.FUNCS.exit_overlay_menu() end
  G.FUNCS.go_to_menu({ config = {} })
  return "ok"
end

local function load_save()
  if not has_save() then return nil end
  local save = G.SAVED_GAME or try(function()
    local s = get_compressed(tostring(G.SETTINGS.profile) .. "/save.jkr")
    return s and STR_UNPACK(s)
  end)
  if save and save.VERSION and save.VERSION >= "0.9.2" then return save end
end

function A.continue_run()
  if not at_menu() then return "not_main_menu" end
  if not flush_saves() then return "WAIT:saving" end
  local save = load_save()
  if not save then return "no_saved_game" end
  if type(G.OVERLAY_MENU) == "table" then G.FUNCS.exit_overlay_menu() end
  G.SAVED_GAME = save
  G.SETTINGS.current_setup = "Continue"
  G.FUNCS.start_run(nil, { savetext = save })
  return "ok"
end

function A.new_run(c)
  local over = G.STAGE == G.STAGES.RUN and G.STATE == G.STATES.GAME_OVER
  if not (at_menu() or over) then return "not_main_menu" end
  if not flush_saves() then return "WAIT:saving" end

  local args = {}
  if c.challenge and c.challenge ~= "" then
    for i, ch in ipairs(G.CHALLENGES or {}) do
      if ch.id == c.challenge or tostring(i) == c.challenge then
        if not challenge_unlocked(ch, i) then return "challenge_locked" end
        args = { stake = 1, challenge = ch }
      end
    end
    if not args.challenge then return "unknown_challenge" end
  else
    local deck = find_deck(c.deck)
    if not deck then return "unknown_deck" end
    if deck.unlocked == false then return "deck_locked" end
    local stake = tonumber(c.stake or "1")
    local sdef = stake and G.P_CENTER_POOLS.Stake[stake]
    if not sdef then return "unknown_stake" end
    if stake > 1 and not stake_unlocked(sdef.key, deck.key) then return "stake_locked" end
    args = { stake = stake, deck_choice = deck }
    if c.seed and c.seed ~= "" then
      local seed = string.upper(c.seed)
      if not seed:match("^[%w]+$") or #seed > 8 then return "bad_seed" end
      args.seed = seed
    end
  end

  local save = not over and load_save()
  if save then
    if c.force ~= "1" then return "saved_game_exists:use_continue_run_or_force" end
    if save.GAME and not save.GAME.won and profile().high_scores then
      profile().high_scores.current_streak.amt = 0  -- same as the game's own New Run button
    end
  end
  if type(G.OVERLAY_MENU) == "table" then G.FUNCS.exit_overlay_menu() end
  G.SETTINGS.current_setup = "New Run"
  G.FUNCS.start_run(nil, args)
  return "ok"
end

function A.load_profile(c)
  if not at_menu() then return "not_main_menu" end
  local slot = index_of(c, "slot")
  if slot < 1 or slot > 3 or slot ~= math.floor(slot) then return "bad_slot" end
  if slot == G.SETTINGS.profile then return "ok" end
  if not flush_saves() then return "WAIT:saving" end
  local p = read_profile(slot)
  if not p then return "empty_slot:use_create_profile" end
  return switch_profile(slot, p.name or ("P" .. slot))
end

function A.create_profile(c)
  if not at_menu() then return "not_main_menu" end
  local name = clean((c.name or ""):gsub("[^%w _%-]", "")):sub(1, 16)
  if name == "" then return "needs_name" end
  local slot = index_of(c, "slot")
  local function free(s)
    return s ~= G.SETTINGS.profile and love.filesystem.getInfo(s .. "/profile.jkr") == nil
      and love.filesystem.getInfo(s .. "/save.jkr") == nil
  end
  if slot == 0 then
    for s = 1, 3 do if free(s) then slot = s; break end end
    if slot == 0 then return "no_free_slot" end
  end
  if slot < 1 or slot > 3 or slot ~= math.floor(slot) then return "bad_slot" end
  if not free(slot) then return "slot_in_use" end
  if not flush_saves() then return "WAIT:saving" end
  return switch_profile(slot, name)
end

-- Allowed while an overlay (win screen, unlock popup, game over) is up.
local OVERLAY_OK = { dismiss = true, menu = true, new_run = true, continue_run = true,
  load_profile = true, create_profile = true }

local function do_action(c)
  local a = c.action
  if not a or a == "" then return "no_action" end
  if QUERIES[a] then
    return QUERIES[a](c)
  end
  if not A[a] then return "unknown_action:" .. tostring(a) end
  local overlay = overlay_kind()
  if overlay ~= "" and not OVERLAY_OK[a] then return "overlay_open:" .. overlay end
  return A[a](c)
end

------------------------------------------------------------------------
-- save safety
------------------------------------------------------------------------

-- Deck popups and menus leave the deck being looked at in G.GAME.viewed_back. Saved
-- with a run, it turns into plain text, and loading that save crashes the game. It's
-- only a menu leftover, so keep it out of saves and strip it from saves that have it.
if type(save_run) == "function" then
  local original_save_run = save_run
  function save_run(...)
    local game = G.GAME
    local viewed = game and game.viewed_back
    if game then game.viewed_back = nil end
    local ok, err = pcall(original_save_run, ...)
    if game then game.viewed_back = viewed end
    if not ok then error(err, 0) end
  end
else
  log("WARNING: save_run not found, saves are not protected")
end

if Game and Game.start_run then
  local original_start_run = Game.start_run
  function Game:start_run(args)
    local saved = args and args.savetext and args.savetext.GAME
    if saved and saved.viewed_back ~= nil then
      log("repaired save: removed leftover viewed_back")
      saved.viewed_back = nil
    end
    return original_start_run(self, args)
  end
else
  log("WARNING: Game.start_run not found, saves are not repaired")
end

------------------------------------------------------------------------
-- main loop
------------------------------------------------------------------------

-- cb(result, data) answers a command from the server. Commands from cmd.txt have none.
local function finish(c, result, data, cb)
  if data and not cb and not write_file(REPLY_PATH, encode({ seq = c.seq, data = data })) then
    result = "cannot_write_reply"
  end
  B.pending = nil
  B.seq = c.seq
  B.result = result
  B.was_busy = true  -- forces fresh descriptions
  log("seq " .. tostring(c.seq) .. " " .. tostring(c.action) .. " -> " .. result)
  local ok, err = pcall(write_state)
  if not ok then log("state error: " .. tostring(err)) end
  if cb then cb(result, data) end
end

local function step_pending(dt)
  local p = B.pending
  p.waited = p.waited + dt
  local expired = p.waited >= WAIT_READY
  if not QUERIES[p.cmd.action or ""] then
    local why = busy_reason()
    if why ~= "" and not (why == "pack_opening" and p.cmd.action == "skip_booster" and expired) then
      if not expired then return end
      if why ~= "events" then return finish(p.cmd, "busy:" .. why, nil, p.cb) end
    end
  end
  local ok, res, data = pcall(do_action, p.cmd)
  res = ok and tostring(res) or ("err:" .. tostring(res))
  if res:sub(1, 5) == "WAIT:" then
    if not expired then return end
    res = "busy:" .. res:sub(6)
  end
  finish(p.cmd, res, data, p.cb)
end

local function tick(dt)
  dt = dt or 0
  B.wt = B.wt + dt
  B.rt = B.rt + dt
  if B.rt >= 0.1 then
    local passed = B.rt
    B.rt = 0
    if not (G and G.STATES and G.STAGES and G.CONTROLLER) then return end
    if not B.pending then
      local c = parse_cmd()
      if c and c.seq and c.seq ~= B.accepted then
        B.accepted = c.seq
        pcall(write_file, SEQ_PATH, tostring(c.seq))
        pcall(write_file, CMD_PATH, "")
        B.pending = { cmd = c, waited = 0 }
      end
    end
    if B.pending then step_pending(passed) end
  end
  if B.wt >= 0.2 or (B.state_at and love.timer.getTime() - B.state_at > 1) then
    B.wt = 0
    write_state()
  end
end

------------------------------------------------------------------------
-- HTTP server
------------------------------------------------------------------------

-- 48 hex digits from the operating system's secure random source.
local function random_token()
  local bytes
  if package.config:sub(1, 1) == "\\" then
    local ffi = require("ffi")
    ffi.cdef("long __stdcall BCryptGenRandom(void *alg, unsigned char *buf, unsigned long len, unsigned long flags);")
    local buf = ffi.new("unsigned char[24]")
    assert(ffi.load("bcrypt").BCryptGenRandom(nil, buf, 24, 2) == 0, "BCryptGenRandom failed")
    bytes = ffi.string(buf, 24)
  else
    local f = assert(io.open("/dev/urandom", "rb"))
    bytes = f:read(24)
    f:close()
  end
  return (bytes:gsub(".", function(c) return string.format("%02x", c:byte()) end))
end

local function load_token()
  local token = (os.getenv("BALATRO_TOKEN") or ""):match("%S+")
  if token then return token, "BALATRO_TOKEN" end
  token = (read_file(TOKEN_PATH) or ""):match("%S+")
  if not token then
    token = random_token()
    assert(write_file(TOKEN_PATH, token .. "\n"), "can't write " .. TOKEN_PATH)
  end
  return token, TOKEN_PATH
end

local server
local function start_server()
  local port = tonumber(os.getenv("BALATRO_PORT") or "") or 8765
  if port == 0 then return log("server is off (BALATRO_PORT=0)") end
  local host = os.getenv("BALATRO_HOST")
  local token, source = load_token()
  local http_n = 0
  server = assert(SMODS.load_file("server.lua"))().new({
    host = (host and host ~= "") and host or "0.0.0.0", port = port, token = token,
    encode = encode, decode = JSON.decode, arr = arr, log = log,
    turns = assert(SMODS.load_file("turns.lua"))(), areas = card_areas, info = player_info,
    state = function()
      if B.state then return B.state, love.timer.getTime() - B.state_at end
    end,
    submit = function(cmd, cb)
      if B.pending then return false end
      http_n = http_n + 1
      cmd.seq = "http" .. os.time() .. "-" .. http_n
      B.pending = { cmd = cmd, waited = 0, cb = cb }
      return true
    end,
  })
  log("server token is in " .. source)

  -- The crash screen stops updates, so hang up instead of leaving clients waiting.
  local on_crash = love.errorhandler
  if on_crash then
    love.errorhandler = function(...)
      pcall(server.close)
      return on_crash(...)
    end
  end
end

log("main.lua loaded (bridge " .. BRIDGE_VERSION .. ", dir " .. DIR .. ")")

local started, start_err = pcall(start_server)
if not started then log("ERROR: server not started: " .. tostring(start_err)) end

local function guarded(fn, dt)
  local ok, err = pcall(fn, dt)
  if not ok then
    B.errors = B.errors + 1
    if B.errors <= 20 then log("tick error: " .. tostring(err)) end
  end
end

if love and love.update then
  local orig = love.update
  love.update = function(dt)
    guarded(tick, dt)
    if server then guarded(server.step) end
    return orig(dt)
  end
  log("love.update hooked")
else
  log("ERROR: love.update not found at load time")
end
