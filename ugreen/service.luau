local client = require("./client.luau")
local busy = false

-- Poll BlueZ only. The settings channel stays free for the phone while closed.
function update()
  if busy then return end
  busy = true
  client.call({ "host" }, function(data, err)
    busy = false
    noctalia.state.set("host", data or { error = err })
  end)
end

noctalia.setUpdateInterval(10000)
update()
