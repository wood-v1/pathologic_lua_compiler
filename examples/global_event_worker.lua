task GlobalEventWorker do
  function init() -> void
    return
  end

  function OnTrigger(name: string) -> void
    native.Trace("worker")
    global.OnTrigger(name)
    return
  end
end
