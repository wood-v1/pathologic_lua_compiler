from __future__ import annotations

from dataclasses import dataclass
import re
from pathlib import Path
from typing import Callable, Optional

try:
    from .dsl_ast import (
        Assign,
        Attribute,
        BinaryOp,
        BoolLit,
        Call,
        ContinueStmt,
        Expr,
        ExprStmt,
        FunctionDef,
        IfStmt,
        LocalDecl,
        Name,
        Number,
        Program,
        ReturnStmt,
        Stmt,
        StringLit,
        TaskDef,
        UnaryOp,
        WhileStmt,
    )
    from .dsl_imports import gather_imported_functions, gather_imported_tasks
except ImportError:
    from dsl_ast import (
        Assign,
        Attribute,
        BinaryOp,
        BoolLit,
        Call,
        ContinueStmt,
        Expr,
        ExprStmt,
        FunctionDef,
        IfStmt,
        LocalDecl,
        Name,
        Number,
        Program,
        ReturnStmt,
        Stmt,
        StringLit,
        TaskDef,
        UnaryOp,
        WhileStmt,
    )
    from dsl_imports import gather_imported_functions, gather_imported_tasks


EVENT_METHODS = {
    "OnTrigger": 26,
}

TYPE_ALIASES = {
    "Vector": "cvector",
}


@dataclass(frozen=True)
class TaskEvent:
    event_id: int
    op_label: str
    var_types: tuple[str, ...]


@dataclass(frozen=True)
class TaskInfo:
    vars: tuple[str, ...]
    params: int
    events: tuple[TaskEvent, ...]


@dataclass(frozen=True)
class AsmScript:
    strings: tuple[tuple[str, str], ...]
    imports: tuple[tuple[str, int], ...]
    run_op_label: str
    run_task: int
    tasks: tuple[TaskInfo, ...]


@dataclass(frozen=True)
class VarLocation:
    kind: str
    index: int
    type_name: str


@dataclass(frozen=True)
class FunctionSymbol:
    name: str
    params: tuple[tuple[str, str], ...]
    return_type: str
    body: list[Stmt]
    label: str
    kind: str


@dataclass(frozen=True)
class CallTarget:
    kind: str
    name: str
    label: Optional[str]
    params: tuple[tuple[str, str], ...]
    return_type: str
    object_expr: Optional[Expr] = None


@dataclass
class TempValue:
    ref_text: str
    type_name: str


class AsmBuilder:
    def __init__(self):
        self.instructions: list[str] = []
        self.labels: dict[str, int] = {}

    def mark(self, label: str) -> None:
        self.labels[label] = len(self.instructions)

    def emit(self, text: str) -> None:
        self.instructions.append(text)

    def addr(self, label: str) -> int:
        return self.labels[label]

    def render(self) -> list[tuple[int, str]]:
        def repl(match: re.Match[str]) -> str:
            label = match.group(1)
            if label not in self.labels:
                raise ValueError(f"Unknown ASM label '{label}'")
            return hex(self.labels[label])

        out: list[tuple[int, str]] = []
        for addr, text in enumerate(self.instructions):
            out.append((addr, re.sub(r"\{([A-Za-z0-9_]+)\}", repl, text)))
        return out


