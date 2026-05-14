maintask NullChecks do
  local const noActor: object = null

  function init() -> void
    local player: object
    local missing: object

    native.self(player)

    if missing == null then
      native.Trace("OK: uninitialized object local is null")
    end

    if player != null then
      native.Trace("OK: self() produced a non-null player")
    end

    if noActor == null then
      native.Trace("OK: const object can hold null")
    end

    if player != null && player->FuncExist("GetPosition", 1) then
      native.Trace("OK: guarded object call after null-check")
    end

    return
  end
end
