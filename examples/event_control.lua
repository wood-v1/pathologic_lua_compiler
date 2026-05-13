maintask EventControl do
  local triggerEnabled: bool

  function init() -> void
    triggerEnabled = true
    enable OnTrigger
    native.Trace("EventControl started")
    native.Trace("Console test: `trigger player hello` should print `hello`")
    native.Trace("Console test: `trigger player mute` disables OnTrigger")
    native.Trace("After that, `trigger player anything` should do nothing")
    return
  end

  function OnTrigger(name: string) -> void
    native.Trace("OnTrigger: " + name)

    if name == "mute" then
      triggerEnabled = false
      disable OnTrigger
      native.Trace("OnTrigger disabled")
      return
    end

    native.Trace(name)
    return
  end

end
