task Worker do
  local m_bStop: bool

  function init() -> void
    m_bStop = false
    native.Trace("Echo task started. Enter `trigger player Shabnak` to print `Shabnak`")
    native.Trace("Enter `trigger player loop_stop` to stop the task.")

    while not m_bStop do
      native.sync()
    end

    native.Trace("Echo task stopped")
    return
  end

  function OnTrigger(name: string) -> void
    if name == "loop_stop" then
      m_bStop = true
      return
    end

    native.Trace(name)
    return
  end
end
