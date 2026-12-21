local M = {}

function M.call(args, callback)
  local cmd = { "python3", "-B", noctalia.pluginDir() .. "/bridge.py" }
  for _, arg in ipairs(args) do table.insert(cmd, arg) end
  local started = noctalia.runAsync(cmd, function(result)
    if result.timedOut then
      callback(nil, args[1] == "set" and "uncertain" or "connection")
      return
    end
    local data = result.exitCode == 0 and not result.stdoutTruncated and noctalia.json.decode(result.stdout)
    if type(data) ~= "table" then
      callback(nil, "helper")
    elseif data.error then
      callback(nil, data.error)
    else
      callback(data)
    end
  end, args[1] == "host" and 5000 or 18000)
  if not started then callback(nil, "helper") end
end

return M
