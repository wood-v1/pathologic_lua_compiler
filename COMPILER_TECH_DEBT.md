# Compiler Tech Debt

This file tracks known compiler/runtime compatibility debt that should be fixed in the compiler itself rather than left as source-level workarounds.

## 1. `FuncExist` / object introspection path is not reliable

- Symptom: runtime `Type mismatch in 'FuncExist'` on valid object checks.
- Impact: helper code that defensively checks for methods or capabilities is fragile.
- Likely area: object-call lowering and stack/reference calculation for `obj->FuncExist(...)`.
- Follow-up:
  - add focused regression tests for `FuncExist` on event arguments, locals, task fields, and module-returned objects
  - compare emitted ASM against reference disassemblies for identical call shapes

## 2. Object method call lowering still has stack/reference edge cases

- Symptom: some valid object calls work only after source-level simplification.
- Impact: method calls on locals, temporaries, and helper-returned objects are not equally trustworthy.
- Likely area: `@@` / `@@@` call emission and stack offset tracking after argument pushes.
- Follow-up:
  - add regression coverage for object calls on function args, locals, task fields, and nested helper results
  - audit `ref_for_location*` use in all object-call code paths

## 3. Helper return paths for `Vector` values are still fragile

- Symptom: source-level inline locator reads were more reliable than helper functions returning `Vector`.
- Impact: apparently valid code such as `local v = SomeVectorHelper(...)` can be less stable than direct inline code.
- Likely area: return-slot materialization and assignment of `Vector` results into locals/temporaries.
- Follow-up:
  - add regression tests for `Vector` return values assigned to locals, returned again, and passed through helper chains
  - verify emitted ASM against engine expectations for `Vector` return slots

## 4. Temporary value materialization is still under-tested

- Symptom: several bugs only appeared when values crossed through an extra local or helper boundary.
- Impact: code that is semantically equivalent can behave differently depending on whether a value is inlined or first stored.
- Likely area: generic assignment/move lowering and typed temporary initialization.
- Follow-up:
  - add matrix tests for `int`, `float`, `bool`, `object`, and `Vector` materialization into locals
  - include both direct expressions and helper-returned expressions

## 5. Internal `void` call stack discipline needs permanent coverage

- Symptom: earlier builds emitted extra cleanup after internal `void` calls and corrupted stack state.
- Impact: subtle runtime corruption in hot paths.
- Likely area: internal `Call2` emission for no-return helper functions.
- Follow-up:
  - add regression tests for internal `void` calls with `0`, `1`, and multiple args
  - assert emitted ASM matches the expected no-extra-pop shape

## 6. Context-specific event aliasing is still a soft spot

- Symptom: some event ids are intentionally reused across different script contexts.
- Impact: a single global event map can become ambiguous if mixed contexts are compiled through the same assumptions.
- Likely area: event registration / event-id mapping.
- Follow-up:
  - either split event maps by script context or add compile-time conflict guards
  - add tests for actor-style and UI-style event sets

## 7. More runtime-focused regression tests are needed

- Symptom: many issues only surfaced in-game, not during parse or compile smoke tests.
- Impact: compile success currently overstates compatibility.
- Follow-up:
  - create minimal source fixtures for the compiler issues above
  - keep a small suite of "reference-sensitive" tests for object introspection, vectors, and task/runtime stack behavior
