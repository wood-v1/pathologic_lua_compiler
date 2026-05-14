maintask FuncExistPlayer do
  function init() -> void
    local player: object

    native.self(player)

    if player->FuncExist("OnUse", 1) then
      native.Trace("FAIL: player unexpectedly has OnUse")
    else
      native.Trace("OK: player does not have OnUse")
    end

    if player->FuncExist("GetPosition", 1) then
      native.Trace("OK: player has GetPosition")
    else
      native.Trace("FAIL: player is missing GetPosition")
    end

    if player->FuncExist("IsDead", 1) then
      native.Trace("OK: player has IsDead")
    else
      native.Trace("FAIL: player is missing IsDead")
    end

    if player->FuncExist("GetAttackDistance", 1) then
      native.Trace("OK: player has GetAttackDistance")
    else
      native.Trace("FAIL: player is missing GetAttackDistance")
    end

    return
  end
end
