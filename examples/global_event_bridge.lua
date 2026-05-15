import "global_event_worker"

maintask GlobalEventBridge do
  function init() -> void
    native.Trace("GlobalEventBridge started")
    native.Trace("Console test: trigger player hello should print worker/global/hello")
    run GlobalEventWorker()
    while true do
      native.sync()
    end
  end

  function OnTrigger(name: string) -> void
    native.Trace("global")
    native.Trace(name)
    return
  end
end
