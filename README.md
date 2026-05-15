# pathologic_lua_compiler

Experimental compiler for a typed Lua-like DSL that targets Pathologic script `.bin`. The project aims to provide simple and readable code for compiling scripts, making mod development easier.

Compiled scripts are compatible only with Pathologic Classic HD.

## Build

The compiler needs a local checkout of the original `pathologic_re` repository:
[https://github.com/gr0grig/pathologic_re](https://github.com/gr0grig/pathologic_re)

```powershell
python .\compiler.py .\examples\ppmm_stats_effect.lua `
  -o .\out `
  --pathologic-re <path-to-pathologic_re>
```

Instead of `--pathologic-re`, you can set `PATHOLOGIC_RE_ROOT`.

Output files:

- `*.compiled.asm`
- `*.bin`

## Lua DSL

One source file may contain imports plus one top-level definition:

- `module Name do ... end`
- `task Name do ... end`
- `maintask Name do ... end`
- `maintask Name extends BaseTask do .. end`

## DSL Units

`maintask` is the entry script. A compiled `.bin` starts here, and the entry file must define exactly one `maintask`.

`task` is a reusable runnable behavior. It can hold persistent task state, define events, and be started from another script with `run TaskName(...)`. `modules/timed_loop.lua` is an example of an imported file that exports a `task`, not a `module`.

`module` is shared library-style code. It can expose functions, `local const` values, and mutable module-scope `local` state. Module mutable locals are accessed as `module_name.value` outside the module and unqualified inside that module's own functions.

`import "name"` resolves from two places:

- `<current source dir>/name.lua`
- `modules/name.lua`


Minimal example:

```lua
import "std"
import "timed_loop"

maintask TEffect extends TimedLoop do
  local timer: float

  function init() -> void
    super.init(12)
  end

  function Tick(dt: float) -> bool
    timer = timer + dt
    return false
  end
end
```

Dynamic tiredness property change in timed loop at `examples/ppmm_stats_effect.lua` is taken from [https://github.com/wood-v1/PathologicPlayerMovementMod](https://github.com/wood-v1/PathologicPlayerMovementMod)

Supported pieces of the language:

- imports from `<source dir>/<name>.lua` and `modules/<name>.lua`
- mutable module locals: `local counter: int = 0`, accessed as `module_name.counter` outside the module and unqualified inside module functions
- task vars: `local flag: bool` or `local timer: float = 0.3`
- task/module constants: `local const EventId: int = 11`
- locals: `local dt: float = 0.3`
- functions with typed params and return type
- `if`, `while`, numeric `for`, `return`, `continue`, `break`
- `enable OnEventName` and `disable OnEventName`
- imported task methods may call `global.MethodName(...)` to forward into the `maintask`
- expressions: names, numbers, strings, booleans, `null`, vector literals like `[0, 10, 0]`, unary `not` / `!` / `-`, arithmetic, comparisons, `&&`, `||`, dot product `v1 | v2`, calls, qualified consts like `std.EventId`
- vector component reads and writes via `.x`, `.y`, `.z`
- `super.method(...)`
- `run TaskName(...)` to switch the active reusable task and call its `init(...)`
- intrinsic `index(vectorExpr, numericLiteral)`
- lexical local shadowing, including task-level const shadowing inside functions

`null` is intended for `object` values only. Uninitialized `object` locals behave like `null`, and `&&` / `||` use short-circuit evaluation, so guard patterns like `obj != null && obj->FuncExist("GetPosition", 1)` are supported.

Vector arithmetic follows the original engine semantics from game engine: supported forms are `Vector + Vector`, `Vector - Vector`, `Vector * scalar`, `Vector / scalar`, and dot product `Vector | Vector`. `Vector * Vector`, `Vector / Vector`, and `scalar * Vector` are intentionally rejected.

Types currently used by the compiler:

- `void`
- `bool`
- `int`
- `float`
- `string`
- `object`
- `Vector`

## Native Functions

Native calls are validated against the registry in
`asm_backend_core/native_api.py`.

Statement-form native calls are supported:

```lua
native.sync()
native.GetGameTime(timeValue)
native.Trace("hello")
```

Statement-form object calls are also supported:

```lua
data.add(amount)
```

Reusable task examples live in:

- `examples/task_echo_main.lua`
- `examples/task_echo_worker.lua`

Additional compatibility and expression examples:

- `examples/for_loops.lua`
- `examples/shadowing.lua`
- `examples/event_control.lua`
- `examples/break_loops.lua`
- `examples/func_exist_player.lua`
- `examples/global_event_bridge.lua`
- `examples/logical_ops.lua`
- `examples/module_mutable_globals.lua`
- `examples/null_checks.lua`
- `examples/arithmetic_ops.lua`
- `examples/vector_ops.lua`
