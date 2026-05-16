from __future__ import annotations

try:
    from .asm_backend_core.constants import EVENT_METHODS
except ImportError:
    from asm_backend_core.constants import EVENT_METHODS

try:
    from .dsl_ast import (
        Assign,
        Attribute,
        BinaryOp,
        BoolLit,
        BreakStmt,
        Call,
        ConstDef,
        ContinueStmt,
        EventToggleStmt,
        Expr,
        ExprStmt,
        ForStmt,
        FunctionDef,
        IfStmt,
        LocalDecl,
        ModuleDef,
        Name,
        NullLit,
        Number,
        Param,
        Program,
        ReturnStmt,
        RunCall,
        StringLit,
        Stmt,
        TaskDef,
        TaskVar,
        Token,
        UnaryOp,
        VectorLit,
        WhileStmt,
    )
except ImportError:
    from dsl_ast import (
        Assign,
        Attribute,
        BinaryOp,
        BoolLit,
        BreakStmt,
        Call,
        ConstDef,
        ContinueStmt,
        EventToggleStmt,
        Expr,
        ExprStmt,
        ForStmt,
        FunctionDef,
        IfStmt,
        LocalDecl,
        ModuleDef,
        Name,
        NullLit,
        Number,
        Param,
        Program,
        ReturnStmt,
        RunCall,
        StringLit,
        Stmt,
        TaskDef,
        TaskVar,
        Token,
        UnaryOp,
        VectorLit,
        WhileStmt,
    )


KEYWORDS = {
    "task",
    "do",
    "else",
    "end",
    "extends",
    "false",
    "for",
    "function",
    "break",
    "continue",
    "const",
    "disable",
    "enable",
    "if",
    "import",
    "local",
    "maintask",
    "module",
    "not",
    "null",
    "return",
    "run",
    "then",
    "true",
    "var",
    "while",
}

SUPPORTED_TYPE_NAMES = {
    "void",
    "bool",
    "int",
    "float",
    "string",
    "object",
    "Vector",
}


class Tokenizer:
    def __init__(self, source: str):
        self.source = source
        self.pos = 0
        self.line = 1
        self.col = 1

    def _peek(self, off: int = 0) -> str:
        idx = self.pos + off
        if idx >= len(self.source):
            return "\0"
        return self.source[idx]

    def _advance(self) -> str:
        ch = self.source[self.pos]
        self.pos += 1
        if ch == "\n":
            self.line += 1
            self.col = 1
        else:
            self.col += 1
        return ch

    def _skip_ws(self) -> None:
        while self.pos < len(self.source):
            if self._peek() in " \t\r\n":
                self._advance()
                continue
            if self._peek() == "-" and self._peek(1) == "-":
                while self.pos < len(self.source) and self._peek() != "\n":
                    self._advance()
                continue
            break

    def tokenize(self) -> list[Token]:
        tokens: list[Token] = []
        two_char = {"==", "!=", ">=", "<=", "->", "&&", "||"}
        one_char = set("()[]=:+-*/,.<>@!|^")

        while True:
            self._skip_ws()
            if self.pos >= len(self.source):
                tokens.append(Token("EOF", "", self.line, self.col))
                return tokens

            line, col = self.line, self.col
            ch = self._peek()
            pair = ch + self._peek(1)
            if pair in two_char:
                self._advance()
                self._advance()
                tokens.append(Token(pair, pair, line, col))
                continue
            if ch in one_char:
                self._advance()
                tokens.append(Token(ch, ch, line, col))
                continue
            if ch == '"':
                self._advance()
                buf: list[str] = []
                while self.pos < len(self.source) and self._peek() != '"':
                    cur = self._advance()
                    if cur == "\\":
                        nxt = self._advance()
                        escapes = {"n": "\n", "t": "\t", '"': '"', "\\": "\\"}
                        buf.append(escapes.get(nxt, nxt))
                    else:
                        buf.append(cur)
                if self._peek() != '"':
                    raise SyntaxError(f"Unterminated string at {line}:{col}")
                self._advance()
                tokens.append(Token("STRING", "".join(buf), line, col))
                continue
            if ch.isdigit():
                buf: list[str] = []
                while self._peek().isdigit() or self._peek() == ".":
                    buf.append(self._advance())
                tokens.append(Token("NUMBER", "".join(buf), line, col))
                continue
            if ch.isalpha() or ch == "_":
                buf: list[str] = []
                while self._peek().isalnum() or self._peek() == "_":
                    buf.append(self._advance())
                ident = "".join(buf)
                kind = ident if ident in KEYWORDS else "IDENT"
                tokens.append(Token(kind, ident, line, col))
                continue
            raise SyntaxError(f"Unexpected character {ch!r} at {line}:{col}")


