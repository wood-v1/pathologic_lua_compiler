from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from .builder import AsmBuilder
from .constants import EVENT_METHODS, TYPE_ALIASES
from .dsl_runtime import (
    Assign,
    Attribute,
    BinaryOp,
    BoolLit,
    Call,
    ContinueStmt,
    Expr,
    ExprStmt,
    ForStmt,
    FunctionDef,
    IfStmt,
    LocalDecl,
    Name,
    NullLit,
    Number,
    Program,
    ReturnStmt,
    RunCall,
    StringLit,
    Stmt,
    TaskDef,
    UnaryOp,
    VectorLit,
    WhileStmt,
    gather_imported_modules,
    gather_imported_tasks,
)
from .models import AsmScript, CallTarget, ConstValue, FunctionSymbol, TaskEvent, TaskInfo, VarLocation
from .context import FunctionCompileContext


@dataclass
class TaskRuntimeInfo:
    name: str
    task_id: int
    effective_task: TaskDef
    base_effective_task: TaskDef
    var_slots: dict[str, VarLocation]
    const_values: dict[str, ConstValue]
    method_symbols: dict[str, FunctionSymbol]
    super_symbols: dict[str, FunctionSymbol]


class ScriptCompiler:
    ACTIVE_TASK_SLOT_NAME = "__active_task_id"
    GLOBAL_PREV_TASK_SLOT_NAME = "__global_prev_task_id"
    MODULE_INIT_LABEL = "__module_init"
    TASK_RUNTIME_MODES = {"simple", "multi"}

    def __init__(self, program: Program, source_path: Path, task_runtime_mode: str = "simple"):
        if program.task is None:
            raise ValueError("Entry file must define a maintask")
        if task_runtime_mode not in self.TASK_RUNTIME_MODES:
            supported = ", ".join(sorted(self.TASK_RUNTIME_MODES))
            raise ValueError(f"Unknown task runtime mode '{task_runtime_mode}'; supported modes: {supported}")

        self.program = program
        self.source_path = source_path
        self.task_runtime_mode = task_runtime_mode
        self.asm = AsmBuilder()
        self.imported_modules = gather_imported_modules(program.imports, source_path)
        self.imported_tasks = gather_imported_tasks(program.imports, source_path)
        self.main_task = program.task
        if self.main_task.name in self.imported_tasks:
            raise ValueError(f"Imported task '{self.main_task.name}' conflicts with the maintask name")

        self.named_tasks = dict(self.imported_tasks)
        self.named_tasks[self.main_task.name] = self.main_task
        self.task_order = self._discover_runnable_task_names()
        self.has_dynamic_tasks = len(self.task_order) > 1
        self.empty_task = TaskDef(name="", base_name=None, vars=[], consts=[], functions=[])
        # The multi-runtime flag is threaded through the compiler now so we can
        # introduce faithful multi-GTASK lowering incrementally without
        # destabilizing the current single-task backend. Until that work lands,
        # both modes share the existing lowering path.

        self._validate_reserved_task_names()

        self.string_pool: list[tuple[str, str]] = []
        self.seen_strings: set[tuple[str, str]] = set()
        self.import_table: list[tuple[str, int]] = []
        self.seen_imports: set[tuple[str, int]] = set()
        self.label_counter = 0

        self.module_functions = self._build_module_function_map()
        self.module_const_values = self._build_module_const_values()
        self.imported_const_values = self._build_imported_const_value_map()
        self.named_task_const_values = self._build_named_task_const_values()
        self.task_vars, self.task_runtimes, self.module_var_slots, self.global_vars = self._build_runtime_state()
        self.task_runtime_by_name = {runtime.name: runtime for runtime in self.task_runtimes}
        self.main_task_runtime = self.task_runtime_by_name[self.main_task.name]
        if not self.has_dynamic_tasks:
            self.active_task_location = None
            self.global_prev_task_location = None
        elif self.task_runtime_mode == "multi":
            self.active_task_location = VarLocation("global", 0, "int")
            self.global_prev_task_location = VarLocation("global", 1, "int")
        else:
            self.active_task_location = VarLocation("task", 0, "int")
            self.global_prev_task_location = VarLocation("task", 1, "int")
        self.event_signatures, self.event_wrapper_labels = self._build_event_wrappers()

    def compile(self) -> tuple[AsmScript, list[tuple[int, str]]]:
        self._compile_main()
        self._compile_task_functions()
        self._compile_event_wrappers()
        self._compile_module_init()
        self._compile_module_functions()
        return self.build_script_header(), self.asm.render()

    def build_script_header(self) -> AsmScript:
        if self.task_runtime_mode == "multi":
            return self._build_multi_task_script_header()
        return self._build_simple_script_header()

    def _build_simple_script_header(self) -> AsmScript:
        run_op_label = "main"
        init_symbol = self.main_task_runtime.method_symbols.get("init")
        if init_symbol is not None and not self.has_dynamic_tasks and not self._build_module_init_body():
            run_op_label = init_symbol.label

        events = []
        for name, event_id in EVENT_METHODS.items():
            if self.has_dynamic_tasks:
                wrapper_label = self.event_wrapper_labels.get(name)
                if wrapper_label is None:
                    continue
                event_types = self.event_signatures[name]
                events.append(TaskEvent(event_id, wrapper_label, event_types))
                continue
            symbol = self.main_task_runtime.method_symbols.get(name)
            if symbol is None:
                continue
            event_types = tuple(param_type for _, param_type in symbol.params)
            events.append(TaskEvent(event_id, symbol.label, event_types))

        return AsmScript(
            strings=tuple(self.string_pool),
            imports=tuple(self.import_table),
            run_op_label=run_op_label,
            run_task=0,
            tasks=(
                TaskInfo(
                    vars=tuple(type_name for _, type_name in self.task_vars),
                    params=0,
                    events=tuple(events),
                ),
            ),
            global_vars=tuple(),
        )

    def _build_multi_task_script_header(self) -> AsmScript:
        run_op_label = "main"
        tasks: list[TaskInfo] = []
        # Multi-GTASK scripts already expose event handlers on the concrete
        # GTASK entries. Adding script-level root event wrappers on top of that
        # makes blocking native calls (for example FollowPath) re-enter through
        # a second, manually-dispatched event surface with a different stack
        # contract. Keep root events out of the multi header and let the engine
        # dispatch to the active GTASK directly.
        root_events: list[TaskEvent] = []

        for runtime in self.task_runtimes:
            init_symbol = runtime.method_symbols.get("init")
            params = 0
            if init_symbol is not None:
                params = len(init_symbol.params)
                if init_symbol.return_type != "void":
                    params += 1
            events: list[TaskEvent] = []
            for name, event_id in EVENT_METHODS.items():
                symbol = runtime.method_symbols.get(name)
                if symbol is None:
                    continue
                event_types = tuple(param_type for _, param_type in symbol.params)
                events.append(TaskEvent(event_id, symbol.label, event_types))

            task_vars = self._build_multi_task_header_vars(runtime.name)
            tasks.append(
                TaskInfo(
                    vars=task_vars,
                    params=params,
                    events=tuple(events),
                )
            )

        return AsmScript(
            strings=tuple(self.string_pool),
            imports=tuple(self.import_table),
            run_op_label=run_op_label,
            run_task=self.main_task_runtime.task_id,
            tasks=tuple(tasks),
            global_vars=tuple(type_name for _, type_name in self.global_vars),
            root_events=tuple(root_events),
        )

    def _build_multi_task_header_vars(self, task_name: str) -> tuple[str, ...]:
        return tuple(self._canonical_type_name(type_name) for _, type_name in self._build_effective_task_vars(task_name))

    def get_task_runtime(self, task_name: str) -> TaskRuntimeInfo:
        runtime = self.task_runtime_by_name.get(task_name)
        if runtime is None:
            raise ValueError(f"Unknown task '{task_name}'")
        return runtime

    def build_run_call_target(self, task_name: str) -> tuple[TaskRuntimeInfo, CallTarget]:
        runtime = self.get_task_runtime(task_name)
        init_symbol = runtime.method_symbols.get("init")
        if init_symbol is None:
            raise ValueError(f"Task '{task_name}' must define init() before it can be used with run")
        return runtime, CallTarget("internal", task_name, init_symbol.label, init_symbol.params, init_symbol.return_type)

    def _validate_reserved_task_names(self) -> None:
        for task in self.named_tasks.values():
            for var in task.vars:
                if var.name == self.ACTIVE_TASK_SLOT_NAME:
                    raise ValueError(
                        f"Task var name '{self.ACTIVE_TASK_SLOT_NAME}' is reserved for the task runtime state"
                    )
                if var.name == self.GLOBAL_PREV_TASK_SLOT_NAME:
                    raise ValueError(
                        f"Task var name '{self.GLOBAL_PREV_TASK_SLOT_NAME}' is reserved for global task forwarding"
                    )

    def _build_module_function_map(self) -> dict[str, FunctionDef]:
        out: dict[str, FunctionDef] = {}
        for module in self.imported_modules.values():
            for fn in module.functions:
                out[fn.name] = fn
        return out

    def _discover_runnable_task_names(self) -> list[str]:
        discovered = [self.main_task.name]
        seen = {self.main_task.name}

        for task_name in self._collect_referenced_run_targets():
            if task_name in seen:
                continue
            if task_name not in self.named_tasks:
                raise ValueError(f"Unknown task '{task_name}' used in run")
            seen.add(task_name)
            discovered.append(task_name)

        if self.task_runtime_mode == "multi":
            return self._reorder_multi_task_names(discovered)
        return discovered

    def _reorder_multi_task_names(self, discovered: list[str]) -> list[str]:
        discovery_index = {name: index for index, name in enumerate(discovered)}

        def sort_key(task_name: str) -> tuple[int, int, int]:
            effective_task = self._build_effective_task_def(task_name)
            fn_map = {fn.name: fn for fn in effective_task.functions}
            init_fn = fn_map.get("init")
            init_params = len(init_fn.params) if init_fn is not None else 0
            init_returns_value = init_fn is not None and self._canonical_type_name(init_fn.return_type) != "void"
            has_events = any(name in fn_map for name in EVENT_METHODS)
            has_dialog_reply = "OnDialogReply" in fn_map
            is_main = task_name == self.main_task.name
            is_death_like = "OnUnload" in fn_map or task_name.lower().endswith("death")

            if has_dialog_reply:
                category = 0
            elif not is_main and init_returns_value and has_events:
                category = 1
            elif is_main:
                category = 2
            elif not is_main and not init_returns_value and init_params == 0 and has_events:
                category = 3
            elif not is_main and not init_returns_value and has_events and not is_death_like:
                category = 4
            elif not is_main and init_returns_value and not has_events:
                category = 5
            elif is_death_like:
                category = 6
            else:
                category = 7

            secondary = init_params if category == 1 else discovery_index[task_name]
            return category, secondary, discovery_index[task_name]

        return sorted(discovered, key=sort_key)

    def _collect_referenced_run_targets(self) -> list[str]:
        out: list[str] = []

        for task in self.named_tasks.values():
            for fn in task.functions:
                self._collect_run_targets_from_stmts(fn.body, out)

        for module in self.imported_modules.values():
            for fn in module.functions:
                self._collect_run_targets_from_stmts(fn.body, out)

        return out

    def _collect_run_targets_from_stmts(self, body: list[Stmt], out: list[str]) -> None:
        for stmt in body:
            if isinstance(stmt, LocalDecl):
                if stmt.init is not None:
                    self._collect_run_targets_from_expr(stmt.init, out)
                continue
            if isinstance(stmt, Assign):
                self._collect_run_targets_from_expr(stmt.target, out)
                self._collect_run_targets_from_expr(stmt.value, out)
                continue
            if isinstance(stmt, ExprStmt):
                self._collect_run_targets_from_expr(stmt.expr, out)
                continue
            if isinstance(stmt, ForStmt):
                self._collect_run_targets_from_expr(stmt.start, out)
                self._collect_run_targets_from_expr(stmt.stop, out)
                if stmt.step is not None:
                    self._collect_run_targets_from_expr(stmt.step, out)
                self._collect_run_targets_from_stmts(stmt.body, out)
                continue
            if isinstance(stmt, IfStmt):
                self._collect_run_targets_from_expr(stmt.cond, out)
                self._collect_run_targets_from_stmts(stmt.then_body, out)
                self._collect_run_targets_from_stmts(stmt.else_body, out)
                continue
            if isinstance(stmt, WhileStmt):
                self._collect_run_targets_from_expr(stmt.cond, out)
                self._collect_run_targets_from_stmts(stmt.body, out)
                continue
            if isinstance(stmt, ReturnStmt):
                if stmt.value is not None:
                    self._collect_run_targets_from_expr(stmt.value, out)
                continue
            if isinstance(stmt, ContinueStmt):
                continue

    def _collect_run_targets_from_expr(self, expr: Expr, out: list[str]) -> None:
        if isinstance(expr, RunCall):
            out.append(expr.task_name)
            for arg in expr.args:
                self._collect_run_targets_from_expr(arg, out)
            return
        if isinstance(expr, Call):
            self._collect_run_targets_from_expr(expr.callee, out)
            for arg in expr.args:
                self._collect_run_targets_from_expr(arg, out)
            return
        if isinstance(expr, Attribute):
            self._collect_run_targets_from_expr(expr.base, out)
            return
        if isinstance(expr, BinaryOp):
            self._collect_run_targets_from_expr(expr.left, out)
            self._collect_run_targets_from_expr(expr.right, out)
            return
        if isinstance(expr, UnaryOp):
            self._collect_run_targets_from_expr(expr.operand, out)

    def _build_module_const_values(self) -> dict[str, dict[str, ConstValue]]:
        cache: dict[str, dict[str, ConstValue]] = {}
        for module_name in self.imported_modules:
            self._resolve_module_consts(module_name, cache, set())
        return cache

    def _build_named_task_const_values(self) -> dict[str, dict[str, ConstValue]]:
        cache: dict[str, dict[str, ConstValue]] = {}
        for task_name in self.named_tasks:
            self._resolve_task_consts(task_name, cache, set())
        return cache

    def _build_imported_const_value_map(self) -> dict[str, ConstValue]:
        flat: dict[str, ConstValue] = {}
        owners: dict[str, str] = {}
        for module_name, consts in self.module_const_values.items():
            for const_name, const_value in consts.items():
                existing = flat.get(const_name)
                if existing is not None and existing != const_value:
                    raise ValueError(
                        f"Imported const '{const_name}' is ambiguous between modules "
                        f"'{owners[const_name]}' and '{module_name}'"
                    )
                flat[const_name] = const_value
                owners[const_name] = module_name
        return flat

    def _resolve_module_consts(
        self,
        module_name: str,
        cache: dict[str, dict[str, ConstValue]],
        resolving: set[str],
    ) -> dict[str, ConstValue]:
        existing = cache.get(module_name)
        if existing is not None:
            return existing
        if module_name in resolving:
            raise ValueError(f"Cyclic const dependency detected for module '{module_name}'")
        module = self.imported_modules.get(module_name)
        if module is None:
            raise ValueError(f"Unknown module '{module_name}'")

        resolving.add(module_name)
        consts: dict[str, ConstValue] = {}
        for const in module.consts:
            value = self._eval_const_expr(const.value, consts, resolving)
            consts[const.name] = self._coerce_declared_const_value(const.name, const.type_name, value)
        resolving.remove(module_name)
        cache[module_name] = consts
        return consts

    def _resolve_task_consts(
        self,
        task_name: str,
        cache: dict[str, dict[str, ConstValue]],
        resolving: set[str],
    ) -> dict[str, ConstValue]:
        existing = cache.get(task_name)
        if existing is not None:
            return existing
        if task_name in resolving:
            raise ValueError(f"Cyclic const dependency detected for task '{task_name}'")
        task = self.named_tasks.get(task_name)
        if task is None:
            raise ValueError(f"Unknown task '{task_name}'")

        resolving.add(task_name)
        consts: dict[str, ConstValue] = {}
        if task.base_name is not None:
            consts.update(self._resolve_task_consts(task.base_name, cache, resolving))
        for const in task.consts:
            value = self._eval_const_expr(const.value, consts, resolving)
            consts[const.name] = self._coerce_declared_const_value(const.name, const.type_name, value)
        resolving.remove(task_name)
        cache[task_name] = consts
        return consts

    def _coerce_declared_const_value(self, const_name: str, declared_type: str, value: ConstValue) -> ConstValue:
        canonical_type = self._canonical_type_name(declared_type)
        if value.type_name == canonical_type:
            return value
        if canonical_type == "float" and value.type_name == "int":
            return ConstValue("float", float(value.value))
        raise ValueError(
            f"Const '{const_name}' is declared as {canonical_type}, but its value has type {value.type_name}"
        )

    def _eval_const_expr(self, expr: Expr, local_scope: dict[str, ConstValue], resolving: set[str]) -> ConstValue:
        if isinstance(expr, Name):
            value = local_scope.get(expr.value)
            if value is not None:
                return value
            raise ValueError(f"Unknown const '{expr.value}'")

        if isinstance(expr, Attribute):
            local_value = self._try_eval_local_const_expr(expr, local_scope)
            if local_value is not None:
                return local_value
            if not isinstance(expr.base, Name):
                raise ValueError("Const access expects a named module or task owner")
            if expr.base.value in self.imported_modules:
                module_consts = self._resolve_module_consts(
                    expr.base.value,
                    self.module_const_values if hasattr(self, "module_const_values") else {},
                    resolving,
                )
                value = module_consts.get(expr.name)
                if value is None:
                    raise ValueError(f"Unknown const '{expr.base.value}.{expr.name}'")
                return value
            if expr.base.value in self.named_tasks:
                task_consts = self._resolve_task_consts(
                    expr.base.value,
                    self.named_task_const_values if hasattr(self, "named_task_const_values") else {},
                    resolving,
                )
                value = task_consts.get(expr.name)
                if value is None:
                    raise ValueError(f"Unknown const '{expr.base.value}.{expr.name}'")
                return value
            raise ValueError(f"Unknown const owner '{expr.base.value}'")

        if isinstance(expr, Number):
            if "." in expr.text:
                return ConstValue("float", float(expr.text))
            return ConstValue("int", int(expr.text))

        if isinstance(expr, StringLit):
            return ConstValue("string", expr.value)

        if isinstance(expr, BoolLit):
            return ConstValue("bool", expr.value)

        if isinstance(expr, NullLit):
            return ConstValue("object", None)

        if isinstance(expr, VectorLit):
            return ConstValue("cvector", (expr.x, expr.y, expr.z))

        if isinstance(expr, UnaryOp):
            operand = self._eval_const_expr(expr.operand, local_scope, resolving)
            if expr.op == "-":
                if operand.type_name not in {"int", "float", "cvector"}:
                    raise ValueError("Unary '-' is supported only for numeric or vector const values")
                if operand.type_name == "cvector":
                    x, y, z = operand.value
                    return ConstValue("cvector", (-x, -y, -z))
                return ConstValue(operand.type_name, -operand.value)
            if expr.op in {"not", "!"}:
                return ConstValue("bool", not bool(operand.value))
            raise ValueError(f"Unsupported unary const operator: {expr.op}")

        if isinstance(expr, BinaryOp):
            left = self._eval_const_expr(expr.left, local_scope, resolving)
            right = self._eval_const_expr(expr.right, local_scope, resolving)
            if expr.op == "|":
                if left.type_name != "cvector" or right.type_name != "cvector":
                    raise ValueError("Const operator '|' expects vector operands")
                lx, ly, lz = left.value
                rx, ry, rz = right.value
                return ConstValue("float", lx * rx + ly * ry + lz * rz)
            if expr.op == "^":
                if left.type_name != "cvector" or right.type_name != "cvector":
                    raise ValueError("Const operator '^' expects vector operands")
                lx, ly, lz = left.value
                rx, ry, rz = right.value
                return ConstValue(
                    "cvector",
                    (
                        ly * rz - lz * ry,
                        lz * rx - lx * rz,
                        lx * ry - ly * rx,
                    ),
                )
            if expr.op in {"+", "-", "*", "/"}:
                if left.type_name == "cvector" or right.type_name == "cvector":
                    return self._eval_vector_const_binary(expr.op, left, right)
                if left.type_name not in {"int", "float"} or right.type_name not in {"int", "float"}:
                    raise ValueError(f"Const operator '{expr.op}' expects numeric operands")
                if expr.op == "+":
                    value = left.value + right.value
                elif expr.op == "-":
                    value = left.value - right.value
                elif expr.op == "*":
                    value = left.value * right.value
                else:
                    value = left.value / right.value
                type_name = "float" if "float" in {left.type_name, right.type_name} or expr.op == "/" else "int"
                if type_name == "int":
                    value = int(value)
                return ConstValue(type_name, value)
            if expr.op in {"==", "!=", ">", "<", ">=", "<="}:
                if expr.op == "==":
                    value = left.value == right.value
                elif expr.op == "!=":
                    value = left.value != right.value
                elif expr.op == ">":
                    value = left.value > right.value
                elif expr.op == "<":
                    value = left.value < right.value
                elif expr.op == ">=":
                    value = left.value >= right.value
                else:
                    value = left.value <= right.value
                return ConstValue("bool", value)
            raise ValueError(f"Unsupported const operator: {expr.op}")

        raise ValueError(f"Unsupported const expression: {expr!r}")

    def _try_eval_local_const_expr(self, expr: Expr, local_scope: dict[str, ConstValue]) -> Optional[ConstValue]:
        if isinstance(expr, Name):
            return local_scope.get(expr.value)
        if isinstance(expr, Attribute):
            base_value = self._try_eval_local_const_expr(expr.base, local_scope)
            if base_value is None:
                return None
            component_index = self._vector_component_index(expr.name)
            if base_value.type_name == "cvector" and component_index is not None:
                return ConstValue("float", base_value.value[component_index])
        return None

    def _eval_vector_const_binary(self, op: str, left: ConstValue, right: ConstValue) -> ConstValue:
        if op in {"+", "-"}:
            if left.type_name != "cvector" or right.type_name != "cvector":
                raise ValueError(f"Const operator '{op}' expects vector operands on both sides")
            lx, ly, lz = left.value
            rx, ry, rz = right.value
            if op == "+":
                return ConstValue("cvector", (lx + rx, ly + ry, lz + rz))
            return ConstValue("cvector", (lx - rx, ly - ry, lz - rz))

        if op in {"*", "/"}:
            if left.type_name == "cvector" and right.type_name in {"int", "float"}:
                lx, ly, lz = left.value
                factor = right.value
                if op == "*":
                    return ConstValue("cvector", (lx * factor, ly * factor, lz * factor))
                return ConstValue("cvector", (lx / factor, ly / factor, lz / factor))
            if left.type_name in {"int", "float"} and right.type_name == "cvector":
                if op != "*":
                    raise ValueError("Const operator '/' does not support scalar / vector")
                rx, ry, rz = right.value
                factor = left.value
                return ConstValue("cvector", (factor * rx, factor * ry, factor * rz))

        raise ValueError(f"Const operator '{op}' does not support vector operands")

    def _vector_component_index(self, name: str) -> Optional[int]:
        if name == "x":
            return 0
        if name == "y":
            return 1
        if name == "z":
            return 2
        return None

    def _build_runtime_state(
        self,
    ) -> tuple[list[tuple[str, str]], list[TaskRuntimeInfo], dict[str, dict[str, VarLocation]], list[tuple[str, str]]]:
        if self.task_runtime_mode == "multi":
            return self._build_multi_runtime_state()
        return self._build_simple_runtime_state()

    def _build_simple_runtime_state(
        self,
    ) -> tuple[list[tuple[str, str]], list[TaskRuntimeInfo], dict[str, dict[str, VarLocation]], list[tuple[str, str]]]:
        task_vars: list[tuple[str, str]] = []
        runtimes: list[TaskRuntimeInfo] = []
        module_var_slots: dict[str, dict[str, VarLocation]] = {}
        next_slot = 0

        if self.has_dynamic_tasks:
            task_vars.append((self.ACTIVE_TASK_SLOT_NAME, "int"))
            task_vars.append((self.GLOBAL_PREV_TASK_SLOT_NAME, "int"))
            next_slot = 2

        for module in self.imported_modules.values():
            slots: dict[str, VarLocation] = {}
            for var in module.vars:
                canonical_type = self._canonical_type_name(var.type_name)
                slots[var.name] = VarLocation("module", next_slot, canonical_type)
                task_vars.append((f"{module.name}.{var.name}", canonical_type))
                next_slot += 1
            module_var_slots[module.name] = slots

        for task_id, task_name in enumerate(self.task_order):
            effective_var_names = self._build_effective_task_vars(task_name)
            var_slots: dict[str, VarLocation] = {}
            for name, type_name in effective_var_names:
                canonical_type = self._canonical_type_name(type_name)
                var_slots[name] = VarLocation("task", next_slot, canonical_type)
                task_vars.append((f"{task_name}.{name}", canonical_type))
                next_slot += 1

            effective_task = self._build_effective_task_def(task_name)
            base_effective_task = self._build_base_effective_task_def(task_name)
            effective_prefix = f"task_{task_id}" if self.has_dynamic_tasks else "task"
            super_prefix = f"task_{task_id}_super" if self.has_dynamic_tasks else "base"
            runtimes.append(
                TaskRuntimeInfo(
                    name=task_name,
                    task_id=task_id,
                    effective_task=effective_task,
                    base_effective_task=base_effective_task,
                    var_slots=var_slots,
                    const_values=self.named_task_const_values[task_name],
                    method_symbols=self._build_task_symbols(effective_task, effective_prefix),
                    super_symbols=self._build_task_symbols(base_effective_task, super_prefix),
                )
            )

        return task_vars, runtimes, module_var_slots, []

    def _build_multi_runtime_state(
        self,
    ) -> tuple[list[tuple[str, str]], list[TaskRuntimeInfo], dict[str, dict[str, VarLocation]], list[tuple[str, str]]]:
        task_vars: list[tuple[str, str]] = []
        global_vars: list[tuple[str, str]] = []
        runtimes: list[TaskRuntimeInfo] = []
        module_var_slots: dict[str, dict[str, VarLocation]] = {}
        next_shared_slot = 0

        if self.has_dynamic_tasks:
            global_vars.append((self.ACTIVE_TASK_SLOT_NAME, "int"))
            global_vars.append((self.GLOBAL_PREV_TASK_SLOT_NAME, "int"))
            next_shared_slot = 2

        for module in self.imported_modules.values():
            slots: dict[str, VarLocation] = {}
            for var in module.vars:
                canonical_type = self._canonical_type_name(var.type_name)
                slots[var.name] = VarLocation("global", next_shared_slot, canonical_type)
                global_vars.append((f"{module.name}.{var.name}", canonical_type))
                next_shared_slot += 1
            module_var_slots[module.name] = slots

        for task_id, task_name in enumerate(self.task_order):
            effective_var_names = self._build_effective_task_vars(task_name)
            var_slots: dict[str, VarLocation] = {}
            next_task_slot = 0
            for name, type_name in effective_var_names:
                canonical_type = self._canonical_type_name(type_name)
                var_slots[name] = VarLocation("task", next_task_slot, canonical_type)
                next_task_slot += 1

            effective_task = self._build_effective_task_def(task_name)
            base_effective_task = self._build_base_effective_task_def(task_name)
            effective_prefix = f"task_{task_id}" if self.has_dynamic_tasks else "task"
            super_prefix = f"task_{task_id}_super" if self.has_dynamic_tasks else "base"
            runtimes.append(
                TaskRuntimeInfo(
                    name=task_name,
                    task_id=task_id,
                    effective_task=effective_task,
                    base_effective_task=base_effective_task,
                    var_slots=var_slots,
                    const_values=self.named_task_const_values[task_name],
                    method_symbols=self._build_task_symbols(effective_task, effective_prefix),
                    super_symbols=self._build_task_symbols(base_effective_task, super_prefix),
                )
            )

        return task_vars, runtimes, module_var_slots, global_vars

    def _build_module_init_body(self) -> list[Stmt]:
        body: list[Stmt] = []
        for module in self.imported_modules.values():
            for var in module.vars:
                if var.init is None:
                    continue
                body.append(Assign(target=Attribute(Name(module.name), var.name), value=var.init))
        return body

    def _task_inheritance_chain(self, task_name: str) -> list[TaskDef]:
        chain: list[TaskDef] = []
        seen: set[str] = set()
        current_name: Optional[str] = task_name
        while current_name is not None:
            if current_name in seen:
                raise ValueError(f"Cyclic task inheritance detected at '{current_name}'")
            seen.add(current_name)
            task = self.named_tasks.get(current_name)
            if task is None:
                raise ValueError(f"Unknown task '{current_name}'")
            chain.append(task)
            current_name = task.base_name
        chain.reverse()
        return chain

    def _build_effective_task_vars(self, task_name: str) -> list[tuple[str, str]]:
        out: list[tuple[str, str]] = []
        seen_names: dict[str, str] = {}
        for task in self._task_inheritance_chain(task_name):
            for var in task.vars:
                existing_owner = seen_names.get(var.name)
                if existing_owner is not None:
                    raise ValueError(f"Duplicate task var '{var.name}' declared in {existing_owner} and {task.name}")
                seen_names[var.name] = task.name
                out.append((var.name, var.type_name))
        return out

    def _build_task_var_initializers(self, task_name: str) -> list[Assign]:
        initializers: list[Assign] = []
        for task in self._task_inheritance_chain(task_name):
            for var in task.vars:
                if var.init is None:
                    continue
                initializers.append(Assign(target=Name(var.name), value=var.init))
        return initializers

    def _build_effective_task_def(self, task_name: str) -> TaskDef:
        chain = self._task_inheritance_chain(task_name)
        fn_map: dict[str, FunctionDef] = {}
        for task in chain:
            for fn in task.functions:
                fn_map[fn.name] = fn

        task_var_initializers = self._build_task_var_initializers(task_name)
        if task_var_initializers:
            init_fn = fn_map.get("init")
            if init_fn is None:
                raise ValueError(f"Task '{task_name}' has initialized task vars but does not define init()")
            fn_map["init"] = FunctionDef(
                name=init_fn.name,
                params=init_fn.params,
                return_type=init_fn.return_type,
                body=[*task_var_initializers, *init_fn.body],
            )

        task = self.named_tasks[task_name]
        return TaskDef(name=task.name, base_name=task.base_name, vars=[], consts=[], functions=list(fn_map.values()))

    def _build_base_effective_task_def(self, task_name: str) -> TaskDef:
        task = self.named_tasks[task_name]
        if task.base_name is None:
            return self.empty_task
        base_effective = self._build_effective_task_def(task.base_name)
        return TaskDef(
            name=base_effective.name,
            base_name=base_effective.base_name,
            vars=[],
            consts=[],
            functions=list(base_effective.functions),
        )

    def _build_task_symbols(self, task: TaskDef, prefix: str) -> dict[str, FunctionSymbol]:
        out: dict[str, FunctionSymbol] = {}
        for fn in task.functions:
            out[fn.name] = FunctionSymbol(
                name=fn.name,
                params=tuple((param.name, self._canonical_type_name(param.type_name)) for param in fn.params),
                return_type=self._canonical_type_name(fn.return_type),
                body=fn.body,
                label=f"{prefix}_{fn.name}",
                kind="task_method",
            )
        return out

    def _build_event_wrappers(self) -> tuple[dict[str, tuple[str, ...]], dict[str, str]]:
        if not self.has_dynamic_tasks:
            return {}, {}

        event_signatures: dict[str, tuple[str, ...]] = {}
        wrapper_labels: dict[str, str] = {}

        for event_name in EVENT_METHODS:
            found_signature: Optional[tuple[str, ...]] = None
            for runtime in self.task_runtimes:
                symbol = runtime.method_symbols.get(event_name)
                if symbol is None:
                    continue
                signature = tuple(param_type for _, param_type in symbol.params)
                if found_signature is None:
                    found_signature = signature
                    continue
                if signature != found_signature:
                    raise ValueError(
                        f"Event method '{event_name}' has incompatible signatures across tasks: "
                        f"{found_signature} vs {signature}"
                    )
            if found_signature is None:
                continue
            event_signatures[event_name] = found_signature
            wrapper_labels[event_name] = f"event_{event_name}"

        return event_signatures, wrapper_labels

    def _compile_main(self) -> None:
        init_symbol = self.main_task_runtime.method_symbols.get("init")
        if init_symbol is None:
            raise ValueError("Maintask must define init()")
        if init_symbol.params:
            raise ValueError("Entry init() must not require parameters")

        self.asm.mark("main")
        if self._build_module_init_body():
            self.asm.emit(f"Call2 {{{self.MODULE_INIT_LABEL}}}")
        if self.active_task_location is not None:
            self._emit_store_inline(self.active_task_location, f"(int) {self.main_task_runtime.task_id}")
        self.asm.emit(f"Call2 {{{init_symbol.label}}}")
        self.asm.emit("Return(); Pop(0)")

    def _compile_task_functions(self) -> None:
        for runtime in self.task_runtimes:
            super_prefix = f"task_{runtime.task_id}_super" if self.has_dynamic_tasks else "base"
            self._compile_task_symbol_group(
                task_name=runtime.base_effective_task.name,
                symbol_group=runtime.super_symbols,
                prefix=super_prefix,
                task_var_map=runtime.var_slots,
                scope_const_map=runtime.const_values,
                dynamic_method_symbols=runtime.method_symbols,
            )
            for symbol in runtime.method_symbols.values():
                call_mode = "event" if symbol.name in EVENT_METHODS else "internal"
                self._compile_function(
                    symbol,
                    call_mode=call_mode,
                    task_var_map=runtime.var_slots,
                    scope_const_map=runtime.const_values,
                    module_var_map={},
                    module_qualified_var_maps=self.module_var_slots,
                    method_symbols=runtime.method_symbols,
                    super_symbols=runtime.super_symbols,
                )

    def _compile_task_symbol_group(
        self,
        task_name: str,
        symbol_group: dict[str, FunctionSymbol],
        prefix: str,
        task_var_map: dict[str, VarLocation],
        scope_const_map: dict[str, ConstValue],
        dynamic_method_symbols: dict[str, FunctionSymbol],
    ) -> None:
        if not symbol_group:
            return

        base_task = self.named_tasks.get(task_name)
        ancestor_symbols: dict[str, FunctionSymbol] = {}
        if base_task is not None and base_task.base_name is not None:
            ancestor_effective = self._build_base_effective_task_def(task_name)
            ancestor_prefix = f"{prefix}_super"
            ancestor_symbols = self._build_task_symbols(ancestor_effective, ancestor_prefix)
            self._compile_task_symbol_group(
                task_name=ancestor_effective.name,
                symbol_group=ancestor_symbols,
                prefix=ancestor_prefix,
                task_var_map=task_var_map,
                scope_const_map=scope_const_map,
                dynamic_method_symbols=dynamic_method_symbols,
            )

        for symbol in symbol_group.values():
            call_mode = "event" if symbol.name in EVENT_METHODS else "internal"
            self._compile_function(
                symbol,
                call_mode=call_mode,
                task_var_map=task_var_map,
                scope_const_map=scope_const_map,
                module_var_map={},
                module_qualified_var_maps=self.module_var_slots,
                # Base task methods still need virtual self-dispatch to the
                # effective runtime overrides for the concrete task. For
                # example, TWanderBase.init() must resolve GetCircleRadius() to
                # TMob.GetCircleRadius() when compiling the TMob runtime.
                method_symbols=dynamic_method_symbols,
                super_symbols=ancestor_symbols,
            )

    def _compile_module_functions(self) -> None:
        for module in self.imported_modules.values():
            for fn in module.functions:
                symbol = FunctionSymbol(
                    name=fn.name,
                    params=tuple((param.name, self._canonical_type_name(param.type_name)) for param in fn.params),
                    return_type=self._canonical_type_name(fn.return_type),
                    body=fn.body,
                    label=f"module_{fn.name}",
                    kind=f"module_function:{module.name}",
                )
                self._compile_function(
                    symbol,
                    call_mode="internal",
                    task_var_map={},
                    scope_const_map=self.module_const_values.get(module.name, {}),
                    module_var_map=self.module_var_slots.get(module.name, {}),
                    module_qualified_var_maps=self.module_var_slots,
                    method_symbols={},
                    super_symbols={},
                )

    def _compile_module_init(self) -> None:
        body = self._build_module_init_body()
        if not body:
            return
        symbol = FunctionSymbol(
            name="__module_init",
            params=(),
            return_type="void",
            body=body,
            label=self.MODULE_INIT_LABEL,
            kind="module_init",
        )
        self._compile_function(
            symbol,
            call_mode="internal",
            task_var_map={},
            scope_const_map={},
            module_var_map={},
            module_qualified_var_maps=self.module_var_slots,
            method_symbols={},
            super_symbols={},
        )

    def _compile_function(
        self,
        symbol: FunctionSymbol,
        call_mode: str,
        task_var_map: dict[str, VarLocation],
        scope_const_map: dict[str, ConstValue],
        module_var_map: Optional[dict[str, VarLocation]],
        module_qualified_var_maps: dict[str, dict[str, VarLocation]],
        method_symbols: dict[str, FunctionSymbol],
        super_symbols: dict[str, FunctionSymbol],
    ) -> None:
        ctx = FunctionCompileContext(
            self,
            symbol,
            call_mode,
            task_var_map=task_var_map,
            scope_const_map=scope_const_map,
            module_var_map=module_var_map,
            module_qualified_var_maps=module_qualified_var_maps,
            method_symbols=method_symbols,
            super_symbols=super_symbols,
            global_symbols=self.main_task_runtime.method_symbols,
        )
        ctx.compile()

    def _compile_event_wrappers(self) -> None:
        if not self.has_dynamic_tasks:
            return
        for event_name, wrapper_label in self.event_wrapper_labels.items():
            param_types = self.event_signatures[event_name]
            self.asm.mark(wrapper_label)
            for runtime in self.task_runtimes:
                symbol = runtime.method_symbols.get(event_name)
                if symbol is None:
                    continue
                match_label = self._new_label(f"{event_name}_match")
                next_label = self._new_label(f"{event_name}_next")
                self._emit_push_location(self.active_task_location)
                self.asm.emit(
                    f"IF (Stack[-1] == {runtime.task_id}) "
                    f"GOTO {{{match_label}}}; Pop(1)"
                )
                self.asm.emit(f"GOTO {{{next_label}}}")
                self.asm.mark(match_label)
                param_refs = tuple(self._event_wrapper_param_ref(index, len(param_types)) for index in range(len(param_types)))
                self._emit_internal_call_by_refs(symbol.label, symbol.params, param_refs)
                self.asm.emit("Return(); Pop(0)")
                self.asm.mark(next_label)
            self.asm.emit("Return(); Pop(0)")

    def _event_wrapper_param_ref(self, index: int, param_count: int) -> str:
        return f"Stack[-{param_count - index}]"

    def _emit_internal_call_by_refs(
        self,
        label: str,
        params: tuple[tuple[str, str], ...],
        arg_refs: tuple[str, ...],
    ) -> None:
        if len(arg_refs) != len(params):
            raise ValueError(f"Internal call for {label} expected {len(params)} refs, got {len(arg_refs)}")

        if params:
            slot_types = ", ".join(param_type for _, param_type in params)
            self.asm.emit(f"PushEmpty({slot_types})")
            for index, arg_ref in enumerate(arg_refs):
                target_offset = len(params) - index
                target_ref = f"Stack[-{target_offset}]"
                source_ref = self._shift_stack_ref(arg_ref, len(params))
                self._emit_stack_move(target_ref, source_ref)
            self.asm.emit(f"Call2 {{{label}}}")
            self.asm.emit(f"Pop({len(params)})")
            return

        self.asm.emit("PushEmpty()")
        self.asm.emit(f"Call2 {{{label}}}")
        self.asm.emit("Pop(1)")

    def _shift_stack_ref(self, ref_text: str, delta: int) -> str:
        match = re.fullmatch(r"Stack\[-(\d+)\]", ref_text)
        if match is None:
            return ref_text
        offset = int(match.group(1))
        return f"Stack[-{offset + delta}]"

    def _emit_stack_move(self, dest_ref: str, src_ref: str) -> None:
        if self._is_regular_stack_ref(dest_ref) and self._is_regular_stack_ref(src_ref):
            self.asm.emit(f"{src_ref} = {dest_ref}")
            return
        self.asm.emit(f"{dest_ref} = {src_ref}")

    def _is_regular_stack_ref(self, ref_text: str) -> bool:
        return re.fullmatch(r"Stack\[-\d+\]", ref_text) is not None

    def ref_for_location(self, location: VarLocation) -> str:
        if location.kind == "task":
            return f"Stack[{location.index} + Tasks[-1].StackPointer]"
        if location.kind == "global":
            return f"GlobalVars[{location.index}]"
        raise ValueError(f"Unsupported top-level location kind: {location.kind}")

    def _emit_push_location(self, location: VarLocation) -> None:
        if location.kind == "task":
            self.asm.emit(f"Push( Stack[{location.index} + Tasks[-1].StackPointer] )")
            return
        if location.kind == "global":
            self.asm.emit(f"Push(GlobalVars[{location.index}])")
            return
        raise ValueError(f"Unsupported top-level push location kind: {location.kind}")

    def _emit_store_inline(self, location: VarLocation, inline_value: str) -> None:
        if location.kind == "task":
            self.asm.emit(f"{self.ref_for_location(location)} = {inline_value}")
            return
        if location.kind == "global":
            self.asm.emit(f"Push({inline_value})")
            self.asm.emit(f"GlobalVars[{location.index}] = Stack[-1]; Pop(1)")
            return
        raise ValueError(f"Unsupported top-level store location kind: {location.kind}")

    def _new_label(self, prefix: str) -> str:
        self.label_counter += 1
        return f"{prefix}_{self.label_counter}"

    def _intern_string(self, encoding: str, value: str) -> None:
        key = (encoding, value)
        if key not in self.seen_strings:
            self.seen_strings.add(key)
            self.string_pool.append(key)

    def _intern_import(self, name: str, argc: int) -> None:
        key = (name, argc)
        if key not in self.seen_imports:
            self.seen_imports.add(key)
            self.import_table.append(key)

    def _canonical_type_name(self, type_name: str) -> str:
        return TYPE_ALIASES.get(type_name, type_name)


