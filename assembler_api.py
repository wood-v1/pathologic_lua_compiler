from __future__ import annotations

from dataclasses import dataclass
import importlib.util
import os
from pathlib import Path
from types import ModuleType
from typing import Callable, Optional


@dataclass(frozen=True)
class AssemblerApi:
    parse_asm: Callable[[str], object]
    assemble: Callable[..., bytes]


def discover_pathologic_re_root(cli_value: Optional[str]) -> Path:
    candidates: list[Path] = []
    if cli_value:
        candidates.append(Path(cli_value))

    env_value = os.environ.get("PATHOLOGIC_RE_ROOT")
    if env_value:
        candidates.append(Path(env_value))

    for parent in Path(__file__).resolve().parents:
        candidates.append(parent)

    for candidate in candidates:
        asm_path = candidate / "parser" / "asm.py"
        if asm_path.exists():
            return candidate.resolve()

    raise FileNotFoundError(
        "Unable to find pathologic_re. Pass --pathologic-re <path-to-pathologic_re> "
        "or set PATHOLOGIC_RE_ROOT."
    )


def load_module_from_file(module_name: str, file_path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(module_name, file_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Unable to load module from {file_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_assembler_api(pathologic_re_root: Path) -> AssemblerApi:
    asm_module = load_module_from_file(
        "pathologic_re_external_asm",
        pathologic_re_root / "parser" / "asm.py",
    )
    return AssemblerApi(parse_asm=asm_module.parse_asm, assemble=asm_module.assemble)
