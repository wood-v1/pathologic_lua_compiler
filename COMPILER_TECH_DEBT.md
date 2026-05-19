# Compiler Tech Debt

This file tracks known compiler/runtime compatibility debt that should be fixed in the compiler itself rather than left as source-level workarounds.

## 1. `FuncExist` / object introspection path is still under-proven

- Symptom: runtime `Type mismatch in 'FuncExist'` on valid object checks.
- Impact: helper code that defensively checks for methods or capabilities is fragile.
- Likely area: object-call lowering and stack/reference calculation for `obj->FuncExist(...)`.
- Follow-up:
  - add focused regression tests for `FuncExist` on event arguments, locals, task fields, and module-returned objects
  - compare emitted ASM against reference disassemblies for identical call shapes

## 2. Object method call lowering needs broader reference coverage

- Symptom: some valid object calls work only after source-level simplification.
- Impact: method calls on locals, temporaries, and helper-returned objects are not equally trustworthy.
- Likely area: `@@` / `@@@` call emission and stack offset tracking after argument pushes.
- Follow-up:
  - add regression coverage for object calls on function args, locals, task fields, and nested helper results
  - audit `ref_for_location*` use in all object-call code paths

## 3. Helper return paths need a permanent regression suite

- Symptom: return-slot bugs can make semantically equivalent helper-based code behave differently from inline code.
- Impact: valid code such as `local value = SomeHelper(...)` can regress when values cross helper/local boundaries.
- Likely area: return-slot materialization and assignment of `float`, `bool`, `object`, and `Vector` values into locals/temporaries.
- Follow-up:
  - keep fixtures for helper-returned `Vector` and `object` values assigned to locals and passed to native calls
  - add equivalent coverage for `float` and `bool` helper returns
  - verify emitted ASM against engine expectations for return slots and cleanup

## 4. `Vector` type aliases must stay canonical in generated ASM

- Symptom: DSL type names can accidentally leak into ASM type slots if new code paths skip canonicalization.
- Impact: `Vector` in `PushEmpty(...)` / task `Vars = (...)` is invalid where the engine expects `cvector`.
- Likely area: every code path that emits type lists for locals, params, task vars, helper call slots, and root/task events.
- Follow-up:
  - keep grep-style regression checks for generated ASM
  - centralize type-list rendering so all emitted slot types pass through one canonicalization helper

## 5. Internal call stack discipline needs permanent coverage

- Symptom: earlier builds emitted extra cleanup after internal `void` calls and corrupted stack state.
- Impact: subtle runtime corruption in hot paths.
- Likely area: internal `Call2` emission for no-return helper functions, returned helper values, and no-arg `PushEmpty()` scope markers.
- Follow-up:
  - add regression tests for internal `void` calls with `0`, `1`, and multiple args
  - add regression tests for non-void helper calls followed by immediate local store
  - assert emitted ASM matches expected return-slot and no-extra-pop shapes

## 6. Event registration semantics need stricter tests

- Symptom: root events and active task events have different runtime contracts.
- Impact: registering a handler on the wrong surface can compile successfully but fail at runtime.
- Likely area: root event selection, task event selection, and common actor damage/property handlers.
- Follow-up:
  - add fixtures that assert root `Events:` vs `GlobalTasks:` event placement
  - add tests for actor-style damage/property events, task-local cancellation events, and UI-style events
  - document which event handlers are intentionally root-level

## 7. Multi-task runtime is now the only backend, but still needs cleanup

- Symptom: the old runtime switch was removed after promoting the multi-task lowering model.
- Impact: docs, test names, helper names, and CLI compatibility text can still imply multiple backends.
- Follow-up:
  - remove or rename remaining "multi" wording where it no longer describes an alternative backend
  - decide whether to remove the deprecated `--task-runtime multi` CLI option after downstream scripts are updated
  - add a short architecture note for root events, task events, globals, and task-local stacks

## 8. More runtime-focused regression tests are needed

- Symptom: many issues only surface in-game, not during parse or compile smoke tests.
- Impact: compile success currently overstates runtime compatibility.
- Follow-up:
  - keep a small suite of reference-sensitive compile fixtures
  - add lightweight static checks for generated ASM hazards
  - maintain a manual in-game smoke checklist for events, object calls, vectors, task switching, and module globals
