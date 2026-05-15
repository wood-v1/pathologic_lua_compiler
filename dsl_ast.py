from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


@dataclass
class Token:
    kind: str
    value: str
    line: int
    col: int


@dataclass
class Program:
    imports: list[str]
    task: Optional["TaskDef"]
    reusable_task: Optional["TaskDef"]
    module: Optional["ModuleDef"]


@dataclass
class ModuleDef:
    name: str
    vars: list["TaskVar"]
    consts: list["ConstDef"]
    functions: list["FunctionDef"]


@dataclass
class TaskVar:
    type_name: str
    name: str
    init: Optional["Expr"]


@dataclass
class ConstDef:
    name: str
    type_name: str
    value: "Expr"


@dataclass
class Param:
    name: str
    type_name: str


@dataclass
class TaskDef:
    name: str
    base_name: Optional[str]
    vars: list[TaskVar]
    consts: list[ConstDef]
    functions: list["FunctionDef"]


@dataclass
class FunctionDef:
    name: str
    params: list[Param]
    return_type: str
    body: list["Stmt"]


class Stmt:
    pass


@dataclass
class LocalDecl(Stmt):
    name: str
    type_name: str
    init: Optional["Expr"]


@dataclass
class Assign(Stmt):
    target: "Expr"
    value: "Expr"


@dataclass
class ForStmt(Stmt):
    var_name: str
    start: "Expr"
    stop: "Expr"
    step: Optional["Expr"]
    body: list["Stmt"]


@dataclass
class IfStmt(Stmt):
    cond: "Expr"
    then_body: list[Stmt]
    else_body: list[Stmt]


@dataclass
class WhileStmt(Stmt):
    cond: "Expr"
    body: list[Stmt]


@dataclass
class ReturnStmt(Stmt):
    value: Optional["Expr"]


@dataclass
class ContinueStmt(Stmt):
    pass


@dataclass
class BreakStmt(Stmt):
    pass


@dataclass
class EventToggleStmt(Stmt):
    enabled: bool
    event_name: str
    event_id: int


@dataclass
class ExprStmt(Stmt):
    expr: "Expr"


class Expr:
    pass


@dataclass
class Name(Expr):
    value: str


@dataclass
class Number(Expr):
    text: str


@dataclass
class StringLit(Expr):
    value: str


@dataclass
class BoolLit(Expr):
    value: bool


@dataclass
class NullLit(Expr):
    pass


@dataclass
class VectorLit(Expr):
    x: float
    y: float
    z: float


@dataclass
class UnaryOp(Expr):
    op: str
    operand: Expr


@dataclass
class BinaryOp(Expr):
    op: str
    left: Expr
    right: Expr


@dataclass
class Attribute(Expr):
    base: Expr
    name: str


@dataclass
class Call(Expr):
    callee: Expr
    args: list[Expr]


@dataclass
class RunCall(Expr):
    task_name: str
    args: list[Expr]