def compile_program(
    program: Program,
    source_path: Path,
    task_runtime_mode: str = "simple",
) -> tuple[AsmScript, list[tuple[int, str]], Callable[[str], int]]:
    compiler = ScriptCompiler(program, source_path, task_runtime_mode=task_runtime_mode)
    script, instructions = compiler.compile()
    return script, instructions, compiler.asm.addr


def render_asm(script: AsmScript, instructions: list[tuple[int, str]], label_addr: Callable[[str], int]) -> str:
    lines: list[str] = [f"GlobalVarCount = {len(script.global_vars)}"]
    for index, type_name in enumerate(script.global_vars):
        lines.append(f"\tG_VAR_{index} {type_name} ")
    lines.extend(["", "Strings:"])
    for enc, value in script.strings:
        lines.append(f"\t{enc}:{value}")

    lines.extend(["", "Import:"])
    for name, argc in script.imports:
        lines.append(f"\t{name} ({argc} args)")

    lines.extend(
        [
            "",
            f"RunOp = {hex(label_addr(script.run_op_label))}",
            f"RunTask = {script.run_task}",
            "",
            "GlobalTasks: ",
        ]
    )
    for index, task in enumerate(script.tasks):
        lines.append(f"\tGTASK_{index} Vars = ({', '.join(task.vars)}) Params = {task.params}")
        for event in task.events:
            lines.append(
                f"\t\tEVENT_{event.event_id} Op = {hex(label_addr(event.op_label))} Vars = ({', '.join(event.var_types)})"
            )

    if script.root_events:
        lines.extend(["", "Events:"])
        for event in script.root_events:
            lines.append(
                f"EVENT_{event.event_id} Op = {hex(label_addr(event.op_label))} Vars = ({', '.join(event.var_types)})"
            )

    lines.append("")
    lines.extend(f"{hex(addr)}: {text}" for addr, text in instructions)
    return "\n".join(lines).rstrip() + "\n"
