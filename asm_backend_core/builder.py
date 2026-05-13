from __future__ import annotations

import re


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
