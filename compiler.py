from __future__ import annotations

import argparse
from pathlib import Path
import sys
from typing import Optional

try:
    from .asm_backend import compile_program, render_asm
    from .assembler_api import AssemblerApi, discover_pathologic_re_root, load_assembler_api
    from .dsl_parser import parse_program_text
except ImportError:
    from asm_backend import compile_program, render_asm
    from assembler_api import AssemblerApi, discover_pathologic_re_root, load_assembler_api
    from dsl_parser import parse_program_text


def compile_lua_source(
    source: str,
    source_path: Path,
    out_dir: Path,
    assembler_api: AssemblerApi,
    task_runtime_mode: str = "simple",
) -> tuple[Path, Path]:
    program = parse_program_text(source)
    script, instructions, label_addr = compile_program(
        program,
        source_path.resolve(),
        task_runtime_mode=task_runtime_mode,
    )

    out_dir.mkdir(parents=True, exist_ok=True)
    asm_path = out_dir / f"{source_path.stem}.compiled.asm"
    bin_path = out_dir / f"{source_path.stem}.bin"

    asm_text = render_asm(script, instructions, label_addr)
    asm_path.write_text(asm_text, encoding="utf-8")
    bin_path.write_bytes(assembler_api.assemble(assembler_api.parse_asm(asm_text), is_alpha=False))
    return asm_path, bin_path


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Compile a narrow Pathologic Lua DSL directly to ASM and BIN")
    parser.add_argument("input", help="Input .lua DSL file")
    parser.add_argument("-o", "--output-dir", default=None, help="Output directory")
    parser.add_argument(
        "--task-runtime",
        choices=("simple", "multi"),
        default="simple",
        help=(
            "Task runtime model to target. "
            "'multi' is scaffolded for future multi-GTASK lowering and currently aliases 'simple'."
        ),
    )
    parser.add_argument(
        "--pathologic-re",
        default=None,
        help="Path to the pathologic_re checkout that provides parser/asm.py",
    )
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    try:
        input_path = Path(args.input).resolve()
        out_dir = Path(args.output_dir).resolve() if args.output_dir else input_path.parent / "out"
        source = input_path.read_text(encoding="utf-8")

        pathologic_re_root = discover_pathologic_re_root(args.pathologic_re)
        assembler_api = load_assembler_api(pathologic_re_root)
        asm_path, bin_path = compile_lua_source(
            source,
            input_path,
            out_dir,
            assembler_api,
            task_runtime_mode=args.task_runtime,
        )
    except (FileNotFoundError, ImportError, SyntaxError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    print(f"Using pathologic_re: {pathologic_re_root}")
    print(f"ASM: {asm_path}")
    print(f"BIN: {bin_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
