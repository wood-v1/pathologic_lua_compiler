maintask BreakLoops do
  function init() -> void
    local i: int = 0
    while true do
      i = i + 1
      native.Trace("while step")
      native.Trace(i)
      if i >= 3 then
        break
      end
    end

    for j = 1, 5 do
      native.Trace("for step")
      native.Trace(j)
      if j >= 2 then
        break
      end
    end

    native.Trace("OK: break")
    return
  end
end
