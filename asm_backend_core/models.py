from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from .dsl_runtime import Expr, Stmt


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
    global_vars: tuple[str, ...] = field(default_factory=tuple)
    root_events: tuple[TaskEvent, ...] = field(default_factory=tuple)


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


@dataclass(frozen=True)
class ConstValue:
    type_name: str
    value: object
