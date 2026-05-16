maintask ArithmeticOps do
  local const base: int = 10
  local const scale: float = 2.0

  function init() -> void
    local sum: int = base + 5
    local diff: int = sum - 3
    local product: int = diff * 2
    local ratio: float = product / scale

    if sum == 15 && diff == 12 && product == 24 then
      native.Trace("OK: integer arithmetic")
    end

    if ratio == 12.0 && ratio >= 10.0 && ratio < 20.0 then
      native.Trace("OK: float arithmetic and comparisons")
    end

    local root: float = sqrt(9.0)
    if root == 3.0 then
      native.Trace("OK: sqrt")
    end

    return
  end
end
