import "task_echo_worker"

maintask TaskEchoMain do
  function init() -> void
    native.Trace("Main task entering echo worker")
    run Worker()
    return
  end
end
