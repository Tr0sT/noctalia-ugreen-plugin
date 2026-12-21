function update()
  local device = noctalia.state.get("host") or {}
  barWidget.setVisible(device.address ~= nil or device.error ~= nil)
  if device.address or device.error then
    local vertical = barWidget.isVertical()
    local layout = vertical and ui.column or ui.row
    local warning = device.error or (device.battery and device.battery <= 15)
    local parts = { ui.glyph({ name = "headphones", size = 15, color = warning and "error" or "primary" }) }
    if device.battery or device.error then
      table.insert(parts, ui.label({ text = device.error and "!" or tostring(device.battery) .. "%",
        fontSize = vertical and 10 or 13, fontWeight = "medium" }))
    end
    barWidget.render(layout({ gap = vertical and 2 or 5, align = "center" }, parts))
    barWidget.setTooltip(device.error and noctalia.tr("error." .. device.error) or "UGREEN Studio Max5s")
  end
end

function onClick() noctalia.togglePanel("tr0st/ugreen:panel") end
noctalia.state.watch("host", function() update() end)
update()