class ScriptCompiler:
    def __init__(self, program: Program, source_path: Path):
        if program.task is None:
            raise ValueError("Entry file must define a maintask")

        self.program = program
        self.source_path = source_path
        self.asm = AsmBuilder()
        self.imported_functions = list(gather_imported_functions(program.imports, source_path))
        self.imported_tasks = gather_imported_tasks(program.imports, source_path)
        self.main_task = program.task
        self.empty_base_task = TaskDef(name="", base_name=None, vars=[], functions=[])
        self.base_task = self._resolve_base_task(self.main_task)
        self.task_vars = self._build_task_vars()

        self.string_pool: list[tuple[str, str]] = []
        self.seen_strings: set[tuple[str, str]] = set()
        self.import_table: list[tuple[str, int]] = []
        self.seen_imports: set[tuple[str, int]] = set()
        self.label_counter = 0

        self.module_functions = self._build_module_function_map()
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
        for var in self.base_task.vars:
            vars_.append((var.name, self._canonical_type_name(var.type_name)))
        for var in self.main_task.vars:
            vars_.append((var.name, self._canonical_type_name(var.type_name)))
        return vars_

    def _build_module_function_map(self) -> dict[str, FunctionDef]:
        out: dict[str, FunctionDef] = {}
        for fn in self.imported_functions:
            out[fn.name] = fn
        return out

    def _effective_task_def(self) -> TaskDef:
        fn_map = {fn.name: fn for fn in self.base_task.functions}
        for fn in self.main_task.functions:
            fn_map[fn.name] = fn
        return TaskDef(
            name=self.main_task.name,
            base_name=self.base_task.name,
            vars=[],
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
        for fn in self.imported_functions:
            symbol = FunctionSymbol(
                name=fn.name,
                params=tuple((param.name, self._canonical_type_name(param.type_name)) for param in fn.params),
                return_type=self._canonical_type_name(fn.return_type),
                body=fn.body,
                label=f"module_{fn.name}",
                kind="module_function",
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


class FunctionCompileContext:
    def __init__(self, owner: ScriptCompiler, symbol: FunctionSymbol, call_mode: str):
        self.owner = owner
        self.asm = owner.asm
        self.symbol = symbol
        self.call_mode = call_mode
        self.temp_depth = 0
        self.locals = self._collect_locals(symbol.body)
        self.local_map = {name: VarLocation("local", index, type_name) for index, (name, type_name) in enumerate(self.locals)}
        self.param_map = {name: VarLocation("param", index, type_name) for index, (name, type_name) in enumerate(symbol.params)}
        self.task_var_map = {
            name: VarLocation("task", index, type_name)
            for index, (name, type_name) in enumerate(owner.task_vars)
        }
        self.loop_continue_labels: list[str] = []

        if call_mode == "event":
            self.has_return_slot = False
        else:
            self.has_return_slot = symbol.return_type != "void"

        self.frame_size = (1 if self.has_return_slot else 0) + len(symbol.params) + len(self.locals)

    def compile(self) -> None:
        self.asm.mark(self.symbol.label)
        if self.locals:
            local_types = ", ".join(type_name for _, type_name in self.locals)
            self.asm.emit(f"PushEmpty({local_types})")

        for stmt in self.symbol.body:
            self.compile_stmt(stmt)

        if self.temp_depth != 0:
            raise ValueError(f"Function {self.symbol.name} ended with unbalanced temp stack: {self.temp_depth}")

        if self.symbol.return_type == "void" or self.call_mode == "event":
            self.asm.emit(f"Return(); Pop({len(self.locals)})")

    def compile_stmt(self, stmt: Stmt) -> None:
        if isinstance(stmt, LocalDecl):
            if stmt.init is not None:
                self.compile_assign_to_location(self.resolve_name(stmt.name), stmt.init)
            return

        if isinstance(stmt, Assign):
            if not isinstance(stmt.target, Name):
                raise ValueError(f"Unsupported assignment target: {stmt.target!r}")
            self.compile_assign_to_location(self.resolve_name(stmt.target.value), stmt.value)
            return

        if isinstance(stmt, ExprStmt):
            self.compile_call_stmt(stmt.expr)
            return

        if isinstance(stmt, IfStmt):
            else_label = self.owner._new_label("if_else")
            end_label = self.owner._new_label("if_end")
            self.compile_expr(stmt.cond)
            self.asm.emit(f"IF (Stack[-1] == 0) GOTO {{{else_label}}}; Pop(1)")
            self.temp_depth -= 1
            for inner in stmt.then_body:
                self.compile_stmt(inner)
            if stmt.else_body:
                self.asm.emit(f"GOTO {{{end_label}}}")
            self.asm.mark(else_label)
            for inner in stmt.else_body:
                self.compile_stmt(inner)
            if stmt.else_body:
                self.asm.mark(end_label)
            return

        if isinstance(stmt, WhileStmt):
            loop_label = self.owner._new_label("while_loop")
            continue_label = self.owner._new_label("while_continue")
            end_label = self.owner._new_label("while_end")
            self.asm.mark(loop_label)
            self.compile_expr(stmt.cond)
            self.asm.emit(f"IF (Stack[-1] == 0) GOTO {{{end_label}}}; Pop(1)")
            self.temp_depth -= 1
            self.loop_continue_labels.append(continue_label)
            for inner in stmt.body:
                self.compile_stmt(inner)
            self.loop_continue_labels.pop()
            self.asm.mark(continue_label)
            self.asm.emit(f"GOTO {{{loop_label}}}")
            self.asm.mark(end_label)
            return

        if isinstance(stmt, ReturnStmt):
            self.compile_return(stmt)
            return

        if isinstance(stmt, ContinueStmt):
            self.compile_continue()
            return

        raise ValueError(f"Unsupported statement: {stmt!r}")

    def compile_return(self, stmt: ReturnStmt) -> None:
        if stmt.value is None:
            self.asm.emit(f"Return(); Pop({len(self.locals)})")
            return

        if not self.has_return_slot:
            raise ValueError(f"Function {self.symbol.name} cannot return a value")

        return_ref = self.ref_for_frame_index(0, 1)
        self.compile_expr(stmt.value)
        self.emit_move(return_ref, "Stack[-1]")
        self.asm.emit("Pop(1)")
        self.temp_depth -= 1
        self.asm.emit(f"Return(); Pop({len(self.locals)})")

    def compile_continue(self) -> None:
        if not self.loop_continue_labels:
            raise ValueError(f"continue used outside of a loop in function {self.symbol.name}")
        self.asm.emit(f"GOTO {{{self.loop_continue_labels[-1]}}}")

    def compile_assign_to_location(self, location: VarLocation, expr: Expr) -> None:
        if self.try_emit_direct_assignment(location, expr):
            return
        target_ref = self.ref_for_location_with_extra(location, 1)
        self.compile_expr(expr)
        self.emit_move(target_ref, "Stack[-1]")
        self.asm.emit("Pop(1)")
        self.temp_depth -= 1

    def compile_call_stmt(self, expr: Expr) -> None:
        if not isinstance(expr, Call):
            raise ValueError("Only call expressions may be used as standalone statements")
        target = self.resolve_call_target(expr.callee)
        self.emit_call(target, expr.args, expect_result=False)

    def compile_expr(self, expr: Expr) -> str:
        if isinstance(expr, Name):
            self.push_var(self.resolve_name(expr.value))
            return self.infer_expr_type(expr)

        if isinstance(expr, Number):
            if "." in expr.text:
                self.asm.emit(f"Push((float) {expr.text})")
            else:
                self.asm.emit(f"Push((int) {expr.text})")
            self.temp_depth += 1
            return self.infer_expr_type(expr)

        if isinstance(expr, StringLit):
            self.owner._intern_string("W", expr.value)
            self.asm.emit(f'Push("{expr.value}")')
            self.temp_depth += 1
            return "string"

        if isinstance(expr, BoolLit):
            self.asm.emit(f"Push((bool) {1 if expr.value else 0})")
            self.temp_depth += 1
            return "bool"

        if isinstance(expr, UnaryOp):
            self.compile_expr(expr.operand)
            top_ref = "Stack[-1]"
            if expr.op == "-":
                self.asm.emit(f"{top_ref} = -{top_ref}; Pop(0);")
                return self.infer_expr_type(expr)
            if expr.op == "not":
                self.asm.emit(f"{top_ref} = !{top_ref}; Pop(0);")
                return "bool"
            raise ValueError(f"Unsupported unary operator: {expr.op}")

        if isinstance(expr, BinaryOp):
            left_location = self.try_direct_location(expr.left)
            right_location = self.try_direct_location(expr.right)
            arithmetic_ops = {
                "+": "+",
                "-": "-",
                "*": "*",
                "/": "/",
            }
            compare_ops = {
                "==": "==",
                ">": ">",
                "<": "<",
                ">=": ">=",
                "<=": "<=",
            }
            if left_location is not None:
                left_ref = self.ref_for_location_with_extra(left_location, 1)
                self.compile_expr(expr.right)
                if expr.op in arithmetic_ops:
                    self.asm.emit(f"Pop(1); Push({left_ref} {arithmetic_ops[expr.op]} Stack[-1]);")
                    return self.infer_expr_type(expr)
                if expr.op in compare_ops:
                    self.asm.emit(f"Pop(1); Push((bool) {left_ref} {compare_ops[expr.op]} Stack[-1])")
                    return self.infer_expr_type(expr)

            if right_location is not None:
                right_ref = self.ref_for_location_with_extra(right_location, 1)
                self.compile_expr(expr.left)
                if expr.op in arithmetic_ops:
                    self.asm.emit(f"Pop(1); Push(Stack[-1] {arithmetic_ops[expr.op]} {right_ref});")
                    return self.infer_expr_type(expr)
                if expr.op in compare_ops:
                    self.asm.emit(f"Pop(1); Push((bool) Stack[-1] {compare_ops[expr.op]} {right_ref})")
                    return self.infer_expr_type(expr)

            self.compile_expr(expr.left)
            self.compile_expr(expr.right)
            if expr.op in arithmetic_ops:
                self.asm.emit(f"Pop(1); Push(Stack[-2] {arithmetic_ops[expr.op]} Stack[-1]);")
                self.temp_depth -= 1
                return self.infer_expr_type(expr)
            if expr.op in compare_ops:
                self.asm.emit(f"Pop(1); Push((bool) Stack[-2] {compare_ops[expr.op]} Stack[-1])")
                self.temp_depth -= 1
                return self.infer_expr_type(expr)
            else:
                raise ValueError(f"Unsupported binary operator: {expr.op}")

        if isinstance(expr, Call):
            target = self.resolve_call_target(expr.callee)
            return self.emit_call(target, expr.args, expect_result=True)

        raise ValueError(f"Unsupported expression: {expr!r}")

    def emit_call(self, target: CallTarget, args: list[Expr], expect_result: bool) -> str:
        if target.kind == "index":
            if len(args) != 2:
                raise ValueError("index() expects exactly 2 arguments")
            value_ref, value_type, cleanup = self.compile_argument_ref(args[0])
            if not isinstance(args[1], Number):
                raise ValueError("index() currently requires a numeric literal index")
            idx = int(float(args[1].text))
            self.asm.emit(f"Push(CvectorIndex({value_ref}, {idx}))")
            self.temp_depth += 1
            if cleanup:
                self.asm.emit(f"Pop({cleanup})")
                self.temp_depth -= cleanup
            return "float"

        if target.kind == "native":
            if expect_result:
                raise ValueError(f"Native call {target.name} is not supported as an expression yet")
            arg_refs: list[str] = []
            cleanup = 0
            for arg in args:
                arg_ref, _, arg_cleanup = self.compile_argument_ref(arg)
                arg_refs.append(arg_ref)
                cleanup += arg_cleanup
            self.owner._intern_import(target.name, len(arg_refs))
            self.asm.emit(f"@ {target.name}({', '.join(arg_refs)})")
            self.asm.emit("Pop(0)")
            if cleanup:
                self.asm.emit(f"Pop({cleanup})")
                self.temp_depth -= cleanup
            return "void"

        if target.kind == "object":
            if expect_result:
                raise ValueError(f"Object call {target.name} is not supported as an expression yet")
            if target.object_expr is None:
                raise ValueError("Missing object expression")
            obj_ref, _, obj_cleanup = self.compile_argument_ref(target.object_expr)
            if not obj_ref.startswith("Stack["):
                raise ValueError("Object method calls currently require stack-addressable objects")
            arg_refs: list[str] = []
            cleanup = obj_cleanup
            for arg in args:
                arg_ref, _, arg_cleanup = self.compile_argument_ref(arg)
                arg_refs.append(arg_ref)
                cleanup += arg_cleanup
            self.owner._intern_string("A", target.name)
            obj_var = self._var_number_from_ref(obj_ref)
            self.asm.emit(f"@@ {target.name}({', '.join(arg_refs)}); Obj={obj_var}")
            self.asm.emit("Pop(0)")
            if cleanup:
                self.asm.emit(f"Pop({cleanup})")
                self.temp_depth -= cleanup
            return "void"

        return self.emit_internal_call(target, args, expect_result)

    def emit_internal_call(self, target: CallTarget, args: list[Expr], expect_result: bool) -> str:
        if target.label is None:
            raise ValueError(f"Internal call target {target.name} has no label")

        if len(args) != len(target.params):
            raise ValueError(f"{target.name} expects {len(target.params)} args, got {len(args)}")

        slot_types: list[str] = []
        if target.return_type != "void":
            slot_types.append(target.return_type)
        slot_types.extend(param_type for _, param_type in target.params)

        arg_pop = len(target.params)
        used_scope_marker = False
        if slot_types:
            self.asm.emit(f"PushEmpty({', '.join(slot_types)})")
            self.temp_depth += len(slot_types)
        elif not args:
            self.asm.emit("PushEmpty()")
            self.temp_depth += 1
            used_scope_marker = True

        for arg_index, arg_expr in enumerate(args):
            target_offset = len(target.params) - arg_index
            target_ref = f"Stack[-{target_offset}]"
            target_type = target.params[arg_index][1]
            direct_literal = self.try_render_inline_value(arg_expr, preferred_type=target_type)
            if direct_literal is not None:
                self.asm.emit(f"{target_ref} = {direct_literal}")
                continue

            self.compile_expr(arg_expr)
            value_target_ref = f"Stack[-{target_offset + 1}]"
            self.emit_move(value_target_ref, "Stack[-1]")
            self.asm.emit("Pop(1)")
            self.temp_depth -= 1

        self.asm.emit(f"Call2 {{{target.label}}}")
        if target.return_type == "void":
            total_pop = arg_pop + (1 if used_scope_marker else 0)
            if total_pop:
                self.asm.emit(f"Pop({total_pop})")
                self.temp_depth -= total_pop
            return "void"

        if expect_result:
            if arg_pop:
                self.asm.emit(f"Pop({arg_pop})")
                self.temp_depth -= arg_pop
            return target.return_type

        total_pop = arg_pop + 1
        self.asm.emit(f"Pop({total_pop})")
        self.temp_depth -= total_pop
        return target.return_type

    def compile_argument_ref(self, expr: Expr) -> tuple[str, str, int]:
        direct = self.try_direct_ref(expr)
        if direct is not None:
            return direct[0], direct[1], 0
        expr_type = self.compile_expr(expr)
        return "Stack[-1]", expr_type, 1

    def try_direct_ref(self, expr: Expr) -> Optional[tuple[str, str]]:
        location = self.try_direct_location(expr)
        if location is not None:
            return self.ref_for_location(location), location.type_name
        return None

    def try_direct_location(self, expr: Expr) -> Optional[VarLocation]:
        if isinstance(expr, Name):
            return self.resolve_name(expr.value)
        return None

    def try_emit_direct_assignment(self, location: VarLocation, expr: Expr) -> bool:
        target_ref = self.ref_for_location(location)

        inline_value = self.try_render_inline_value(expr, preferred_type=location.type_name)
        if inline_value is not None:
            self.asm.emit(f"{target_ref} = {inline_value}")
            return True

        if isinstance(expr, BinaryOp) and expr.op in {"+", "-", "*", "/", "==", ">", "<", ">=", "<="}:
            left_location = self.try_direct_location(expr.left)
            right_location = self.try_direct_location(expr.right)
            if left_location is not None and right_location is not None:
                left_ref = self.ref_for_location(left_location)
                right_ref = self.ref_for_location(right_location)
                if expr.op in {"==", ">", "<", ">=", "<="}:
                    self.asm.emit(f"{target_ref} = (bool) {left_ref} {expr.op} {right_ref}; Pop(0);")
                else:
                    self.asm.emit(f"{target_ref} = {left_ref} {expr.op} {right_ref}; Pop(0);")
                return True

        return False

    def try_render_direct_operand(self, expr: Expr) -> Optional[str]:
        location = self.try_direct_location(expr)
        if location is not None:
            return self.ref_for_location(location)
        return self.try_render_inline_value(expr)

    def try_render_inline_value(self, expr: Expr, preferred_type: Optional[str] = None) -> Optional[str]:
        if isinstance(expr, Number):
            if preferred_type == "float":
                return f"(float) {expr.text}"
            if "." in expr.text:
                return f"(float) {expr.text}"
            return f"(int) {expr.text}"
        if isinstance(expr, StringLit):
            self.owner._intern_string("W", expr.value)
            return f'"{expr.value}"'
        if isinstance(expr, BoolLit):
            return f"(bool) {1 if expr.value else 0}"
        return None

    def resolve_name(self, name: str) -> VarLocation:
        if name in self.local_map:
            return self.local_map[name]
        if name in self.param_map:
            return self.param_map[name]
        if name in self.task_var_map:
            return self.task_var_map[name]
        raise ValueError(f"Unknown variable '{name}' in function {self.symbol.name}")

    def ref_for_location(self, location: VarLocation) -> str:
        return self.ref_for_location_with_extra(location, 0)

    def ref_for_location_with_extra(self, location: VarLocation, extra_temps: int) -> str:
        if location.kind == "task":
            return f"Stack[{location.index} + Tasks[-1].StackPointer]"

        if location.kind == "param":
            base_index = (1 if self.has_return_slot else 0) + location.index
            return self.ref_for_frame_index(base_index, extra_temps)

        if location.kind == "local":
            base_index = (1 if self.has_return_slot else 0) + len(self.symbol.params) + location.index
            return self.ref_for_frame_index(base_index, extra_temps)

        raise ValueError(f"Unsupported location kind: {location.kind}")

    def return_ref(self) -> str:
        if not self.has_return_slot:
            raise ValueError(f"Function {self.symbol.name} has no return slot")
        return self.ref_for_frame_index(0)

    def ref_for_frame_index(self, frame_index: int, extra_temps: int = 0) -> str:
        offset = self.temp_depth + extra_temps + self.frame_size - frame_index
        return f"Stack[-{offset}]"

    def is_regular_stack_ref(self, ref_text: str) -> bool:
        return re.fullmatch(r"Stack\[-\d+\]", ref_text) is not None

    def emit_move(self, dest_ref: str, src_ref: str) -> None:
        if self.is_regular_stack_ref(dest_ref) and self.is_regular_stack_ref(src_ref):
            self.asm.emit(f"{src_ref} = {dest_ref}")
            return
        self.asm.emit(f"{dest_ref} = {src_ref}")

    def push_var(self, location: VarLocation) -> None:
        if location.kind == "task":
            self.asm.emit(f"Push( Stack[{location.index} + Tasks[-1].StackPointer] )")
        else:
            self.asm.emit(f"Push( {self.ref_for_location(location)} )")
        self.temp_depth += 1

    def resolve_call_target(self, callee: Expr) -> CallTarget:
        if isinstance(callee, Name):
            if callee.value == "index":
                return CallTarget("index", callee.value, None, (), "float")

            task_symbol = self.owner.task_method_symbols.get(callee.value)
            if task_symbol is not None:
                return CallTarget("internal", callee.value, task_symbol.label, task_symbol.params, task_symbol.return_type)

            module_fn = self.owner.module_functions.get(callee.value)
            if module_fn is not None:
                return CallTarget(
                    "internal",
                    callee.value,
                    f"module_{module_fn.name}",
                    tuple((param.name, param.type_name) for param in module_fn.params),
                    module_fn.return_type,
                )

        if isinstance(callee, Attribute):
            if isinstance(callee.base, Name) and callee.base.value == "native":
                return CallTarget("native", callee.name, None, (), "void")

            if isinstance(callee.base, Name) and callee.base.value == "super":
                base_symbol = self.owner.base_method_symbols.get(callee.name)
                if base_symbol is None:
                    raise ValueError(f"Unknown super method {callee.name}")
                return CallTarget("internal", callee.name, base_symbol.label, base_symbol.params, base_symbol.return_type)

            return CallTarget("object", callee.name, None, (), "void", object_expr=callee.base)

        raise ValueError(f"Unsupported callee: {callee!r}")

    def infer_expr_type(self, expr: Expr) -> str:
        if isinstance(expr, Name):
            return self.resolve_name(expr.value).type_name
        if isinstance(expr, Number):
            return "float" if "." in expr.text else "int"
        if isinstance(expr, StringLit):
            return "string"
        if isinstance(expr, BoolLit):
            return "bool"
        if isinstance(expr, UnaryOp):
            if expr.op == "not":
                return "bool"
            return self.infer_expr_type(expr.operand)
        if isinstance(expr, BinaryOp):
            if expr.op in {"==", ">", "<", ">=", "<="}:
                return "bool"
            left_type = self.infer_expr_type(expr.left)
            right_type = self.infer_expr_type(expr.right)
            if "float" in (left_type, right_type):
                return "float"
            return left_type
        if isinstance(expr, Call):
            target = self.resolve_call_target(expr.callee)
            return target.return_type
        raise ValueError(f"Unable to infer expression type for {expr!r}")

    def _collect_locals(self, body: list[Stmt]) -> list[tuple[str, str]]:
        out: list[tuple[str, str]] = []
        seen: set[str] = set()

        def walk(stmts: list[Stmt]) -> None:
            for stmt in stmts:
                if isinstance(stmt, LocalDecl):
                    if stmt.name in seen:
                        continue
                    seen.add(stmt.name)
                    out.append((stmt.name, self.owner._canonical_type_name(stmt.type_name)))
                    continue
                if isinstance(stmt, IfStmt):
                    walk(stmt.then_body)
                    walk(stmt.else_body)
                    continue
                if isinstance(stmt, WhileStmt):
                    walk(stmt.body)

        walk(body)
        return out

    def _var_number_from_ref(self, ref_text: str) -> int:
        match = re.match(r"Stack\[-(\d+)\]$", ref_text)
        if not match:
            raise ValueError(f"Expected a stack reference, got {ref_text}")
        return int(match.group(1))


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