class Parser:
    def __init__(self, tokens: list[Token]):
        self.tokens = tokens
        self.pos = 0

    def cur(self) -> Token:
        return self.tokens[min(self.pos, len(self.tokens) - 1)]

    def at(self, *kinds: str) -> bool:
        return self.cur().kind in kinds

    def advance(self) -> Token:
        tok = self.cur()
        self.pos += 1
        return tok

    def expect(self, kind: str) -> Token:
        tok = self.cur()
        if tok.kind != kind:
            raise SyntaxError(f"Expected {kind} at {tok.line}:{tok.col}, got {tok.kind}")
        self.pos += 1
        return tok

    def ensure_unique_name(
        self,
        seen: dict[str, tuple[str, Token]],
        name_tok: Token,
        kind: str,
        scope_kind: str,
        scope_name: str,
    ) -> None:
        existing = seen.get(name_tok.value)
        if existing is None:
            seen[name_tok.value] = (kind, name_tok)
            return

        existing_kind, existing_tok = existing
        raise SyntaxError(
            f"Duplicate {kind} '{name_tok.value}' in {scope_kind} '{scope_name}' at "
            f"{name_tok.line}:{name_tok.col}; already declared as {existing_kind} at "
            f"{existing_tok.line}:{existing_tok.col}"
        )

    def expect_type_name(self) -> str:
        tok = self.expect("IDENT")
        if tok.value not in SUPPORTED_TYPE_NAMES:
            supported = ", ".join(sorted(SUPPORTED_TYPE_NAMES))
            raise SyntaxError(
                f"Unknown type '{tok.value}' at {tok.line}:{tok.col}; supported types: {supported}"
            )
        return tok.value

    def parse(self) -> Program:
        imports: list[str] = []
        while self.at("import"):
            self.advance()
            imports.append(self.expect("STRING").value)

        module = None
        task = None
        reusable_task = None
        if self.at("module"):
            module = self.parse_module()
        elif self.at("task"):
            reusable_task = self.parse_task("task")
        else:
            task = self.parse_task("maintask")
        self.expect("EOF")
        return Program(imports=imports, task=task, reusable_task=reusable_task, module=module)

    def parse_module(self) -> ModuleDef:
        self.expect("module")
        name = self.expect("IDENT").value
        self.expect("do")
        vars_: list[TaskVar] = []
        consts: list[ConstDef] = []
        functions: list[FunctionDef] = []
        binding_names: dict[str, tuple[str, Token]] = {}
        function_names: dict[str, tuple[str, Token]] = {}
        while not self.at("end", "EOF"):
            if self.at("local") and self._peek_kind(1) == "const":
                const_name_tok = self.tokens[self.pos + 2]
                self.ensure_unique_name(binding_names, const_name_tok, "const", "module", name)
                consts.append(self.parse_const())
                continue
            if self.at("local"):
                self.advance()
                var_name_tok = self.expect("IDENT")
                self.expect(":")
                type_name = self.expect_type_name()
                self.ensure_unique_name(binding_names, var_name_tok, "local", "module", name)
                init = None
                if self.at("="):
                    self.advance()
                    init = self.parse_expr()
                vars_.append(TaskVar(type_name, var_name_tok.value, init))
                continue
            if self.at("const"):
                tok = self.cur()
                raise SyntaxError(
                    f"Unexpected token const at {tok.line}:{tok.col}: "
                    "use 'local const name: Type = expr'"
                )
            if self.at("var"):
                tok = self.cur()
                raise SyntaxError(
                    f"Unexpected token var at {tok.line}:{tok.col}: "
                    "module-level mutable declarations now use 'local name: Type = expr'"
                )
            function_name_tok = self.tokens[self.pos + 1]
            self.ensure_unique_name(function_names, function_name_tok, "function", "module", name)
            functions.append(self.parse_function())
        self.expect("end")
        return ModuleDef(name=name, vars=vars_, consts=consts, functions=functions)

    def parse_task(self, keyword: str) -> TaskDef:
        self.expect(keyword)
        name = self.expect("IDENT").value
        base_name = None
        if self.at("extends"):
            self.advance()
            base_name = self.expect("IDENT").value
        self.expect("do")
        vars_: list[TaskVar] = []
        consts: list[ConstDef] = []
        functions: list[FunctionDef] = []
        binding_names: dict[str, tuple[str, Token]] = {}
        function_names: dict[str, tuple[str, Token]] = {}
        while not self.at("end", "EOF"):
            if self.at("local") and self._peek_kind(1) == "const":
                const_name_tok = self.tokens[self.pos + 2]
                self.ensure_unique_name(binding_names, const_name_tok, "const", keyword, name)
                consts.append(self.parse_const())
                continue
            if self.at("local"):
                self.advance()
                var_name_tok = self.expect("IDENT")
                self.expect(":")
                type_name = self.expect_type_name()
                self.ensure_unique_name(binding_names, var_name_tok, "local", keyword, name)
                init = None
                if self.at("="):
                    self.advance()
                    init = self.parse_expr()
                vars_.append(TaskVar(type_name, var_name_tok.value, init))
                continue
            if self.at("var"):
                tok = self.cur()
                raise SyntaxError(
                    f"Unexpected token var at {tok.line}:{tok.col}: "
                    "task-level declarations now use 'local name: Type = expr'"
                )
            if self.at("const"):
                tok = self.cur()
                raise SyntaxError(
                    f"Unexpected token const at {tok.line}:{tok.col}: "
                    "use 'local const name: Type = expr'"
                )
            function_name_tok = self.tokens[self.pos + 1]
            self.ensure_unique_name(function_names, function_name_tok, "function", keyword, name)
            functions.append(self.parse_function())
        self.expect("end")
        return TaskDef(name=name, base_name=base_name, vars=vars_, consts=consts, functions=functions)

    def parse_const(self) -> ConstDef:
        self.expect("local")
        self.expect("const")
        name = self.expect("IDENT").value
        self.expect(":")
        type_name = self.expect_type_name()
        self.expect("=")
        return ConstDef(name=name, type_name=type_name, value=self.parse_expr())

    def parse_function(self) -> FunctionDef:
        self.expect("function")
        name = self.expect("IDENT").value
        self.expect("(")
        params: list[Param] = []
        if not self.at(")"):
            while True:
                param_name = self.expect("IDENT").value
                self.expect(":")
                param_type = self.expect_type_name()
                params.append(Param(param_name, param_type))
                if not self.at(","):
                    break
                self.advance()
        self.expect(")")
        return_type = "void"
        if self.at("->"):
            self.advance()
            return_type = self.expect_type_name()
        body = self.parse_block({"end"})
        self.expect("end")
        return FunctionDef(name=name, params=params, return_type=return_type, body=body)

    def parse_block(self, stop_tokens: set[str]) -> list[Stmt]:
        out: list[Stmt] = []
        while not self.at(*stop_tokens, "EOF"):
            out.append(self.parse_stmt())
        return out

    def parse_stmt(self) -> Stmt:
        if self.at("local"):
            if self._peek_kind(1) == "const":
                tok = self.tokens[self.pos + 1]
                raise SyntaxError(
                    f"Unexpected token const at {tok.line}:{tok.col}: "
                    "const declarations are supported only at task/module scope"
                )
            self.advance()
            name = self.expect("IDENT").value
            self.expect(":")
            type_name = self.expect_type_name()
            init = None
            if self.at("="):
                self.advance()
                init = self.parse_expr()
            return LocalDecl(name=name, type_name=type_name, init=init)
        if self.at("var"):
            tok = self.cur()
            raise SyntaxError(
                f"Unexpected token var at {tok.line}:{tok.col}: "
                "inside functions use 'local name: Type = expr'"
            )
        if self.at("if"):
            self.advance()
            cond = self.parse_expr()
            self.expect("then")
            then_body = self.parse_block({"else", "end"})
            else_body: list[Stmt] = []
            if self.at("else"):
                self.advance()
                else_body = self.parse_block({"end"})
            self.expect("end")
            return IfStmt(cond=cond, then_body=then_body, else_body=else_body)
        if self.at("while"):
            self.advance()
            cond = self.parse_expr()
            self.expect("do")
            body = self.parse_block({"end"})
            self.expect("end")
            return WhileStmt(cond=cond, body=body)
        if self.at("for"):
            self.advance()
            var_name = self.expect("IDENT").value
            self.expect("=")
            start = self.parse_expr()
            self.expect(",")
            stop = self.parse_expr()
            step = None
            if self.at(","):
                self.advance()
                step = self.parse_expr()
            self.expect("do")
            body = self.parse_block({"end"})
            self.expect("end")
            return ForStmt(var_name=var_name, start=start, stop=stop, step=step, body=body)
        if self.at("return"):
            self.advance()
            if self.at("end", "else", "EOF"):
                return ReturnStmt(value=None)
            return ReturnStmt(value=self.parse_expr())
        if self.at("continue"):
            self.advance()
            return ContinueStmt()
        if self.at("break"):
            self.advance()
            return BreakStmt()
        if self.at("enable", "disable"):
            return self.parse_event_toggle_stmt()

        expr = self.parse_expr()
        if self.at("="):
            self.advance()
            return Assign(target=expr, value=self.parse_expr())
        return ExprStmt(expr=expr)

    def parse_expr(self) -> Expr:
        return self.parse_or()

    def parse_or(self) -> Expr:
        expr = self.parse_and()
        while self.at("||"):
            expr = BinaryOp(self.advance().kind, expr, self.parse_and())
        return expr

    def parse_and(self) -> Expr:
        expr = self.parse_compare()
        while self.at("&&"):
            expr = BinaryOp(self.advance().kind, expr, self.parse_compare())
        return expr

    def parse_event_toggle_stmt(self) -> EventToggleStmt:
        enabled = self.at("enable")
        self.advance()
        event_tok = self.expect("IDENT")
        event_id = EVENT_METHODS.get(event_tok.value)
        if event_id is None:
            if event_tok.value.startswith("event_") and event_tok.value[6:].isdigit():
                event_id = int(event_tok.value[6:])
            else:
                known = ", ".join(sorted(EVENT_METHODS))
                raise SyntaxError(
                    f"Unknown event '{event_tok.value}' at {event_tok.line}:{event_tok.col}; "
                    f"known events: {known}"
                )
        return EventToggleStmt(enabled=enabled, event_name=event_tok.value, event_id=event_id)

    def _peek_kind(self, off: int = 0) -> str:
        idx = min(self.pos + off, len(self.tokens) - 1)
        return self.tokens[idx].kind

    def parse_compare(self) -> Expr:
        expr = self.parse_add()
        while self.at("==", "!=", ">=", "<=", ">", "<"):
            expr = BinaryOp(self.advance().kind, expr, self.parse_add())
        return expr

    def parse_add(self) -> Expr:
        expr = self.parse_dot()
        while self.at("+", "-"):
            expr = BinaryOp(self.advance().kind, expr, self.parse_dot())
        return expr

    def parse_dot(self) -> Expr:
        expr = self.parse_cross()
        while self.at("|"):
            expr = BinaryOp(self.advance().kind, expr, self.parse_cross())
        return expr

    def parse_cross(self) -> Expr:
        expr = self.parse_mul()
        while self.at("^"):
            expr = BinaryOp(self.advance().kind, expr, self.parse_mul())
        return expr

    def parse_mul(self) -> Expr:
        expr = self.parse_unary()
        while self.at("*", "/"):
            expr = BinaryOp(self.advance().kind, expr, self.parse_unary())
        return expr

    def parse_unary(self) -> Expr:
        if self.at("not", "!", "-"):
            return UnaryOp(self.advance().kind, self.parse_unary())
        return self.parse_postfix()

    def parse_postfix(self) -> Expr:
        expr = self.parse_primary()
        while True:
            if self.at("."):
                self.advance()
                expr = Attribute(expr, self.expect("IDENT").value)
                continue
            if self.at("->"):
                self.advance()
                expr = Attribute(expr, self.expect("IDENT").value)
                continue
            if self.at("("):
                self.advance()
                args: list[Expr] = []
                if not self.at(")"):
                    while True:
                        args.append(self.parse_expr())
                        if not self.at(","):
                            break
                        self.advance()
                self.expect(")")
                expr = Call(expr, args)
                continue
            break
        return expr

    def parse_primary(self) -> Expr:
        tok = self.cur()
        if self.at("NUMBER"):
            self.advance()
            return Number(tok.value)
        if self.at("STRING"):
            self.advance()
            return StringLit(tok.value)
        if self.at("true"):
            self.advance()
            return BoolLit(True)
        if self.at("false"):
            self.advance()
            return BoolLit(False)
        if self.at("null"):
            self.advance()
            return NullLit()
        if self.at("["):
            self.advance()
            x = self.parse_expr()
            self.expect(",")
            y = self.parse_expr()
            self.expect(",")
            z = self.parse_expr()
            self.expect("]")
            return VectorLit(
                self._expect_vector_literal_component(x, "x"),
                self._expect_vector_literal_component(y, "y"),
                self._expect_vector_literal_component(z, "z"),
            )
        if self.at("IDENT"):
            self.advance()
            return Name(tok.value)
        if self.at("@"):
            self.advance()
            native_name = self.expect("IDENT").value
            self.expect("(")
            args: list[Expr] = []
            if not self.at(")"):
                while True:
                    args.append(self.parse_expr())
                    if not self.at(","):
                        break
                    self.advance()
            self.expect(")")
            return Call(Attribute(Name("native"), native_name), args)
        if self.at("run"):
            self.advance()
            task_name = self.expect("IDENT").value
            self.expect("(")
            args: list[Expr] = []
            if not self.at(")"):
                while True:
                    args.append(self.parse_expr())
                    if not self.at(","):
                        break
                    self.advance()
            self.expect(")")
            return RunCall(task_name, args)
        if self.at("("):
            self.advance()
            expr = self.parse_expr()
            self.expect(")")
            return expr
        raise SyntaxError(f"Unexpected token {tok.kind} at {tok.line}:{tok.col}")

    def _expect_vector_literal_component(self, expr: Expr, component_name: str) -> float:
        if isinstance(expr, Number):
            return float(expr.text)
        if isinstance(expr, UnaryOp) and expr.op == "-" and isinstance(expr.operand, Number):
            return -float(expr.operand.text)
        tok = self.cur()
        raise SyntaxError(
            f"Vector literal component {component_name} must be a numeric literal; "
            f"got {expr!r} near {tok.line}:{tok.col}"
        )


def parse_program_text(source: str) -> Program:
    return Parser(Tokenizer(source).tokenize()).parse()
