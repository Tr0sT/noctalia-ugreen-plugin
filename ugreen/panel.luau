local client = require("./client.luau")
local tr = noctalia.tr
local render
local opened, busy = false, false
local page, generation = 0, 0
local data, problem, confirm, draft

local function label(text, color, size, grow)
  return ui.label({ text = text, color = color or "on_surface", fontSize = size or 13, flexGrow = grow or 0 })
end

local function row(children)
  return ui.row({ align = "center", gap = 9 }, children)
end

local function card(children)
  return ui.column({ fill = "surface_container", radius = 14, padding = 13, gap = 10 }, children)
end

local function heading(glyph, text)
  return row({ ui.glyph({ name = glyph, size = 17, color = "primary" }),
    ui.label({ text = text, fontSize = 14, fontWeight = "bold" }) })
end

local function button(text, glyph, click, enabled, variant)
  return ui.button({ text = text, glyph = glyph, variant = variant or "ghost", controlSize = "sm",
    enabled = enabled and not busy, onClick = click })
end

local function send(args)
  if busy then return end
  busy, confirm, problem = true, nil, nil
  local ticket = generation
  render()
  client.call(args, function(result, err)
    if ticket ~= generation or not opened then return end
    busy = false
    if result and result.disconnected then
      noctalia.state.set("host", { disconnected = true })
      panel.close()
      return
    end
    data, problem = result, err
    if result then
      if args[1] == "read" or args[3] == "curve" or not result.bands or
          (draft and #draft ~= #result.bands) then draft = nil end
      if not draft and result.bands then
        draft = result.curve and table.clone(result.curve) or table.create(#result.bands, 0)
      end
    end
    render()
  end)
end

local function refresh()
  local host = noctalia.state.get("host") or {}
  if not host.address then
    data, problem = nil, host.error or "offline"
    render()
    return
  end
  send({ "read", host.address })
end

local function change(name, value)
  if not data or busy then return end
  local expected = data[name]
  if name == "curve" then expected = { data.bands, data.curve or "empty", data.eq or -1 } end
  if expected == nil or expected == value then return end
  local encoded = name == "curve" and ("[" .. table.concat(value, ",") .. "]") or tostring(value)
  send({ "set", data.address, name, noctalia.json.encode(expected), encoded })
end

local function choose(name, options, codes)
  local selected = codes and table.find(codes, data[name]) or nil
  if codes and not selected then return row({ label(tr(name), nil, 13, 1), label(tr("assistant"), "primary") }) end
  return row({
    label(tr(name), nil, 13, 1),
    ui.select({ key = name, options = options, width = 196, controlSize = "sm", enabled = not busy,
      selectedIndex = selected and selected - 1 or data[name],
      onChange = function(index)
        local n = tonumber(index)
        change(name, codes and codes[n + 1] or n)
      end }),
  })
end

local function toggle(name, glyph, blocked)
  return row({
    ui.glyph({ name = glyph, size = 18, color = blocked and "outline_variant" or "on_surface_variant" }),
    label(tr(name), blocked and "on_surface_variant" or "on_surface", 13, 1),
    ui.toggle({ key = name, checked = data[name] == 1, enabled = not busy and not blocked,
      onChange = function(raw)
        local value = tostring(raw) == "true" and 1 or 0
        if name == "hd" or name == "multipoint" then
          confirm = { name, value }
          render()
        else
          change(name, value)
        end
      end }),
  })
end

local function sound()
  local noise = {
    heading("wave-sine", tr("noise")),
    ui.segmented({ key = "mode", selectedIndex = data.mode, enabled = not busy,
      options = { tr("normal"), "ANC", tr("ambient") }, onChange = function(i) change("mode", tonumber(i)) end }),
  }
  if data.mode == 1 then
    if data.depth then table.insert(noise, choose("depth", { tr("adaptive"), tr("light"), tr("medium"), tr("deep") })) end
    if data.level then
      table.insert(noise, row({
        label(tr("level")),
        ui.segmented({ key = "level", options = { "1", "2", "3", "4", "5" }, selectedIndex = data.level,
          flexGrow = 1, enabled = not busy, onChange = function(i) change("level", tonumber(i)) end }),
      }))
    end
  end
  if data.wind then table.insert(noise, toggle("wind", "wind")) end
  local effects = {}
  if data.spatial then table.insert(effects, toggle("spatial", "box-multiple")) end
  if data.hd then table.insert(effects, toggle("hd", "music", data.game == 1 or data.multipoint == 1)) end
  if data.game then table.insert(effects, toggle("game", "device-gamepad-2", data.hd == 1)) end
  if data.multipoint then table.insert(effects, toggle("multipoint", "devices", data.hd == 1)) end
  table.insert(effects, label(tr("exclusive"), "on_surface_variant", 12))
  return { card(noise), card(effects) }
end

local function equalizer()
  local body = {}
  if data.eq then
    local names = { tr("classic"), tr("jazz"), tr("electronic"), tr("pop"), tr("classical"), tr("rock"), tr("bass"), tr("treble") }
    if data.eq == 160 then table.insert(names, tr("custom")) end
    table.insert(body, row({ label(tr("preset"), nil, 13, 1),
      ui.select({ key = "eq", options = names, selectedIndex = data.eq == 160 and 8 or data.eq,
        width = 196, controlSize = "sm", enabled = not busy,
        onChange = function(i) if tonumber(i) < 8 then change("eq", tonumber(i)) end end }) }))
  end
  if draft and data.bands then
    table.insert(body, heading("adjustments-horizontal", data.curve and tr("custom") or tr("draft")))
    for i, hz in ipairs(data.bands) do
      table.insert(body, ui.row({ key = "band-" .. hz, gap = 10, align = "center" }, {
        ui.row({ minWidth = 65 }, { label(tostring(hz) .. " Hz", nil, 12) }),
        ui.slider({ min = -6, max = 6, step = 1, flexGrow = 1, value = draft[i], enabled = not busy, controlSize = "sm",
          onChange = function(v)
            draft[i] = math.round(tonumber(v))
            render()
          end }),
        ui.row({ minWidth = 45, justify = "end" }, { label(string.format("%+d dB", draft[i]), nil, 12) }),
      }))
    end
    table.insert(body, row({
      button(tr("flat"), "equal", function() draft = table.create(#data.bands, 0); render() end, true),
      ui.spacer({ flexGrow = 1 }),
      button(tr("apply"), "check", function() change("curve", draft) end, true, "primary"),
    }))
  end
  if #body == 0 then return { label(tr("unavailable")) } end
  return { ui.column({ fill = "surface_container", padding = 12, gap = 5, radius = 14 }, body) }
end

local function device()
  local body = { heading("hand-click", tr("buttons")) }
  for _, name in ipairs({ "single", "double", "long" }) do
    if data[name] then
      table.insert(body, choose(name, { tr("none"), tr("noise"), tr("game"), tr("music") }, { 0, 9, 8, 16 }))
    end
  end
  for _, name in ipairs({ "plus", "minus" }) do
    if data[name] then table.insert(body, choose(name, { tr("none"), tr("prev"), tr("next") }, { 0, 3, 4 })) end
  end
  local prompts = {}
  if data.language then table.insert(prompts, choose("language", { tr("beeps"), "English", "中文" })) end
  if data.limitPrompt then table.insert(prompts, toggle("limitPrompt", "volume")) end
  return { card(body), card(prompts) }
end

render = function()
  if not opened then return end
  local host = noctalia.state.get("host") or {}
  local battery = (data and data.battery) or host.battery
  local subtitle = {}
  if battery then table.insert(subtitle, tostring(battery) .. "%") end
  if data and data.codec ~= "" then table.insert(subtitle, data.codec) end
  if data then table.insert(subtitle, tr("firmware") .. " " .. data.firmware) end
  local content = {
    row({
      ui.glyph({ name = "headphones", size = 29, color = "primary" }),
      ui.column({ flexGrow = 1, gap = 3 }, {
        ui.label({ text = "UGREEN Studio Max5s", fontWeight = "bold", fontSize = 18 }),
        label(table.concat(subtitle, "   ·   "), "on_surface_variant", 12),
      }),
      ui.button({ glyph = "refresh", variant = "ghost", enabled = not busy, tooltip = tr("refresh"), onClick = refresh }),
      ui.button({ glyph = "x", variant = "ghost", tooltip = tr("close"), onClick = function() panel.close() end }),
    }),
  }
  if problem then
    table.insert(content, card({ label(tr("error." .. problem), "error"), button(tr("refresh"), "refresh", refresh, true) }))
  elseif data then
    table.insert(content, ui.segmented({ key = "tabs", selectedIndex = page, enabled = not busy,
      options = { tr("sound"), tr("equalizer"), tr("device") },
      onChange = function(i) page = tonumber(i); confirm = nil; render() end }))
    if confirm then
      local name, value = confirm[1], confirm[2]
      table.insert(content, card({
        label(name == "disconnect" and tr("disconnectAsk") or tr(name) .. " · " .. tr(value == 1 and "enable" or "disable")),
        label(tr("interrupt"), "on_surface_variant", 12),
        row({ button(tr("cancel"), "x", function() confirm = nil; render() end, true),
          ui.spacer({ flexGrow = 1 }), button(tr("confirm"), "check", function()
            if name == "disconnect" then send({ "disconnect", data.address }) else change(name, value) end
          end, true, "primary") }),
      }))
    else
      local body = page == 0 and sound() or (page == 1 and equalizer() or device())
      table.insert(content, ui.scroll({ key = "page-" .. page, flexGrow = 1, gap = 10 }, body))
      if page ~= 1 then
        table.insert(content, row({
          label(busy and tr("saving") or "Bluetooth", "on_surface_variant", 12, 1),
          button(tr("disconnect"), "bluetooth-off", function() confirm = { "disconnect" }; render() end, true),
        }))
      end
    end
  else
    table.insert(content, label(tr("loading"), "on_surface_variant"))
  end
  panel.render(ui.column({ flexGrow = 1, gap = 12, padding = 9 }, content))
end

function onOpen(context)
  opened = true
  page = context == "eq" and 1 or (context == "device" and 2 or 0)
  refresh()
end

function onClose()
  generation += 1
  opened, busy = false, false
  data, problem, draft, confirm = nil, nil, nil, nil
end

noctalia.state.watch("host", function(host)
  if opened and (not host.address or (data and host.address ~= data.address)) then
    generation += 1
    busy, data, draft = false, nil, nil
    problem = host.error or "offline"
    render()
  end
end)
