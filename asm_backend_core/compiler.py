from __future__ import annotations

from pathlib import Path
from typing import Callable

from .builder import AsmBuilder
from .constants import EVENT_METHODS, TYPE_ALIASES
from .dsl_runtime import (
    Assign,
    Attribute,
    BinaryOp,
    BoolLit,
    Expr,
    FunctionDef,
    Name,
    Number,
    Program,
    StringLit,
    TaskDef,
    UnaryOp,
    gather_imported_modules,
    gather_imported_tasks,
)
from .models import AsmScript, ConstValue, FunctionSymbol, TaskEvent, TaskInfo
from .context import FunctionCompileContext


class ScriptCompiler:
    def __init__(self, program: Program, source_path: Path):
        if program.task is None:
            raise ValueError("Entry file must define a maintask")

        self.program = program
        self.source_path = source_path
        self.asm = AsmBuilder()
        self.imported_modules = gather_imported_modules(program.imports, source_path)
        self.imported_tasks = gather_imported_tasks(program.imports, source_path)
        self.main_task = program.task
        self.named_tasks = dict(self.imported_tasks)
        self.named_tasks[self.main_task.name] = self.main_task
        self.empty_base_task = TaskDef(name="", base_name=None, vars=[], consts=[], functions=[])
        self.base_task = self._resolve_base_task(self.main_task)
        self.task_vars = self._build_task_vars()

        self.string_pool: list[tuple[str, str]] = []
        self.seen_strings: set[tuple[str, str]] = set()
        self.import_table: list[tuple[str, int]] = []
        self.seen_imports: set[tuple[str, int]] = set()
        self.label_counter = 0

        self.module_functions = self._build_module_function_map()
        self.module_const_values = self._build_module_const_values()
        self.named_task_const_values = self._build_named_task_const_values()
        self.task_const_values = self.named_task_const_values[self.main_task.name]
        self.base_method_symbols = self._build_task_symbols(self.base_task, "base")
        self.task_method_symbols = self._build_task_symbols(self._effective_task_def(), "task")

    def compile(self) -> tuple[AsmScript, list[tuple[int, str]]]:
        self._compile_main()
        self._compile_task_functions(self.base_method_symbols)
        self._compile_task_functions(self.task_method_symbols)
        self._compile_module_functions()
        return self.build_script_header(), self.asm.render()

    def build_script_header(self) -> AsmScript:
        events = []
        for name, event_id in EVENT_METHODS.items():
            symbol = self.task_method_symbols.get(name)
            if symbol is None:
                continue
            event_types = tuple(param_type for _, param_type in symbol.params)
            events.append(TaskEvent(event_id, symbol.label, event_types))

        return AsmScript(
            strings=tuple(self.string_pool),
            imports=tuple(self.import_table),
            run_op_label="main",
            run_task=0,
            tasks=(
                TaskInfo(
                    vars=tuple(type_name for _, type_name in self.task_vars),
                    params=0,
                    events=tuple(events),
                ),
            ),
        )

    def _resolve_base_task(self, task: TaskDef) -> TaskDef:
        if task.base_name is None:
            return self.empty_base_task
        base_task = self.imported_tasks.get(task.base_name)
        if base_task is None:
            raise ValueError(f"Unable to resolve base task '{task.base_name}'")
        return base_task

    def _build_task_vars(self) -> list[tuple[str, str]]:
        vars_: list[tuple[str, str]] = []
        seen_names: dict[str, str] = {}
        for var in self.base_task.vars:
            existing_owner = seen_names.get(var.name)
            if existing_owner is not None:
                raise ValueError(f"Duplicate task var '{var.name}' declared in {existing_owner} and {self.base_task.name}")
            seen_names[var.name] = self.base_task.name
            vars_.append((var.name, self._canonical_type_name(var.type_name)))
        for var in self.main_task.vars:
            existing_owner = seen_names.get(var.name)
            if existing_owner is not None:
                raise ValueError(f"Duplicate task var '{var.name}' declared in {existing_owner} and {self.main_task.name}")
            seen_names[var.name] = self.main_task.name
            vars_.append((var.name, self._canonical_type_name(var.type_name)))
        return vars_

    def _build_task_var_initializers(self) -> list[Assign]:
        initializers: list[Assign] = []
        for var in [*self.base_task.vars, *self.main_task.vars]:
            if var.init is None:
                continue
            initializers.append(Assign(target=Name(var.name), value=var.init))
        return initializers

    def _build_module_function_map(self) -> dict[str, FunctionDef]:
        out: dict[str, FunctionDef] = {}
        for module in self.imported_modules.values():
            for fn in module.functions:
                out[fn.name] = fn
        return out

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

        if isinstance(expr, UnaryOp):
            operand = self._eval_const_expr(expr.operand, local_scope, resolving)
            if expr.op == "-":
                if operand.type_name not in {"int", "float"}:
                    raise ValueError("Unary '-' is supported only for numeric const values")
                return ConstValue(operand.type_name, -operand.value)
            if expr.op == "not":
                return ConstValue("bool", not bool(operand.value))
            raise ValueError(f"Unsupported unary const operator: {expr.op}")

        if isinstance(expr, BinaryOp):
            left = self._eval_const_expr(expr.left, local_scope, resolving)
            right = self._eval_const_expr(expr.right, local_scope, resolving)
            if expr.op in {"+", "-", "*", "/"}:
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
            if expr.op in {"==", ">", "<", ">=", "<="}:
                if expr.op == "==":
                    value = left.value == right.value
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

    def _effective_task_def(self) -> TaskDef:
        fn_map = {fn.name: fn for fn in self.base_task.functions}
        for fn in self.main_task.functions:
            fn_map[fn.name] = fn
        task_var_initializers = self._build_task_var_initializers()
        if task_var_initializers:
            init_fn = fn_map.get("init")
            if init_fn is None:
                raise ValueError("Maintask with initialized task vars must define init()")
            fn_map["init"] = FunctionDef(
                name=init_fn.name,
                params=init_fn.params,
                return_type=init_fn.return_type,
                body=[*task_var_initializers, *init_fn.body],
            )
        return TaskDef(
            name=self.main_task.name,
            base_name=self.base_task.name,
            vars=[],
            consts=[],
            functions=list(fn_map.values()),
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

    def _compile_main(self) -> None:
        init_symbol = self.task_method_symbols.get("init")
        if init_symbol is None:
            raise ValueError("Maintask must define init()")
        if init_symbol.params:
            raise ValueError("Entry init() must not require parameters")

        self.asm.mark("main")
        self.asm.emit(f"Call2 {{{init_symbol.label}}}")
        self.asm.emit("Return(); Pop(0)")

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
                self._compile_function(symbol, call_mode="internal")

    def _compile_task_functions(self, symbols: dict[str, FunctionSymbol]) -> None:
        for symbol in symbols.values():
            call_mode = "event" if symbol.name in EVENT_METHODS else "internal"
            self._compile_function(symbol, call_mode=call_mode)

    def _compile_function(self, symbol: FunctionSymbol, call_mode: str) -> None:
        ctx = FunctionCompileContext(self, symbol, call_mode)
        ctx.compile()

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


def compile_program(program: Program, source_path: Path) -> tuple[AsmScript, list[tuple[int, str]], Callable[[str], int]]:
    compiler = ScriptCompiler(program, source_path)
    script, instructions = compiler.compile()
    return script, instructions, compiler.asm.addr


def render_asm(script: AsmScript, instructions: list[tuple[int, str]], label_addr: Callable[[str], int]) -> str:
    lines: list[str] = ["GlobalVarCount = 0", "", "Strings:"]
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

    lines.append("")
    lines.extend(f"{hex(addr)}: {text}" for addr, text in instructions)
    return "\n".join(lines).rstrip() + "\n"
