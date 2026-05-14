maintask EventControl do
  local triggerEnabled: bool

  function init() -> void
    triggerEnabled = true
    enable OnTrigger
    native.Trace("EventControl started")
    native.Trace("Console test: `trigger player hello` should print `hello`")
    native.Trace("Console test: `trigger player mute` disables OnTrigger")
    native.Trace("After that, `trigger player anything` should do nothing")
    native.Trace("This effect stays alive until `mute` is received")

    while triggerEnabled do
      native.sync()
    end
    return
  end

  function OnTrigger(name: string) -> void
    native.Trace("OnTrigger: " + name)

    if name == "mute" then
      disable OnTrigger
      native.Trace("OnTrigger muted")
      return
    end

    native.Trace(name)
    return
  end

end
