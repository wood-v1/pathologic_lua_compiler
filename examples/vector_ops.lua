maintask VectorOps do
  local const cOffset: Vector = [0, 10, 0]

  function init() -> void
    local v1: Vector = [1, 2, 3]
    local v2: Vector = [4, 5, 6]

    local dot: float = v1 | v2
    if dot == 32.0 then
      native.Trace("OK: vector dot product")
    end

    if v1.x == 1.0 && v1.y == 2.0 && v1.z == 3.0 then
      native.Trace("OK: vector components read")
    end

    local v3: Vector = v1 + cOffset
    if v3.x == 1.0 && v3.y == 12.0 && v3.z == 3.0 then
      native.Trace("OK: vector literal arithmetic")
    end

    local v4: Vector = [0, 0, 0]
    v4.x = -2
    v4.z = 7
    if v4.x == -2.0 && v4.y == 0.0 && v4.z == 7.0 then
      native.Trace("OK: vector component assignment")
    end

    return
  end
end
