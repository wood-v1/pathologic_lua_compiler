from __future__ import annotations

import re
from typing import Optional, TYPE_CHECKING

from .dsl_runtime import (
    Assign,
    Attribute,
    BinaryOp,
    BoolLit,
    BreakStmt,
    Call,
    ContinueStmt,
    EventToggleStmt,
    Expr,
    ExprStmt,
    ForStmt,
    IfStmt,
    LocalDecl,
    Name,
    NullLit,
    Number,
    ReturnStmt,
    RunCall,
    Stmt,
    StringLit,
    UnaryOp,
    VectorLit,
    WhileStmt,
)
from .models import CallTarget, ConstValue, VarLocation
from .native_api import format_native_function_arities, get_native_function_arities

if TYPE_CHECKING:
    from .compiler import ScriptCompiler
    from .models import FunctionSymbol


class FunctionCompileContext:
    def __init__(
        self,
        owner: ScriptCompiler,
        symbol: FunctionSymbol,
        call_mode: str,
        task_var_map: Optional[dict[str, VarLocation]] = None,
        scope_const_map: Optional[dict[str, ConstValue]] = None,
        module_var_map: Optional[dict[str, VarLocation]] = None,
        module_qualified_var_maps: Optional[dict[str, dict[str, VarLocation]]] = None,
        method_symbols: Optional[dict[str, FunctionSymbol]] = None,
        super_symbols: Optional[dict[str, FunctionSymbol]] = None,
        global_symbols: Optional[dict[str, FunctionSymbol]] = None,
    ):
        self.owner = owner
        self.asm = owner.asm
        self.symbol = symbol
        self.call_mode = call_mode
        self.temp_depth = 0
        self.param_map = {name: VarLocation("param", index, type_name) for index, (name, type_name) in enumerate(symbol.params)}
        self.task_var_map = task_var_map or {}
        self.scope_const_map = scope_const_map if scope_const_map is not None else self._build_scope_const_map()
        self.module_var_map = module_var_map or {}
        self.module_qualified_var_maps = module_qualified_var_maps or {}
        self.method_symbols = method_symbols or {}
        self.super_symbols = super_symbols or {}
        self.global_symbols = global_symbols or {}
        self.locals = self._collect_locals(symbol.body)
        self.hidden_local_types: list[str] = []
        if call_mode == "internal":
            self.hidden_local_types.extend(type_name for _, _, type_name in self.locals)
        self.local_decl_locations = {
            decl_key: VarLocation("local", len(self.hidden_local_types) + index, type_name)
            for index, (decl_key, _, type_name) in enumerate(self.locals)
        }
        self.local_scope_stack: list[dict[str, VarLocation]] = [{}]
        self.local_scope_declared_locations: list[set[VarLocation]] = [set()]
        self.definitely_null_locals: set[VarLocation] = set()
        self.loop_continue_labels: list[str] = []
        self.loop_break_labels: list[str] = []

        if call_mode == "event":
            self.has_return_slot = False
        else:
            self.has_return_slot = symbol.return_type != "void"

        self.frame_size = (1 if self.has_return_slot else 0) + len(symbol.params) + len(self.hidden_local_types) + len(self.locals)

    def _build_scope_const_map(self) -> dict[str, ConstValue]:
        if self.symbol.kind.startswith("module_function:"):
            module_name = self.symbol.kind.split(":", 1)[1]
            return self.owner.module_const_values.get(module_name, {})
        return {}

    def compile(self) -> None:
        self.asm.mark(self.symbol.label)
        if self.call_mode == "event" and self.symbol.params and not self.locals:
            self.asm.emit("PushEmpty()")
        if self.hidden_local_types or self.locals:
            local_types = ", ".join(
                self.owner._canonical_type_name(type_name)
                for type_name in [*self.hidden_local_types, *(type_name for _, _, type_name in self.locals)]
            )
            self.asm.emit(f"PushEmpty({local_types})")

        for stmt in self.symbol.body:
            self.compile_stmt(stmt)

        if self.temp_depth != 0:
            raise ValueError(f"Function {self.symbol.name} ended with unbalanced temp stack: {self.temp_depth}")

        if self.symbol.return_type == "void" or self.call_mode == "event":
            self.asm.emit(f"Return(); Pop({len(self.hidden_local_types) + len(self.locals)})")

    def compile_stmt(self, stmt: Stmt) -> None:
        if isinstance(stmt, LocalDecl):
            location = self.local_decl_locations[id(stmt)]
            if stmt.init is not None:
                self.compile_assign_to_location(
                    location,
                    stmt.init,
                    context=f"assignment to '{stmt.name}'",
                    is_initialization=True,
                )
            self.bind_local(stmt.name, location)
            self._update_definitely_null_state_for_declaration(location, stmt.init)
            return

        if isinstance(stmt, Assign):
            component_target = self.try_resolve_vector_component_target(stmt.target)
            if component_target is not None:
                self.compile_assign_to_vector_component(*component_target, stmt.value)
                return
            location = self.resolve_assignment_target(stmt.target)
            self.compile_assign_to_location(location, stmt.value)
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
            self.push_local_scope()
            for inner in stmt.then_body:
                self.compile_stmt(inner)
            self.pop_local_scope()
            if stmt.else_body:
                self.asm.emit(f"GOTO {{{end_label}}}")
            self.asm.mark(else_label)
            self.push_local_scope()
            for inner in stmt.else_body:
                self.compile_stmt(inner)
            self.pop_local_scope()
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
            self.loop_break_labels.append(end_label)
            self.push_local_scope()
            for inner in stmt.body:
                self.compile_stmt(inner)
            self.pop_local_scope()
            self.loop_continue_labels.pop()
            self.loop_break_labels.pop()
            self.asm.mark(continue_label)
            self.asm.emit(f"GOTO {{{loop_label}}}")
            self.asm.mark(end_label)
            return

        if isinstance(stmt, ForStmt):
            self.compile_for_stmt(stmt)
            return

        if isinstance(stmt, ReturnStmt):
            self.compile_return(stmt)
            return

        if isinstance(stmt, ContinueStmt):
            self.compile_continue()
            return

        if isinstance(stmt, BreakStmt):
            self.compile_break()
            return

        if isinstance(stmt, EventToggleStmt):
            instr = "EventEnable" if stmt.enabled else "EventDisable"
            self.asm.emit(f"{instr}({stmt.event_id})")
            return

        raise ValueError(f"Unsupported statement: {stmt!r}")

    def compile_return(self, stmt: ReturnStmt) -> None:
        local_pop_count = len(self.hidden_local_types) + len(self.locals)
        if stmt.value is None:
            self.asm.emit(f"Return(); Pop({local_pop_count})")
            return

        if not self.has_return_slot:
            raise ValueError(f"Function {self.symbol.name} cannot return a value")
        if self.symbol.return_type != "object" and self.expr_is_definitely_null(stmt.value):
            raise ValueError(
                f"Function {self.symbol.name} cannot return null from a {self.symbol.return_type} function"
            )

        return_ref = self.ref_for_frame_index(0)
        direct_literal = self.try_render_inline_value(stmt.value, preferred_type=self.symbol.return_type)
        if direct_literal is not None:
            self.asm.emit(f"{return_ref} = {direct_literal}")
            self.asm.emit(f"Return(); Pop({local_pop_count})")
            return

        direct_location = self.try_direct_location(stmt.value)
        if direct_location is not None:
            if direct_location.kind == "global":
                self.push_var(direct_location)
                return_ref = self.ref_for_frame_index(0)
                self.emit_move(return_ref, "Stack[-1]")
                self.asm.emit("Pop(1)")
                self.temp_depth -= 1
                self.asm.emit(f"Return(); Pop({local_pop_count})")
                return

            direct_ref = self.ref_for_location(direct_location)
            self.emit_move(return_ref, direct_ref)
            self.asm.emit(f"Return(); Pop({local_pop_count})")
            return

        self.compile_expr(stmt.value)
        return_ref = self.ref_for_frame_index(0)
        self.emit_move(return_ref, "Stack[-1]")
        self.asm.emit("Pop(1)")
        self.temp_depth -= 1
        self.asm.emit(f"Return(); Pop({local_pop_count})")

    def compile_continue(self) -> None:
        if not self.loop_continue_labels:
            raise ValueError(f"continue used outside of a loop in function {self.symbol.name}")
        self.asm.emit(f"GOTO {{{self.loop_continue_labels[-1]}}}")

    def compile_break(self) -> None:
        if not self.loop_break_labels:
            raise ValueError(f"break used outside of a loop in function {self.symbol.name}")
        self.asm.emit(f"GOTO {{{self.loop_break_labels[-1]}}}")

    def compile_for_stmt(self, stmt: ForStmt) -> None:
        loop_location = self.local_decl_locations[id(stmt)]
        limit_location = self.local_decl_locations[self._for_limit_slot_key(stmt)]
        step_location = self.local_decl_locations[self._for_step_slot_key(stmt)]

        loop_type = loop_location.type_name
        default_step = Number("1.0") if loop_type == "float" else Number("1")

        self.compile_assign_to_location(loop_location, stmt.start, context=f"for initializer '{stmt.var_name}'")
        self.compile_assign_to_location(limit_location, stmt.stop, context=f"for limit '{stmt.var_name}'")
        self.compile_assign_to_location(
            step_location,
            stmt.step if stmt.step is not None else default_step,
            context=f"for step '{stmt.var_name}'",
        )
        self._update_definitely_null_state_for_declaration(loop_location, stmt.start)

        loop_label = self.owner._new_label("for_loop")
        negative_step_label = self.owner._new_label("for_negative_step")
        body_label = self.owner._new_label("for_body")
        continue_label = self.owner._new_label("for_continue")
        end_label = self.owner._new_label("for_end")
        constant_step_value = self.try_eval_numeric_const_expr(stmt.step if stmt.step is not None else default_step)

        self.push_local_scope()
        self.bind_local(stmt.var_name, loop_location)

        self.asm.mark(loop_label)
        limit_ref = self.ref_for_location(limit_location)
        if constant_step_value is not None:
            loop_compare_ref = self.ref_for_location_with_extra(loop_location, 1)
            self.asm.emit(f"Push({limit_ref})")
            self.temp_depth += 1
            compare_op = "<=" if constant_step_value >= 0 else ">="
            self.asm.emit(f"Pop(1); Push((bool) {loop_compare_ref} {compare_op} Stack[-1])")
            self.asm.emit(f"IF (Stack[-1] == 0) GOTO {{{end_label}}}; Pop(1)")
            self.temp_depth -= 1
            self.asm.emit(f"GOTO {{{body_label}}}")
        else:
            zero_literal = "(float) 0" if loop_type == "float" else "(int) 0"
            self.asm.emit(f"Push({zero_literal})")
            self.temp_depth += 1
            step_compare_ref = self.ref_for_location(step_location)
            self.asm.emit(f"Pop(1); Push((bool) {step_compare_ref} >= Stack[-1])")
            self.asm.emit(f"IF (Stack[-1] == 0) GOTO {{{negative_step_label}}}; Pop(1)")
            self.temp_depth -= 1

            self.asm.emit(f"Push({limit_ref})")
            self.temp_depth += 1
            loop_compare_ref = self.ref_for_location(loop_location)
            self.asm.emit(f"Pop(1); Push((bool) {loop_compare_ref} <= Stack[-1])")
            self.asm.emit(f"IF (Stack[-1] == 0) GOTO {{{end_label}}}; Pop(1)")
            self.temp_depth -= 1
            self.asm.emit(f"GOTO {{{body_label}}}")

            self.asm.mark(negative_step_label)
            self.asm.emit(f"Push({limit_ref})")
            self.temp_depth += 1
            loop_compare_ref = self.ref_for_location(loop_location)
            self.asm.emit(f"Pop(1); Push((bool) {loop_compare_ref} >= Stack[-1])")
            self.asm.emit(f"IF (Stack[-1] == 0) GOTO {{{end_label}}}; Pop(1)")
            self.temp_depth -= 1
            self.asm.emit(f"GOTO {{{body_label}}}")

        self.loop_continue_labels.append(continue_label)
        self.loop_break_labels.append(end_label)
        self.asm.mark(body_label)
        for inner in stmt.body:
            self.compile_stmt(inner)
        self.loop_continue_labels.pop()
        self.loop_break_labels.pop()

        self.asm.mark(continue_label)
        loop_update_ref = self.ref_for_location(loop_location)
        step_update_ref = self.ref_for_location(step_location)
        self.asm.emit(f"{loop_update_ref} = {loop_update_ref} + {step_update_ref}; Pop(0);")
        self.asm.emit(f"GOTO {{{loop_label}}}")

        self.asm.mark(end_label)
        self.pop_local_scope()

    def compile_assign_to_location(
        self,
        location: VarLocation,
        expr: Expr,
        context: Optional[str] = None,
        is_initialization: bool = False,
    ) -> None:
        if context is None:
            context = f"assignment to '{self.describe_location(location)}'"
        self.ensure_null_assignment_allowed(location.type_name, expr, context=context)
        if self.try_emit_materialized_call_assignment(location, expr):
            self._update_definitely_null_state_after_assignment(location, expr)
            return
        if self.try_emit_direct_assignment(location, expr):
            self._update_definitely_null_state_after_assignment(location, expr)
            return
        if is_initialization and self.try_emit_materialized_init_assignment(location, expr):
            self._update_definitely_null_state_after_assignment(location, expr)
            return
        self.compile_expr(expr)
        self.emit_store_from_stack_top(location, pop_count=1)
        self._update_definitely_null_state_after_assignment(location, expr)

    def try_emit_materialized_init_assignment(self, location: VarLocation, expr: Expr) -> bool:
        return False

    def try_emit_materialized_call_assignment(self, location: VarLocation, expr: Expr) -> bool:
        if location.kind not in {"local", "param"}:
            return False
        if isinstance(expr, Call):
            target = self.resolve_call_target(expr.callee)
            if target.kind != "internal" or target.return_type == "void":
                return False
            self.emit_materialized_internal_call_assignment(location, target, expr.args)
            self.forget_definitely_null_from_args(expr.args)
            return True
        return False

    def emit_materialized_internal_call_assignment(
        self,
        location: VarLocation,
        target: CallTarget,
        args: list[Expr],
    ) -> None:
        if target.label is None:
            raise ValueError(f"Internal call target {target.name} has no label")
        if len(args) != len(target.params):
            raise ValueError(f"{target.name} expects {len(target.params)} args, got {len(args)}")
        if target.return_type == "void":
            raise ValueError(f"Materialized call assignment requires non-void target {target.name}")

        slot_types: list[str] = [target.return_type]
        slot_types.extend(param_type for _, param_type in target.params)
        canonical_slot_types = [self.owner._canonical_type_name(type_name) for type_name in slot_types]
        self.asm.emit(f"PushEmpty({', '.join(canonical_slot_types)})")
        self.temp_depth += len(slot_types)

        for arg_index, arg_expr in enumerate(args):
            target_offset = len(target.params) - arg_index
            target_ref = f"Stack[-{target_offset}]"
            target_type = target.params[arg_index][1]
            self.ensure_null_assignment_allowed(target_type, arg_expr, context=f"argument {arg_index + 1} of {target.name}")
            direct_literal = self.try_render_inline_value(arg_expr, preferred_type=target_type)
            if direct_literal is not None:
                self.asm.emit(f"{target_ref} = {direct_literal}")
                continue

            direct_location = self.try_direct_location(arg_expr)
            if direct_location is not None:
                direct_ref = self.ref_for_location(direct_location)
                self.emit_move(target_ref, direct_ref)
                continue

            self.compile_expr(arg_expr)
            value_target_ref = f"Stack[-{target_offset + 1}]"
            self.emit_move(value_target_ref, "Stack[-1]")
            self.asm.emit("Pop(1)")
            self.temp_depth -= 1

        self.asm.emit(f"Call2 {{{target.label}}}")
        source_ref = f"Stack[-{len(slot_types)}]"
        target_ref = self.ref_for_location(location)
        self.emit_move(target_ref, source_ref)
        self.asm.emit(f"Pop({len(slot_types)})")
        self.temp_depth -= len(slot_types)

    def compile_assign_to_vector_component(self, location: VarLocation, component_index: int, expr: Expr) -> None:
        expr_type = self.infer_expr_type(expr)
        if expr_type not in {"int", "float"}:
            raise ValueError(
                f"Vector component assignment expects a numeric value, got {expr_type} in function {self.symbol.name}"
            )
        if expr_type == "int":
            inline_float = self.try_render_inline_value(expr, preferred_type="float")
            if inline_float is not None:
                self.asm.emit(f"Push({inline_float})")
                self.temp_depth += 1
                self.asm.emit(f"CvectorIndex({self.ref_for_location(location)}, {component_index}) = Stack[-1];")
                self.temp_depth -= 1
                return
        self.compile_expr(expr)
        if expr_type == "int":
            self.asm.emit("Push((float) 1.0)")
            self.temp_depth += 1
            self.asm.emit("Stack[-2] = Stack[-2] * Stack[-1]; Pop(1);")
            self.temp_depth -= 1
        self.asm.emit(f"CvectorIndex({self.ref_for_location(location)}, {component_index}) = Stack[-1];")
        self.temp_depth -= 1

    def compile_call_stmt(self, expr: Expr) -> None:
        if isinstance(expr, Call):
            target = self.resolve_call_target(expr.callee)
            self.emit_call(target, expr.args, expect_result=False)
            self.forget_definitely_null_from_args(expr.args)
            return
        if isinstance(expr, RunCall):
            self.emit_run_call(expr, expect_result=False)
            self.forget_definitely_null_from_args(expr.args)
            return
        raise ValueError("Only call expressions may be used as standalone statements")

    def compile_expr(self, expr: Expr) -> str:
        if isinstance(expr, Name):
            location = self.try_resolve_name(expr.value)
            if location is not None:
                self.push_var(location)
                return location.type_name
            const_value = self.try_resolve_const_expr(expr)
            if const_value is not None:
                self.push_const_value(const_value)
                return const_value.type_name
            raise ValueError(f"Unknown variable '{expr.value}' in function {self.symbol.name}")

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

        if isinstance(expr, NullLit):
            self.asm.emit("PushEmpty(object)")
            self.temp_depth += 1
            return "object"

        if isinstance(expr, VectorLit):
            self.asm.emit(f"Push(CVector({self._format_vector_component(expr.x)}, {self._format_vector_component(expr.y)}, {self._format_vector_component(expr.z)}))")
            self.temp_depth += 1
            return "cvector"

        if isinstance(expr, Attribute):
            const_value = self.try_resolve_const_expr(expr)
            if const_value is not None:
                self.push_const_value(const_value)
                return const_value.type_name
            qualified_module_var = self.try_resolve_qualified_module_var(expr)
            if qualified_module_var is not None:
                self.push_var(qualified_module_var)
                return qualified_module_var.type_name
            vector_component = self.try_resolve_vector_component_target(expr)
            if vector_component is not None:
                location, component_index = vector_component
                self.asm.emit(f"Push(CvectorIndex({self.ref_for_location(location)}, {component_index}))")
                self.temp_depth += 1
                return "float"
            raise ValueError(f"Unsupported attribute expression: {expr!r}")

        if isinstance(expr, UnaryOp):
            if expr.op == "-" and self.expr_contains_null(expr.operand):
                raise ValueError(f"Cannot apply unary '-' to null in function {self.symbol.name}")
            if expr.op == "-":
                if isinstance(expr.operand, Number):
                    text = expr.operand.text
                    if "." in text:
                        self.asm.emit(f"Push((float) -{text})")
                    else:
                        self.asm.emit(f"Push((int) -{text})")
                    self.temp_depth += 1
                    return self.infer_expr_type(expr)
                self.compile_expr(expr.operand)
                top_ref = "Stack[-1]"
                self.asm.emit(f"{top_ref} = -{top_ref}; Pop(0);")
                return self.infer_expr_type(expr)
            if expr.op in {"not", "!"}:
                direct_location = self.try_direct_location(expr.operand)
                if direct_location is not None:
                    direct_ref = self.ref_for_location(direct_location)
                    if direct_location.kind != "global":
                        self.asm.emit(f"Pop(0); Push((bool) {direct_ref} == 0)")
                        self.temp_depth += 1
                        return "bool"
                self.compile_expr(expr.operand)
                self.asm.emit("Pop(1); Push((bool) Stack[-1] == 0)")
                return "bool"
            raise ValueError(f"Unsupported unary operator: {expr.op}")

        if isinstance(expr, BinaryOp):
            if expr.op in {"&&", "||"}:
                return self.compile_logical_expr(expr)
            if expr.op == "|":
                return self.compile_vector_dot_expr(expr)
            if expr.op == "^":
                return self.compile_vector_cross_expr(expr)
            if expr.op in {"==", "!="} and (self.expr_is_definitely_null(expr.left) or self.expr_is_definitely_null(expr.right)):
                if isinstance(expr.left, NullLit) and not isinstance(expr.right, NullLit):
                    non_null_side = expr.right
                elif isinstance(expr.right, NullLit) and not isinstance(expr.left, NullLit):
                    non_null_side = expr.left
                elif self.expr_is_definitely_null(expr.left) and not self.expr_is_definitely_null(expr.right):
                    non_null_side = expr.right
                else:
                    non_null_side = expr.left
                if self.infer_expr_type(non_null_side) != "object":
                    raise ValueError(
                        f"Cannot compare null with non-object type '{self.infer_expr_type(non_null_side)}' in function {self.symbol.name}"
                    )
                direct_location = self.try_direct_location(non_null_side)
                if direct_location is not None:
                    direct_ref = self.ref_for_location(direct_location)
                    if self.is_regular_stack_ref(direct_ref):
                        if expr.op == "==":
                            self.asm.emit(f"Pop(0); PushNull((bool) {direct_ref} == 0)")
                        else:
                            self.asm.emit(f"Pop(0); Push(( {direct_ref} != 0 )")
                        self.temp_depth += 1
                        return "bool"
                self.compile_expr(non_null_side)
                if expr.op == "==":
                    self.asm.emit("Pop(1); PushNull((bool) Stack[-1] == 0)")
                else:
                    self.asm.emit("Pop(1); Push((bool) Stack[-1] != 0)")
                return "bool"
            if expr.op in {"+", "-", "*", "/", "^"} and (self.expr_contains_null(expr.left) or self.expr_contains_null(expr.right)):
                raise ValueError(f"Cannot use arithmetic operator '{expr.op}' with null in function {self.symbol.name}")
            if expr.op in {">", "<", ">=", "<="} and (self.expr_contains_null(expr.left) or self.expr_contains_null(expr.right)):
                raise ValueError(f"Cannot compare null with operator '{expr.op}' in function {self.symbol.name}")
            result_type = self.infer_expr_type(expr)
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
                "!=": "!=",
                ">": ">",
                "<": "<",
                ">=": ">=",
                "<=": "<=",
            }
            if left_location is not None and left_location.kind != "global":
                left_ref = self.ref_for_location_with_extra(left_location, 1)
                self.compile_expr(expr.right)
                if expr.op in arithmetic_ops:
                    self.asm.emit(f"Pop(1); Push({left_ref} {arithmetic_ops[expr.op]} Stack[-1]);")
                    return result_type
                if expr.op in compare_ops:
                    self.asm.emit(f"Pop(1); Push((bool) {left_ref} {compare_ops[expr.op]} Stack[-1])")
                    return result_type

            if right_location is not None and right_location.kind != "global":
                right_ref = self.ref_for_location_with_extra(right_location, 1)
                self.compile_expr(expr.left)
                if expr.op in arithmetic_ops:
                    self.asm.emit(f"Pop(1); Push(Stack[-1] {arithmetic_ops[expr.op]} {right_ref});")
                    return result_type
                if expr.op in compare_ops:
                    self.asm.emit(f"Pop(1); Push((bool) Stack[-1] {compare_ops[expr.op]} {right_ref})")
                    return result_type

            self.compile_expr(expr.left)
            self.compile_expr(expr.right)
            if expr.op in arithmetic_ops:
                self.asm.emit(f"Pop(2); Push(Stack[-2] {arithmetic_ops[expr.op]} Stack[-1]);")
                self.temp_depth -= 1
                return result_type
            if expr.op in compare_ops:
                self.asm.emit(f"Pop(2); Push((bool) Stack[-2] {compare_ops[expr.op]} Stack[-1])")
                self.temp_depth -= 1
                return result_type
            raise ValueError(f"Unsupported binary operator: {expr.op}")

        if isinstance(expr, RunCall):
            return self.emit_run_call(expr, expect_result=True)

        if isinstance(expr, Call):
            target = self.resolve_call_target(expr.callee)
            result_type = self.emit_call(target, expr.args, expect_result=True)
            self.forget_definitely_null_from_args(expr.args)
            return result_type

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

        if target.kind == "sqrt":
            if len(args) != 1:
                raise ValueError("sqrt() expects exactly 1 argument")
            arg_type = self.infer_expr_type(args[0])
            if arg_type not in {"int", "float"}:
                raise ValueError(f"sqrt() expects a numeric argument, got {arg_type} in function {self.symbol.name}")
            self.compile_expr(args[0])
            self.asm.emit("Pop(1); Push(Sqrt(Stack[-1]))")
            return "float"

        if target.kind == "native":
            supported_arities = get_native_function_arities(target.name)
            if supported_arities is None:
                raise ValueError(f"Unknown native function '{target.name}'")
            if len(args) not in supported_arities:
                expected = format_native_function_arities(supported_arities)
                raise ValueError(f"native.{target.name} expects {expected} args, got {len(args)}")
            if expect_result:
                raise ValueError(f"Native call {target.name} is not supported as an expression yet")
            arg_specs, push_count = self.compile_positional_arg_specs(args)
            arg_refs = self.resolve_positional_arg_refs(arg_specs, push_count)
            self.owner._intern_import(target.name, len(arg_refs))
            self.asm.emit(f"@ {target.name}({', '.join(arg_refs)})")
            self.asm.emit(f"Pop({push_count})")
            self.temp_depth -= push_count
            return "void"

        if target.kind == "object":
            if target.object_expr is not None and self.expr_is_definitely_null(target.object_expr):
                raise ValueError(f"NPE: attempted to call method '{target.name}' on null object in function {self.symbol.name}")
            if expect_result and target.name == "FuncExist":
                if target.object_expr is None:
                    raise ValueError("Missing object expression")
                if len(args) != 2:
                    raise ValueError("Object method FuncExist expects 2 args")
                arg_specs, push_count = self.compile_positional_arg_specs(args)
                obj_location = self.try_direct_location(target.object_expr)
                if obj_location is None:
                    raise ValueError("Object method FuncExist currently requires a named object variable")
                obj_ref = self.ref_for_location(obj_location)
                arg_refs = self.resolve_positional_arg_refs(arg_specs, push_count)
                self.asm.emit(f"Pop({push_count}); Push(IsFuncExist({obj_ref}, {arg_refs[0]}, {arg_refs[1]}))")
                self.temp_depth += 1 - push_count
                return "bool"
            if expect_result:
                raise ValueError(f"Object call {target.name} is not supported as an expression yet")
            if target.object_expr is None:
                raise ValueError("Missing object expression")
            obj_location = self.try_direct_location(target.object_expr)
            push_count = 0
            object_push_order: Optional[int] = None
            if obj_location is not None:
                if obj_location.kind in {"task", "module"}:
                    obj_var = obj_location.index
                    is_task_object = True
                elif obj_location.kind == "global":
                    self.push_var(obj_location)
                    push_count += 1
                    object_push_order = push_count
                    obj_var = None
                    is_task_object = False
                else:
                    obj_var = None
                    is_task_object = False
            else:
                self.compile_expr(target.object_expr)
                push_count += 1
                object_push_order = push_count
                obj_var = None
                is_task_object = False
            arg_specs, arg_push_count = self.compile_positional_arg_specs(args, start_push_order=push_count)
            push_count = arg_push_count
            arg_refs = self.resolve_positional_arg_refs(arg_specs, push_count)
            if object_push_order is not None:
                obj_var = push_count - object_push_order + 1
            elif obj_location is not None and not is_task_object:
                obj_ref = self.ref_for_location(obj_location)
                obj_var = self._var_number_from_ref(obj_ref)
            if obj_var is None:
                raise ValueError("Object method calls currently require stack-addressable objects")
            self.owner._intern_string("A", target.name)
            obj_op = "@@@" if is_task_object else "@@"
            self.asm.emit(f"{obj_op} {target.name}({', '.join(arg_refs)}); Obj={obj_var}")
            self.asm.emit("Pop(0)")
            if push_count:
                self.asm.emit(f"Pop({push_count})")
                self.temp_depth -= push_count
            return "void"

        if target.kind == "global":
            return self.emit_global_call(target, args, expect_result)

        return self.emit_internal_call(target, args, expect_result)

    def emit_run_call(self, expr: RunCall, expect_result: bool) -> str:
        runtime, target = self.owner.build_run_call_target(expr.task_name)

        if target.label is None:
            raise ValueError(f"Run target {target.name} has no label")
        if len(expr.args) != len(target.params):
            raise ValueError(f"{target.name} expects {len(target.params)} args, got {len(expr.args)}")

        slot_types: list[str] = []
        if target.return_type != "void":
            slot_types.append(target.return_type)
        slot_types.extend(param_type for _, param_type in target.params)
        canonical_slot_types = [self.owner._canonical_type_name(type_name) for type_name in slot_types]
        used_scope_marker = False

        if slot_types:
            self.asm.emit(f"PushEmpty({', '.join(canonical_slot_types)})")
            self.temp_depth += len(slot_types)
        elif not expr.args:
            self.asm.emit("PushEmpty()")
            self.temp_depth += 1
            used_scope_marker = True

        for arg_index, arg_expr in enumerate(expr.args):
            target_offset = len(target.params) - arg_index
            target_ref = f"Stack[-{target_offset}]"
            target_type = target.params[arg_index][1]
            self.ensure_null_assignment_allowed(target_type, arg_expr, context=f"argument {arg_index + 1} of {target.name}")
            direct_literal = self.try_render_inline_value(arg_expr, preferred_type=target_type)
            if direct_literal is not None:
                self.asm.emit(f"{target_ref} = {direct_literal}")
                continue

            direct_location = self.try_direct_location(arg_expr)
            if direct_location is not None:
                direct_ref = self.ref_for_location(direct_location)
                self.emit_move(target_ref, direct_ref)
                continue

            self.compile_expr(arg_expr)
            value_target_ref = f"Stack[-{target_offset + 1}]"
            self.emit_move(value_target_ref, "Stack[-1]")
            self.asm.emit("Pop(1)")
            self.temp_depth -= 1

        task_param_count = len(target.params) + (1 if target.return_type != "void" else 0)
        task_var_count = len(runtime.var_slots)
        self.asm.emit(f"Push(-{task_param_count}, {task_var_count}); TaskCall({runtime.task_id})")
        self.asm.emit(f"Call2 {{{target.label}}}")
        self.asm.emit(f"Pop(-{task_param_count}, {task_var_count}); TaskReturn")

        if target.return_type == "void":
            cleanup_depth = len(target.params) + (1 if used_scope_marker else 0)
            if target.params or used_scope_marker:
                self.asm.emit(f"Pop({len(target.params)})")
            self.temp_depth -= cleanup_depth
            return "void"

        if expect_result:
            if len(target.params) == 0:
                self.asm.emit("Pop(0)")
            if target.params:
                self.asm.emit(f"Pop({len(target.params)})")
                self.temp_depth -= len(target.params)
            return target.return_type

        total_pop = len(target.params) + 1
        self.asm.emit(f"Pop({total_pop})")
        self.temp_depth -= total_pop
        return target.return_type

    def emit_global_call(self, target: CallTarget, args: list[Expr], expect_result: bool) -> str:
        internal_target = CallTarget("internal", target.name, target.label, target.params, target.return_type)
        if self.owner.active_task_location is None or self.owner.global_prev_task_location is None:
            return self.emit_internal_call(internal_target, args, expect_result)

        main_task_id = self.owner.main_task_runtime.task_id

        self.emit_copy_location(self.owner.global_prev_task_location, self.owner.active_task_location)
        self.emit_store_inline(self.owner.active_task_location, f"(int) {main_task_id}")
        result_type = self.emit_internal_call(internal_target, args, expect_result)

        restore_done = self.owner._new_label("global_restore_done")
        self.push_var(self.owner.active_task_location)
        self.asm.emit(f"Push((int) {main_task_id})")
        self.temp_depth += 1
        self.asm.emit("Pop(2); Push((bool) Stack[-2] == Stack[-1])")
        self.temp_depth -= 1
        self.asm.emit(f"IF (Stack[-1] == 0) GOTO {{{restore_done}}}; Pop(1)")
        self.temp_depth -= 1
        self.emit_copy_location(self.owner.active_task_location, self.owner.global_prev_task_location)
        self.asm.mark(restore_done)
        return result_type

    def emit_internal_call(self, target: CallTarget, args: list[Expr], expect_result: bool) -> str:
        if target.label is None:
            raise ValueError(f"Internal call target {target.name} has no label")

        if len(args) != len(target.params):
            raise ValueError(f"{target.name} expects {len(target.params)} args, got {len(args)}")

        slot_types: list[str] = []
        if target.return_type != "void":
            slot_types.append(target.return_type)
        slot_types.extend(param_type for _, param_type in target.params)
        canonical_slot_types = [self.owner._canonical_type_name(type_name) for type_name in slot_types]

        arg_pop = len(target.params)
        used_scope_marker = False
        if slot_types:
            self.asm.emit(f"PushEmpty({', '.join(canonical_slot_types)})")
            self.temp_depth += len(slot_types)
        elif not args:
            self.asm.emit("PushEmpty()")
            self.temp_depth += 1
            used_scope_marker = True

        for arg_index, arg_expr in enumerate(args):
            target_offset = len(target.params) - arg_index
            target_ref = f"Stack[-{target_offset}]"
            target_type = target.params[arg_index][1]
            self.ensure_null_assignment_allowed(target_type, arg_expr, context=f"argument {arg_index + 1} of {target.name}")
            direct_literal = self.try_render_inline_value(arg_expr, preferred_type=target_type)
            if direct_literal is not None:
                self.asm.emit(f"{target_ref} = {direct_literal}")
                continue

            direct_location = self.try_direct_location(arg_expr)
            if direct_location is not None:
                direct_ref = self.ref_for_location(direct_location)
                self.emit_move(target_ref, direct_ref)
                continue

            self.compile_expr(arg_expr)
            value_target_ref = f"Stack[-{target_offset + 1}]"
            self.emit_move(value_target_ref, "Stack[-1]")
            self.asm.emit("Pop(1)")
            self.temp_depth -= 1

        self.asm.emit(f"Call2 {{{target.label}}}")
        if target.return_type == "void":
            cleanup_depth = arg_pop + (1 if used_scope_marker else 0)
            total_pop = arg_pop
            if total_pop:
                self.asm.emit(f"Pop({total_pop})")
            self.temp_depth -= cleanup_depth
            return "void"

        if expect_result:
            if arg_pop == 0:
                self.asm.emit("Pop(0)")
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

    def compile_positional_arg_specs(
        self,
        args: list[Expr],
        start_push_order: int = 0,
    ) -> tuple[list[tuple[str, Optional[Expr], int]], int]:
        specs: list[tuple[str, Optional[Expr], int]] = []
        push_order = start_push_order
        for arg in args:
            if self.try_direct_location(arg) is not None:
                specs.append(("direct", arg, 0))
                continue
            self.compile_expr(arg)
            push_order += 1
            specs.append(("pushed", None, push_order))
        return specs, push_order

    def resolve_positional_arg_refs(
        self,
        specs: list[tuple[str, Optional[Expr], int]],
        total_push_count: int,
    ) -> list[str]:
        refs: list[str] = []
        for kind, expr, push_order in specs:
            if kind == "direct":
                if expr is None:
                    raise ValueError("Missing direct argument expression")
                direct = self.try_direct_ref(expr)
                if direct is None:
                    raise ValueError("Direct argument reference became unavailable")
                refs.append(direct[0])
                continue
            refs.append(f"Stack[-{total_push_count - push_order + 1}]")
        return refs

    def try_direct_ref(self, expr: Expr) -> Optional[tuple[str, str]]:
        location = self.try_direct_location(expr)
        if location is not None:
            return self.ref_for_location(location), location.type_name
        return None

    def try_direct_location(self, expr: Expr) -> Optional[VarLocation]:
        if isinstance(expr, Name):
            return self.try_resolve_name(expr.value)
        if isinstance(expr, Attribute):
            return self.try_resolve_qualified_module_var(expr)
        return None

    def try_emit_direct_assignment(self, location: VarLocation, expr: Expr) -> bool:
        inline_value = self.try_render_inline_value(expr, preferred_type=location.type_name)
        if inline_value is not None:
            self.emit_store_inline(location, inline_value)
            return True

        if location.kind == "global":
            return False

        target_ref = self.ref_for_location(location)

        if isinstance(expr, BinaryOp) and expr.op in {"+", "-", "*", "/", "|", "==", "!=", ">", "<", ">=", "<="}:
            self.infer_expr_type(expr)
            left_location = self.try_direct_location(expr.left)
            right_location = self.try_direct_location(expr.right)
            if left_location is not None and right_location is not None:
                if left_location.kind == "global" or right_location.kind == "global":
                    return False
                left_ref = self.ref_for_location(left_location)
                right_ref = self.ref_for_location(right_location)
                if expr.op in {"==", "!=", ">", "<", ">=", "<="}:
                    self.asm.emit(f"{target_ref} = (bool) {left_ref} {expr.op} {right_ref}; Pop(0);")
                else:
                    self.asm.emit(f"{target_ref} = {left_ref} {expr.op} {right_ref}; Pop(0);")
                return True

        return False

    def try_render_inline_value(self, expr: Expr, preferred_type: Optional[str] = None) -> Optional[str]:
        const_value = self.try_resolve_const_expr(expr)
        if const_value is not None:
            return self.render_const_inline(const_value, preferred_type)
        if isinstance(expr, Number):
            if preferred_type == "float":
                return f"(float) {expr.text}"
            if "." in expr.text:
                return f"(float) {expr.text}"
            return f"(int) {expr.text}"
        if isinstance(expr, UnaryOp) and expr.op == "-" and isinstance(expr.operand, Number):
            if preferred_type == "float" or "." in expr.operand.text:
                return f"(float) -{expr.operand.text}"
            return f"(int) -{expr.operand.text}"
        if isinstance(expr, StringLit):
            self.owner._intern_string("W", expr.value)
            return f'"{expr.value}"'
        if isinstance(expr, BoolLit):
            return f"(bool) {1 if expr.value else 0}"
        if isinstance(expr, NullLit):
            if preferred_type == "object":
                return "0"
            return "(int) 0"
        if isinstance(expr, VectorLit):
            return f"CVector({self._format_vector_component(expr.x)}, {self._format_vector_component(expr.y)}, {self._format_vector_component(expr.z)})"
        return None

    def try_resolve_name(self, name: str) -> Optional[VarLocation]:
        for scope in reversed(self.local_scope_stack):
            if name in scope:
                return scope[name]
        if name in self.param_map:
            return self.param_map[name]
        if name in self.module_var_map:
            return self.module_var_map[name]
        if name in self.task_var_map:
            return self.task_var_map[name]
        return None

    def resolve_name(self, name: str) -> VarLocation:
        location = self.try_resolve_name(name)
        if location is not None:
            return location
        raise ValueError(f"Unknown variable '{name}' in function {self.symbol.name}")

    def resolve_assignment_target(self, target: Expr) -> VarLocation:
        if isinstance(target, Name):
            location = self.try_resolve_name(target.value)
            if location is not None:
                return location
            if self.try_resolve_const_expr(target) is not None:
                raise ValueError(f"Cannot assign to const '{target.value}' in function {self.symbol.name}")
            raise ValueError(f"Unknown variable '{target.value}' in function {self.symbol.name}")

        if isinstance(target, Attribute):
            vector_component = self.try_resolve_vector_component_target(target)
            if vector_component is not None:
                return vector_component[0]
            qualified_module_var = self.try_resolve_qualified_module_var(target)
            if qualified_module_var is not None:
                return qualified_module_var
            if self.try_resolve_const_expr(target) is not None:
                if isinstance(target.base, Name):
                    const_name = f"{target.base.value}.{target.name}"
                else:
                    const_name = target.name
                raise ValueError(f"Cannot assign to const '{const_name}' in function {self.symbol.name}")

        raise ValueError(f"Unsupported assignment target: {target!r}")

    def try_resolve_vector_component_target(self, expr: Expr) -> Optional[tuple[VarLocation, int]]:
        if not isinstance(expr, Attribute):
            return None
        location = self.try_direct_location(expr.base)
        if location is None:
            return None
        if location.type_name != "cvector":
            return None
        component_index = self._vector_component_index(expr.name)
        if component_index is None:
            return None
        return location, component_index

    def try_resolve_qualified_module_var(self, expr: Expr) -> Optional[VarLocation]:
        if not isinstance(expr, Attribute) or not isinstance(expr.base, Name):
            return None
        module_vars = self.module_qualified_var_maps.get(expr.base.value)
        if module_vars is None:
            return None
        return module_vars.get(expr.name)

    def try_resolve_const_expr(self, expr: Expr) -> Optional[ConstValue]:
        if isinstance(expr, Name):
            const_value = self.scope_const_map.get(expr.value)
            if const_value is not None:
                return const_value
            return getattr(self.owner, "imported_const_values", {}).get(expr.value)
        if isinstance(expr, Attribute):
            base_const = self.try_resolve_const_expr(expr.base)
            if base_const is not None:
                component_index = self._vector_component_index(expr.name)
                if base_const.type_name == "cvector" and component_index is not None:
                    return ConstValue("float", base_const.value[component_index])
            if isinstance(expr.base, Name):
                module_consts = self.owner.module_const_values.get(expr.base.value)
                if module_consts is not None:
                    return module_consts.get(expr.name)
                task_consts = self.owner.named_task_const_values.get(expr.base.value)
                if task_consts is not None:
                    return task_consts.get(expr.name)
        return None

    def push_const_value(self, const_value: ConstValue) -> None:
        if const_value.type_name == "object" and const_value.value is None:
            self.asm.emit("PushEmpty(object)")
            self.temp_depth += 1
            return
        inline_value = self.render_const_inline(const_value, preferred_type=const_value.type_name)
        if inline_value is None:
            raise ValueError(f"Unable to render const value {const_value!r}")
        self.asm.emit(f"Push({inline_value})")
        self.temp_depth += 1

    def render_const_inline(self, const_value: ConstValue, preferred_type: Optional[str] = None) -> Optional[str]:
        if const_value.type_name == "string":
            self.owner._intern_string("W", str(const_value.value))
            return f'"{const_value.value}"'
        if const_value.type_name == "bool":
            return f"(bool) {1 if const_value.value else 0}"
        if const_value.type_name == "float":
            return f"(float) {const_value.value}"
        if const_value.type_name == "int":
            if preferred_type == "float":
                return f"(float) {const_value.value}"
            return f"(int) {const_value.value}"
        if const_value.type_name == "object" and const_value.value is None:
            return "(int) 0"
        if const_value.type_name == "cvector":
            x, y, z = const_value.value
            return f"CVector({self._format_vector_component(x)}, {self._format_vector_component(y)}, {self._format_vector_component(z)})"
        return None

    def _vector_component_index(self, name: str) -> Optional[int]:
        if name == "x":
            return 0
        if name == "y":
            return 1
        if name == "z":
            return 2
        return None

    def _format_vector_component(self, value: float) -> str:
        if float(value).is_integer():
            return str(int(value))
        return format(value, ".15g")

    def ref_for_location(self, location: VarLocation) -> str:
        return self.ref_for_location_with_extra(location, 0)

    def ref_for_location_with_extra(self, location: VarLocation, extra_temps: int) -> str:
        if location.kind in {"task", "module"}:
            return f"Stack[{location.index} + Tasks[-1].StackPointer]"
        if location.kind == "global":
            return f"GlobalVars[{location.index}]"

        if location.kind == "param":
            base_index = (1 if self.has_return_slot else 0) + location.index
            return self.ref_for_frame_index(base_index, extra_temps)

        if location.kind == "local":
            base_index = (1 if self.has_return_slot else 0) + len(self.symbol.params) + location.index
            return self.ref_for_frame_index(base_index, extra_temps)

        raise ValueError(f"Unsupported location kind: {location.kind}")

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
        if location.kind in {"task", "module"}:
            self.asm.emit(f"Push( Stack[{location.index} + Tasks[-1].StackPointer] )")
        elif location.kind == "global":
            self.asm.emit(f"Push(GlobalVars[{location.index}])")
        else:
            self.asm.emit(f"Push( {self.ref_for_location(location)} )")
        self.temp_depth += 1

    def emit_store_inline(self, location: VarLocation, inline_value: str) -> None:
        if location.kind == "global":
            self.asm.emit(f"Push({inline_value})")
            self.temp_depth += 1
            self.asm.emit(f"GlobalVars[{location.index}] = Stack[-1]; Pop(1)")
            self.temp_depth -= 1
            return
        self.asm.emit(f"{self.ref_for_location(location)} = {inline_value}")

    def emit_store_from_stack_top(self, location: VarLocation, pop_count: int) -> None:
        if location.kind == "global":
            self.asm.emit(f"GlobalVars[{location.index}] = Stack[-1]; Pop({pop_count})")
            self.temp_depth -= pop_count
            return
        # temp_depth already includes the source value currently sitting at the
        # top of the stack, so regular local/param refs must be resolved in the
        # current stack state. Adding another synthetic temp here shifts the
        # target by one slot and can store into the wrong local.
        target_ref = self.ref_for_location(location)
        self.emit_move(target_ref, "Stack[-1]")
        if pop_count:
            self.asm.emit(f"Pop({pop_count})")
            self.temp_depth -= pop_count

    def emit_copy_location(self, dest: VarLocation, src: VarLocation) -> None:
        self.push_var(src)
        self.emit_store_from_stack_top(dest, pop_count=1)

    def resolve_call_target(self, callee: Expr) -> CallTarget:
        if isinstance(callee, Name):
            if callee.value == "index":
                return CallTarget("index", callee.value, None, (), "float")
            if callee.value == "sqrt":
                return CallTarget("sqrt", callee.value, None, (("value", "float"),), "float")

            task_symbol = self.method_symbols.get(callee.value)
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
                base_symbol = self.super_symbols.get(callee.name)
                if base_symbol is None:
                    raise ValueError(f"Unknown super method {callee.name}")
                return CallTarget("internal", callee.name, base_symbol.label, base_symbol.params, base_symbol.return_type)

            if isinstance(callee.base, Name) and callee.base.value == "global":
                global_symbol = self.global_symbols.get(callee.name)
                if global_symbol is None:
                    raise ValueError(f"Unknown global method {callee.name}")
                return CallTarget(
                    "global",
                    callee.name,
                    global_symbol.label,
                    global_symbol.params,
                    global_symbol.return_type,
                )

            if isinstance(callee.base, Name):
                module = self.owner.imported_modules.get(callee.base.value)
                if module is not None:
                    for fn in module.functions:
                        if fn.name == callee.name:
                            return CallTarget(
                                "internal",
                                callee.name,
                                f"module_{fn.name}",
                                tuple((param.name, param.type_name) for param in fn.params),
                                fn.return_type,
                            )

            return CallTarget("object", callee.name, None, (), "void", object_expr=callee.base)

        raise ValueError(f"Unsupported callee: {callee!r}")

    def infer_expr_type(self, expr: Expr) -> str:
        if isinstance(expr, Name):
            location = self.try_resolve_name(expr.value)
            if location is not None:
                return location.type_name
            const_value = self.try_resolve_const_expr(expr)
            if const_value is not None:
                return const_value.type_name
            raise ValueError(f"Unknown variable '{expr.value}' in function {self.symbol.name}")
        if isinstance(expr, Number):
            return "float" if "." in expr.text else "int"
        if isinstance(expr, StringLit):
            return "string"
        if isinstance(expr, BoolLit):
            return "bool"
        if isinstance(expr, VectorLit):
            return "cvector"
        if isinstance(expr, Attribute):
            const_value = self.try_resolve_const_expr(expr)
            if const_value is not None:
                return const_value.type_name
            qualified_module_var = self.try_resolve_qualified_module_var(expr)
            if qualified_module_var is not None:
                return qualified_module_var.type_name
            vector_component = self.try_resolve_vector_component_target(expr)
            if vector_component is not None:
                return "float"
            raise ValueError(f"Unable to infer expression type for {expr!r}")
        if isinstance(expr, UnaryOp):
            if expr.op in {"not", "!"}:
                return "bool"
            return self.infer_expr_type(expr.operand)
        if isinstance(expr, BinaryOp):
            if expr.op == "|":
                return "float"
            if expr.op == "^":
                left_type = self.infer_expr_type(expr.left)
                right_type = self.infer_expr_type(expr.right)
                if left_type == "cvector" and right_type == "cvector":
                    return "cvector"
                raise ValueError(
                    f"Unsupported vector arithmetic '{left_type} {expr.op} {right_type}' in function {self.symbol.name}; "
                    "supported forms are Vector ^ Vector for cross product"
                )
            if expr.op in {"&&", "||", "==", "!=", ">", "<", ">=", "<="}:
                return "bool"
            left_type = self.infer_expr_type(expr.left)
            right_type = self.infer_expr_type(expr.right)
            if left_type == "cvector" or right_type == "cvector":
                if expr.op in {"+", "-"} and left_type == "cvector" and right_type == "cvector":
                    return "cvector"
                if expr.op in {"*", "/"} and left_type == "cvector" and right_type in {"bool", "int", "float"}:
                    return "cvector"
                raise ValueError(
                    f"Unsupported vector arithmetic '{left_type} {expr.op} {right_type}' in function {self.symbol.name}; "
                    "supported forms are Vector + Vector, Vector - Vector, Vector * scalar, Vector / scalar"
                )
            if "float" in (left_type, right_type):
                return "float"
            return left_type
        if isinstance(expr, NullLit):
            return "object"
        if isinstance(expr, Call):
            target = self.resolve_call_target(expr.callee)
            return target.return_type
        if isinstance(expr, RunCall):
            _, target = self.owner.build_run_call_target(expr.task_name)
            return target.return_type
        raise ValueError(f"Unable to infer expression type for {expr!r}")

    def compile_vector_dot_expr(self, expr: BinaryOp) -> str:
        left_type = self.infer_expr_type(expr.left)
        right_type = self.infer_expr_type(expr.right)
        if left_type != "cvector" or right_type != "cvector":
            raise ValueError(f"Operator '|' expects Vector operands in function {self.symbol.name}")

        left_location = self.try_direct_location(expr.left)
        right_location = self.try_direct_location(expr.right)
        if left_location is not None and left_location.kind != "global":
            left_ref = self.ref_for_location_with_extra(left_location, 1)
            self.compile_expr(expr.right)
            self.asm.emit(f"Pop(1); Push({left_ref} | Stack[-1]);")
            return "float"

        if right_location is not None and right_location.kind != "global":
            right_ref = self.ref_for_location_with_extra(right_location, 1)
            self.compile_expr(expr.left)
            self.asm.emit(f"Pop(1); Push(Stack[-1] | {right_ref});")
            return "float"

        self.compile_expr(expr.left)
        self.compile_expr(expr.right)
        self.asm.emit("Pop(2); Push(Stack[-2] | Stack[-1]);")
        self.temp_depth -= 1
        return "float"

    def compile_vector_cross_expr(self, expr: BinaryOp) -> str:
        left_type = self.infer_expr_type(expr.left)
        right_type = self.infer_expr_type(expr.right)
        if left_type != "cvector" or right_type != "cvector":
            raise ValueError(f"Operator '^' expects Vector operands in function {self.symbol.name}")

        left_location = self.try_direct_location(expr.left)
        right_location = self.try_direct_location(expr.right)
        if left_location is not None and left_location.kind != "global":
            left_ref = self.ref_for_location_with_extra(left_location, 1)
            self.compile_expr(expr.right)
            self.asm.emit(f"Pop(1); Push({left_ref} ^ Stack[-1]);")
            return "cvector"

        if right_location is not None and right_location.kind != "global":
            right_ref = self.ref_for_location_with_extra(right_location, 1)
            self.compile_expr(expr.left)
            self.asm.emit(f"Pop(1); Push(Stack[-1] ^ {right_ref});")
            return "cvector"

        self.compile_expr(expr.left)
        self.compile_expr(expr.right)
        self.asm.emit("Pop(2); Push(Stack[-2] ^ Stack[-1]);")
        self.temp_depth -= 1
        return "cvector"

    def compile_logical_expr(self, expr: BinaryOp) -> str:
        end_label = self.owner._new_label("logic_end")

        if expr.op == "&&":
            self.asm.emit("PushEmpty(bool)")
            self.temp_depth += 1
            self.asm.emit("Stack[-1] = (bool) 0")
            self.compile_expr(expr.left)
            self.asm.emit(f"IF (Stack[-1] == 0) GOTO {{{end_label}}}; Pop(1)")
            self.temp_depth -= 1
            self._with_non_null_refinement(expr.left, expr.op, lambda: self.compile_expr(expr.right))
            self.asm.emit(f"IF (Stack[-1] == 0) GOTO {{{end_label}}}; Pop(1)")
            self.temp_depth -= 1
            self.asm.emit("Stack[-1] = (bool) 1")
            self.asm.mark(end_label)
            return "bool"

        if expr.op == "||":
            eval_right_label = self.owner._new_label("logic_eval_right")
            self.asm.emit("PushEmpty(bool)")
            self.temp_depth += 1
            self.asm.emit("Stack[-1] = (bool) 0")
            self.compile_expr(expr.left)
            self.asm.emit(f"IF (Stack[-1] == 0) GOTO {{{eval_right_label}}}; Pop(1)")
            self.temp_depth -= 1
            self.asm.emit("Stack[-1] = (bool) 1")
            self.asm.emit(f"GOTO {{{end_label}}}")
            self.asm.mark(eval_right_label)
            self._with_non_null_refinement(expr.left, expr.op, lambda: self.compile_expr(expr.right))
            self.asm.emit(f"IF (Stack[-1] == 0) GOTO {{{end_label}}}; Pop(1)")
            self.temp_depth -= 1
            self.asm.emit("Stack[-1] = (bool) 1")
            self.asm.mark(end_label)
            return "bool"

        raise ValueError(f"Unsupported logical operator: {expr.op}")

    def _collect_locals(self, body: list[Stmt]) -> list[tuple[object, str, str]]:
        out: list[tuple[object, str, str]] = []

        def walk(stmts: list[Stmt], visible_types: dict[str, str]) -> None:
            for stmt in stmts:
                if isinstance(stmt, LocalDecl):
                    canonical = self.owner._canonical_type_name(stmt.type_name)
                    out.append((id(stmt), stmt.name, canonical))
                    visible_types[stmt.name] = canonical
                    continue
                if isinstance(stmt, IfStmt):
                    walk(stmt.then_body, dict(visible_types))
                    walk(stmt.else_body, dict(visible_types))
                    continue
                if isinstance(stmt, WhileStmt):
                    walk(stmt.body, dict(visible_types))
                    continue
                if isinstance(stmt, ForStmt):
                    loop_type = self._infer_for_loop_type(stmt, visible_types)
                    out.append((id(stmt), stmt.var_name, loop_type))
                    out.append((self._for_limit_slot_key(stmt), f"{stmt.var_name}__limit", loop_type))
                    out.append((self._for_step_slot_key(stmt), f"{stmt.var_name}__step", loop_type))
                    loop_scope = dict(visible_types)
                    loop_scope[stmt.var_name] = loop_type
                    walk(stmt.body, loop_scope)

        walk(body, {})
        return out

    def _infer_for_loop_type(self, stmt: ForStmt, visible_types: dict[str, str]) -> str:
        expr_types = [
            self._infer_static_expr_type(stmt.start, visible_types),
            self._infer_static_expr_type(stmt.stop, visible_types),
        ]
        if stmt.step is not None:
            expr_types.append(self._infer_static_expr_type(stmt.step, visible_types))
        if any(type_name not in {"int", "float"} for type_name in expr_types):
            raise ValueError(
                f"for loop variable '{stmt.var_name}' expects numeric bounds and step in function {self.symbol.name}"
            )
        return "float" if "float" in expr_types else "int"

    def _infer_static_expr_type(self, expr: Expr, visible_types: dict[str, str]) -> str:
        if isinstance(expr, Name):
            local_type = visible_types.get(expr.value)
            if local_type is not None:
                return local_type
            location = self.param_map.get(expr.value) or self.module_var_map.get(expr.value) or self.task_var_map.get(expr.value)
            if location is not None:
                return location.type_name
            const_value = self.try_resolve_const_expr(expr)
            if const_value is not None:
                return const_value.type_name
            raise ValueError(f"Unknown variable '{expr.value}' in function {self.symbol.name}")
        if isinstance(expr, Number):
            return "float" if "." in expr.text else "int"
        if isinstance(expr, VectorLit):
            return "cvector"
        if isinstance(expr, UnaryOp):
            if expr.op in {"not", "!"}:
                return "bool"
            return self._infer_static_expr_type(expr.operand, visible_types)
        if isinstance(expr, BinaryOp):
            if expr.op == "|":
                return "float"
            if expr.op == "^":
                left_type = self._infer_static_expr_type(expr.left, visible_types)
                right_type = self._infer_static_expr_type(expr.right, visible_types)
                if left_type == "cvector" and right_type == "cvector":
                    return "cvector"
                raise ValueError(
                    f"Unsupported vector arithmetic '{left_type} {expr.op} {right_type}' in function {self.symbol.name}; "
                    "supported forms are Vector ^ Vector for cross product"
                )
            if expr.op in {"&&", "||", "==", "!=", ">", "<", ">=", "<="}:
                return "bool"
            left_type = self._infer_static_expr_type(expr.left, visible_types)
            right_type = self._infer_static_expr_type(expr.right, visible_types)
            if left_type == "cvector" or right_type == "cvector":
                if expr.op in {"+", "-"} and left_type == "cvector" and right_type == "cvector":
                    return "cvector"
                if expr.op in {"*", "/"} and left_type == "cvector" and right_type in {"bool", "int", "float"}:
                    return "cvector"
                raise ValueError(
                    f"Unsupported vector arithmetic '{left_type} {expr.op} {right_type}' in function {self.symbol.name}; "
                    "supported forms are Vector + Vector, Vector - Vector, Vector * scalar, Vector / scalar"
                )
            return "float" if "float" in {left_type, right_type} else left_type
        if isinstance(expr, BoolLit):
            return "bool"
        if isinstance(expr, StringLit):
            return "string"
        if isinstance(expr, NullLit):
            return "object"
        if isinstance(expr, Attribute):
            const_value = self.try_resolve_const_expr(expr)
            if const_value is not None:
                return const_value.type_name
            qualified_module_var = self.try_resolve_qualified_module_var(expr)
            if qualified_module_var is not None:
                return qualified_module_var.type_name
            base_type = self._infer_static_expr_type(expr.base, visible_types)
            if base_type == "cvector" and self._vector_component_index(expr.name) is not None:
                return "float"
        if isinstance(expr, Call):
            target = self.resolve_call_target(expr.callee)
            return target.return_type
        if isinstance(expr, RunCall):
            _, target = self.owner.build_run_call_target(expr.task_name)
            return target.return_type
        raise ValueError(f"Unable to infer type for for-loop expression {expr!r} in function {self.symbol.name}")

    def _for_limit_slot_key(self, stmt: ForStmt) -> tuple[str, int]:
        return ("for_limit", id(stmt))

    def _for_step_slot_key(self, stmt: ForStmt) -> tuple[str, int]:
        return ("for_step", id(stmt))

    def try_eval_numeric_const_expr(self, expr: Expr) -> Optional[float]:
        const_value = self.try_resolve_const_expr(expr)
        if const_value is not None and const_value.type_name in {"int", "float"}:
            return float(const_value.value)
        if isinstance(expr, Number):
            return float(expr.text)
        if isinstance(expr, UnaryOp) and expr.op == "-":
            operand_value = self.try_eval_numeric_const_expr(expr.operand)
            if operand_value is not None:
                return -operand_value
        return None

    def bind_local(self, name: str, location: VarLocation) -> None:
        self.local_scope_stack[-1][name] = location
        self.local_scope_declared_locations[-1].add(location)

    def push_local_scope(self) -> None:
        self.local_scope_stack.append({})
        self.local_scope_declared_locations.append(set())

    def pop_local_scope(self) -> None:
        for location in self.local_scope_declared_locations.pop():
            self.definitely_null_locals.discard(location)
        self.local_scope_stack.pop()

    def _var_number_from_ref(self, ref_text: str) -> int:
        match = re.match(r"Stack\[-(\d+)\]$", ref_text)
        if not match:
            raise ValueError(f"Expected a stack reference, got {ref_text}")
        return int(match.group(1))

    def expr_is_definitely_null(self, expr: Expr) -> bool:
        if isinstance(expr, NullLit):
            return True
        if isinstance(expr, Name):
            location = self.try_resolve_name(expr.value)
            if location is not None and location.kind == "local":
                return location in self.definitely_null_locals
            const_value = self.try_resolve_const_expr(expr)
            return const_value is not None and const_value.type_name == "object" and const_value.value is None
        if isinstance(expr, Attribute):
            const_value = self.try_resolve_const_expr(expr)
            return const_value is not None and const_value.type_name == "object" and const_value.value is None
        return False

    def expr_contains_null(self, expr: Expr) -> bool:
        if self.expr_is_definitely_null(expr):
            return True
        if isinstance(expr, UnaryOp):
            return self.expr_contains_null(expr.operand)
        if isinstance(expr, BinaryOp):
            return self.expr_contains_null(expr.left) or self.expr_contains_null(expr.right)
        if isinstance(expr, Call):
            return self.expr_contains_null(expr.callee) or any(self.expr_contains_null(arg) for arg in expr.args)
        if isinstance(expr, RunCall):
            return any(self.expr_contains_null(arg) for arg in expr.args)
        if isinstance(expr, Attribute):
            return self.expr_contains_null(expr.base)
        return False

    def ensure_null_assignment_allowed(self, target_type: str, expr: Expr, context: str) -> None:
        if target_type != "object" and self.expr_is_definitely_null(expr):
            raise ValueError(f"Cannot assign null to {target_type} in {context} of function {self.symbol.name}")

    def _update_definitely_null_state_for_declaration(self, location: VarLocation, init: Optional[Expr]) -> None:
        if location.type_name != "object":
            self.definitely_null_locals.discard(location)
            return
        if init is None or self.expr_is_definitely_null(init):
            self.definitely_null_locals.add(location)
            return
        self.definitely_null_locals.discard(location)

    def _update_definitely_null_state_after_assignment(self, location: VarLocation, expr: Expr) -> None:
        if location.kind != "local" or location.type_name != "object":
            return
        if self.expr_is_definitely_null(expr):
            self.definitely_null_locals.add(location)
            return
        self.definitely_null_locals.discard(location)

    def describe_location(self, location: VarLocation) -> str:
        if location.kind == "local":
            for scope in reversed(self.local_scope_stack):
                for name, scope_location in scope.items():
                    if scope_location == location:
                        return name
        if location.kind == "param":
            for name, param_location in self.param_map.items():
                if param_location == location:
                    return name
        if location.kind == "task":
            for name, task_location in self.task_var_map.items():
                if task_location == location:
                    return name
        if location.kind in {"module", "global"}:
            for name, module_location in self.module_var_map.items():
                if module_location == location:
                    return name
        return f"{location.kind}[{location.index}]"

    def forget_definitely_null_from_args(self, args: list[Expr]) -> None:
        for arg in args:
            location = self.try_direct_location(arg)
            if location is None or location.kind != "local" or location.type_name != "object":
                continue
            self.definitely_null_locals.discard(location)

    def _with_non_null_refinement(self, left_expr: Expr, logical_op: str, compile_right: callable) -> None:
        refined_location = self._non_null_refinement_location(left_expr, logical_op)
        if refined_location is None:
            compile_right()
            return
        was_definitely_null = refined_location in self.definitely_null_locals
        self.definitely_null_locals.discard(refined_location)
        try:
            compile_right()
        finally:
            if was_definitely_null:
                self.definitely_null_locals.add(refined_location)

    def _non_null_refinement_location(self, left_expr: Expr, logical_op: str) -> Optional[VarLocation]:
        if not isinstance(left_expr, BinaryOp):
            return None

        expected_compare = "!=" if logical_op == "&&" else "=="
        if left_expr.op != expected_compare:
            return None

        if isinstance(left_expr.left, Name) and self.expr_is_definitely_null(left_expr.right):
            location = self.try_resolve_name(left_expr.left.value)
            if location is not None and location.kind == "local" and location.type_name == "object":
                return location

        if isinstance(left_expr.right, Name) and self.expr_is_definitely_null(left_expr.left):
            location = self.try_resolve_name(left_expr.right.value)
            if location is not None and location.kind == "local" and location.type_name == "object":
                return location

        return None
