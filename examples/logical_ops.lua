maintask LogicalOps do
  function init() -> void
    local player: object
    local missing: object

    native.self(player)

    if player != null && !player->FuncExist("OnUse", 1) && player->FuncExist("GetPosition", 1) then
      native.Trace("OK: chained && with ! and null")
    end

    if missing == null || player->FuncExist("OnUse", 1) || player->FuncExist("GetPosition", 1) then
      native.Trace("OK: chained || with null")
    end

    return
  end
end
