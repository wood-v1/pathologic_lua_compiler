maintask VectorOps do
  local const cOffset: Vector = [0, 10, 0]

  function init() -> void
    local v1: Vector = [1, 2, 3]
    local v2: Vector = [4, 5, 6]

    printV("V1", v1)
    printV("V2", v2)

    local dot: float = v1 | v2
    if dot == 32.0 then
      native.Trace("OK: vector dot product")
    end

    if v1.x == 1.0 && v1.y == 2.0 && v1.z == 3.0 then
      native.Trace("OK: vector components read")
    end

    local v3: Vector = v1 + cOffset
    printV("V3", v3)
    if v3.x == 1.0 && v3.y == 12.0 && v3.z == 3.0 then
      native.Trace("OK: vector literal arithmetic")
    end

    local v4: Vector = [0, 0, 0]
    v4.x = -2
    v4.z = 7
    printV("V4", v4)
    if v4.x == -2.0 && v4.y == 0.0 && v4.z == 7.0 then
      native.Trace("OK: vector component assignment")
    end

    local v5: Vector = [0, 0, 0]
    v5 = v3 + v4
    printV("V5", v5)
    native.Trace("OK: vector addition")

    local v6: Vector = [0, 0, 0]
    v6 = v3 - v4
    printV("V6", v6)
    native.Trace("OK: vector subtraction")
    
    local v7: Vector = [0, 0, 0]
    v7 = v3 * 2
    printV("V7", v7)
    if v7.x == 2.0 && v7.y == 24.0 && v7.z == 6.0 then
      native.Trace("OK: vector multiplication")
    end

    local v8: Vector = [0, 0, 0]
    v8 = v3 / 2
    printV("V8", v8)
    if v8.x == 0.5 && v8.y == 6.0 && v8.z == 1.5 then
      native.Trace("OK: vector division")
    end

    local cross: Vector = [1, 0, 0] ^ [0, 1, 0]
    printV("VCross", cross)
    if cross.x == 0.0 && cross.y == 0.0 && cross.z == 1.0 then
      native.Trace("OK: vector cross product")
    end

    return
  end

  function printV(name: string, v: Vector) -> void
    native.Trace(name + " = [" + v.x + "," + v.y + "," + v.z + "]")
  end

end
