import "module_state"

maintask ModuleMutableGlobals do
  function init() -> void
    if module_state.counter == 1 then
      native.Trace("OK: module init")
    end

    module_state.bump()
    if module_state.counter == 5 then
      native.Trace("OK: module function write")
    end

    module_state.counter = module_state.counter + 2
    if module_state.counter == 7 then
      native.Trace("OK: qualified module read/write")
    end

    module_state.setEnabled(true)
    if module_state.enabled then
      native.Trace("OK: qualified module bool read")
    end

    local enabledSnapshot: bool = module_state.isEnabled()
    if enabledSnapshot then
      native.Trace("OK: module function bool return")
    end

    if enabledSnapshot then
      if module_state.enabled then
        native.Trace("OK: shared module state")
      end
    end

    return
  end
end
