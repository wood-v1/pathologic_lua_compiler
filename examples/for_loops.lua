maintask ForLoops do
  function init() -> void
    local sumForward: int = 0
    local sumReverse: int = 0

    for i = 1, 3 do
      native.Trace("forward step")
      native.Trace(i)
      sumForward = sumForward + i
    end

    for j = 5, 1, -2 do
      native.Trace("reverse step")
      native.Trace(j)
      sumReverse = sumReverse + j
    end

    if sumForward == 6 && sumReverse == 9 then
      native.Trace("OK: numeric for")
    end

    return
  end
end
