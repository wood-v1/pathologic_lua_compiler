from __future__ import annotations

from pathlib import Path
from typing import Optional

try:
    from .dsl_ast import FunctionDef, ModuleDef, TaskDef
    from .dsl_parser import parse_program_text
except ImportError:
    from dsl_ast import FunctionDef, ModuleDef, TaskDef
    from dsl_parser import parse_program_text


def resolve_import_path(module_name: str, source_path: Path) -> Path:
    module_root = Path(__file__).resolve().parent / "modules"
    candidates = [
        source_path.parent / f"{module_name}.lua",
        module_root / f"{module_name}.lua",
    ]
    for candidate in candidates:
        if candidate.exists():
            return candidate.resolve()
    raise FileNotFoundError(f"Unable to resolve imported module '{module_name}' from {source_path}")


def gather_imported_functions(
    imports: list[str],
    source_path: Path,
    seen: Optional[set[Path]] = None,
) -> list[FunctionDef]:
    if seen is None:
        seen = set()

    out: list[FunctionDef] = []
    for module_name in imports:
        module_path = resolve_import_path(module_name, source_path)
        if module_path in seen:
            continue
        seen.add(module_path)
        module_program = parse_program_text(module_path.read_text(encoding="utf-8"))
        out.extend(gather_imported_functions(module_program.imports, module_path, seen))
        if module_program.module is not None:
            out.extend(module_program.module.functions)
    return out


def gather_imported_modules(
    imports: list[str],
    source_path: Path,
    seen: Optional[set[Path]] = None,
) -> dict[str, ModuleDef]:
    if seen is None:
        seen = set()

    out: dict[str, ModuleDef] = {}
    for module_name in imports:
        module_path = resolve_import_path(module_name, source_path)
        if module_path in seen:
            continue
        seen.add(module_path)
        module_program = parse_program_text(module_path.read_text(encoding="utf-8"))
        out.update(gather_imported_modules(module_program.imports, module_path, seen))
        if module_program.module is not None:
            out[module_program.module.name] = module_program.module
    return out


def gather_imported_tasks(
    imports: list[str],
    source_path: Path,
    seen: Optional[set[Path]] = None,
) -> dict[str, TaskDef]:
    if seen is None:
        seen = set()

    out: dict[str, TaskDef] = {}
    for module_name in imports:
        module_path = resolve_import_path(module_name, source_path)
        if module_path in seen:
            continue
        seen.add(module_path)
        module_program = parse_program_text(module_path.read_text(encoding="utf-8"))
        out.update(gather_imported_tasks(module_program.imports, module_path, seen))
        if module_program.reusable_task is not None:
            out[module_program.reusable_task.name] = module_program.reusable_task
    return out
