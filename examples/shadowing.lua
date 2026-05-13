maintask HelloWorld do

  local const someconst: int = 11

  function init() -> void
    native.Trace(someconst)

    local someconst: int = 3
    native.Trace(someconst)
    
    return
  end

end
