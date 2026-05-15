module module_state do
  local counter: int = 1
  local enabled: bool
  local const cStep: int = 4

  function bump() -> void
    counter = counter + cStep
  end

  function setEnabled(value: bool) -> void
    enabled = value
  end

  function isEnabled() -> bool
    return enabled
  end
end
