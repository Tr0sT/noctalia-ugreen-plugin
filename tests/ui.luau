-- Exercise the plugin scripts with a fake Noctalia host and no Bluetooth access.
local tree, pending, visible, watcher
local host = { address = "test", battery = 100 }
local status = { address = "test", battery = 100, firmware = "0.1.8", mode = 0, level = 4,
  eq = 0, hd = 1, wind = 0, game = 0, multipoint = 0, spatial = 0, single = 9, double = 11,
  codec = "LDAC", bands = { 62, 250, 500, 1000, 2000, 4000, 8000, 16000 } }
local ui = setmetatable({}, { __index = function(_, kind)
  return function(props, children) return { kind = kind, props = props, children = children or {} } end
end })
local function ignore() end
local function call(args, cb)
  assert(not pending, "overlapping commands")
  pending = { args = args, reply = cb }
end
local function respond(data, err)
  local req = assert(pending, "no pending request")
  pending = nil
  req.reply(data, err)
end
local function render(value) tree = value end
local env = setmetatable({
  require = function() return { call = call } end, ui = ui,
  noctalia = {
    tr = function(k) return "tr." .. k end,
    state = { get = function() return host end, watch = function(_, cb) watcher = cb end },
    json = { encode = tostring },
  },
  panel = { render = render, close = ignore },
  barWidget = { setVisible = function(v) visible = v end, render = render,
    isVertical = function() return true end, setTooltip = ignore },
}, { __index = getfenv() })
local function find(id, node)
  node = node or tree
  if node.props.key == id or node.props.text == id or node.kind == id then return node.props end
  for _, child in ipairs(node.children) do
    local found = find(id, child)
    if found then return found end
  end
end
setfenv(assert(loadstring(widgetSource)), env)()
assert(visible and find("100%"))
host = {}
watcher(host)
assert(not visible)
host = {address = "test"}
setfenv(assert(loadstring(panelSource)), env)()
env.onOpen()
assert(pending.args[1] == "read")
respond(status)
assert(not find("game").enabled and not find("multipoint").enabled)
find("hd").onChange("false")
assert(not pending)
find("tr.cancel").onClick()
find("mode").onChange("1")
assert(table.concat(pending.args, ":") == "set:test:mode:0:1")
assert(not find("mode").enabled)
status.mode = 1
respond(status)
assert(find("level") and not find("depth"))
find("tabs").onChange("1")
find("slider").onChange("-5")
assert(not pending)
find("tr.apply").onClick()
assert(pending.args[3] == "curve" and pending.args[5] == "[-5,0,0,0,0,0,0,0]")
respond(nil, "uncertain")
assert(not pending and find("tr.error.uncertain") and not find("tr.apply"))
find("tr.refresh").onClick()
respond(status)
find("tabs").onChange("2")
assert(find("tr.assistant") and not find("double"))
find("single").onChange("2")
assert(pending.args[3] == "single" and pending.args[5] == "8")
env.onClose()
respond(nil, "connection")
assert(not find("tr.error.connection"))
env.onOpen("device")
respond(status)
assert(find("tr.assistant"))
watcher({})
assert(find("tr.error.offline"))
print("Luau widget and panel checks passed")
