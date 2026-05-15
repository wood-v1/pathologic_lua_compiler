# Project Modules And Classes

This document describes the current module layout of `pathologic_lua_compiler`, the role of each module, and every class defined in the repository.

## Dependency Overview

The project is split into three layers:

1. Frontend parsing:
   `dsl_ast.py`, `dsl_parser.py`, `dsl_imports.py`
2. Backend code generation:
   `asm_backend.py`, `asm_backend_core/*`
3. Build and external assembler integration:
   `compiler.py`, `assembler_api.py`, `__main__.py`

Within `asm_backend_core`, imports are intentionally centralized through `asm_backend_core/dsl_runtime.py` so backend modules do not each carry their own fallback import logic.

`modules/` is a DSL library search path used by `import "name"`. Files there can export a `module`, a reusable `task`, or other importable DSL units; the folder name is a convention, not a type guarantee.

## Python Modules

### `__init__.py`

Purpose:
Exports the package-level entry points.

Classes:
None.

### `__main__.py`

Purpose:
Runs the CLI entry point when the package is executed with `python -m`.

Classes:
None.

### `assembler_api.py`

Purpose:
Finds a local `pathologic_re` checkout and loads its assembler functions dynamically.

Classes:
- `AssemblerApi`: immutable container for `parse_asm` and `assemble` callables loaded from the external assembler module.

### `compiler.py`

Purpose:
Connects the parser, ASM backend, and external assembler into one compilation flow for CLI and scripting use.

Classes:
None.

### `dsl_ast.py`

Purpose:
Defines the abstract syntax tree used by the DSL parser and ASM backend.

Classes:
- `Token`: lexical token with source position.
- `Program`: top-level parsed file, including imports and one of maintask, reusable task, or module.
- `ModuleDef`: DSL module with mutable module vars, constants, and functions.
- `TaskVar`: task-level or module-level variable declaration.
- `ConstDef`: typed constant declaration.
- `Param`: function parameter declaration.
- `TaskDef`: task or maintask definition, including inherited base name, vars, consts, and functions.
- `FunctionDef`: function signature and body.
- `Stmt`: base class for all statement nodes.
- `LocalDecl`: local variable declaration statement.
- `Assign`: assignment statement.
- `ForStmt`: Lua-style numeric `for` loop statement.
- `IfStmt`: conditional statement.
- `WhileStmt`: loop statement.
- `ReturnStmt`: return statement.
- `ContinueStmt`: loop continue statement.
- `BreakStmt`: loop break statement.
- `EventToggleStmt`: `enable` / `disable` event statement.
- `ExprStmt`: standalone expression statement, currently used mainly for call statements.
- `Expr`: base class for all expression nodes.
- `Name`: identifier reference.
- `Number`: numeric literal.
- `StringLit`: string literal.
- `BoolLit`: boolean literal.
- `NullLit`: null object literal.
- `VectorLit`: vector literal such as `[0, 10, 0]`.
- `UnaryOp`: unary operator expression.
- `BinaryOp`: binary operator expression.
- `Attribute`: attribute access such as `native.Trace` or `super.init`.
- `Call`: function or method call expression.
- `RunCall`: task-state transition call used by `run TaskName(...)`.

### `dsl_imports.py`

Purpose:
Resolves imported `.lua` files and recursively gathers reusable tasks and DSL modules from them.

Classes:
None.

### `dsl_parser.py`

Purpose:
Tokenizes the DSL source text and builds `dsl_ast` nodes.

Classes:
- `Tokenizer`: converts source text into a linear token stream.
- `Parser`: recursive-descent parser that converts tokens into a `Program`.

### `asm_backend.py`

Purpose:
Compatibility facade that re-exports the public ASM backend API from `asm_backend_core`.

Classes:
None directly. This module re-exports backend classes defined in `asm_backend_core`.

## `asm_backend_core` Package

### `asm_backend_core/__init__.py`

Purpose:
Single import surface for backend internals that are considered public within this repository.

Classes:
None.

### `asm_backend_core/constants.py`

Purpose:
Stores backend-wide constant maps such as event ids and type aliases.

Classes:
None.

### `asm_backend_core/native_api.py`

Purpose:
Defines the native API registry used to validate `native.*` calls and old-style `@Func(...)` call arities against the assembler/runtime surface.

Classes:
None.

### `asm_backend_core/dsl_runtime.py`

Purpose:
Centralizes imports from `dsl_ast.py` and `dsl_imports.py`, including script-mode fallback imports. This keeps backend modules from duplicating compatibility logic.

Classes:
None.

### `asm_backend_core/models.py`

Purpose:
Defines lightweight backend data structures shared across the compiler and function compilation context.

Classes:
- `TaskEvent`: compiled event hook metadata for a task.
- `TaskInfo`: compiled task metadata, including task vars and exposed events.
- `AsmScript`: high-level compiled script header data.
- `VarLocation`: resolved storage location for a variable or parameter.
- `FunctionSymbol`: normalized function metadata used during code generation.
- `CallTarget`: resolved call destination, including native, object, task, and module calls.
- `TempValue`: mutable temporary stack value descriptor.
- `ConstValue`: typed compile-time constant value.

### `asm_backend_core/builder.py`

Purpose:
Collects emitted assembly instructions, tracks labels, and renders finalized instruction addresses.

Classes:
- `AsmBuilder`: append-only instruction builder with label resolution support.

### `asm_backend_core/compiler.py`

Purpose:
Owns whole-program compilation, import resolution, constant evaluation, task/function symbol preparation, and final ASM rendering helpers.

Classes:
- `TaskRuntimeInfo`: compiled runtime description for a maintask or reusable task, including vars, methods, and inheritance-resolved metadata.
- `ScriptCompiler`: top-level compiler that turns a parsed `Program` into `AsmScript` metadata plus a rendered instruction stream.

### `asm_backend_core/context.py`

Purpose:
Compiles a single function body into low-level stack-based ASM instructions, including locals, loops, null checks, vector operations, event toggles, module vars, `run`, and `global.*` forwarding.

Classes:
- `FunctionCompileContext`: function-scoped code generator that resolves locals, task vars, constants, control flow, expressions, and calls.

## DSL Modules

### `modules/std.lua`

Purpose:
Shared standard helper module with math helpers, property mutation, and tiredness event reporting.

Classes:
None. This is a DSL module, not a Python module.

### `modules/timed_loop.lua`

Purpose:
Reusable task that provides a game-time-driven ticking loop with stop support.

Classes:
None. This is a DSL task definition, not a Python class.

## Example Scripts

### `examples/hello_world.lua`

Purpose:
Minimal effect example that traces a string through a native call.

Classes:
None.

### `examples/minimal_maintask.lua`

Purpose:
Smallest valid maintask example.

Classes:
None.

### `examples/ppmm_stats_effect.lua`

Purpose:
More complete gameplay effect example that combines imported DSL modules, timed execution, event handling, and native property updates.

Classes:
None.
