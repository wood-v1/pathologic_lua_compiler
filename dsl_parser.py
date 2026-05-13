from __future__ import annotations

try:
    from .dsl_ast import (
        Assign,
        Attribute,
        BinaryOp,
        BoolLit,
        Call,
        ConstDef,
        ContinueStmt,
        Expr,
        ExprStmt,
        FunctionDef,
        IfStmt,
        LocalDecl,
        ModuleDef,
        Name,
        Number,
        Param,
        Program,
        ReturnStmt,
        StringLit,
        Stmt,
        TaskDef,
        TaskVar,
        Token,
        UnaryOp,
        WhileStmt,
    )
except ImportError:
    from dsl_ast import (
        Assign,
        Attribute,
        BinaryOp,
        BoolLit,
        Call,
        ConstDef,
        ContinueStmt,
        Expr,
        ExprStmt,
        FunctionDef,
        IfStmt,
        LocalDecl,
        ModuleDef,
        Name,
        Number,
        Param,
        Program,
        ReturnStmt,
        StringLit,
        Stmt,
        TaskDef,
        TaskVar,
        Token,
        UnaryOp,
        WhileStmt,
    )


KEYWORDS = {
    "task",
    "do",
    "else",
    "end",
    "extends",
    "false",
    "function",
    "continue",
    "const",
    "if",
    "import",
    "local",
    "maintask",
    "module",
    "not",
    "return",
    "then",
    "true",
    "var",
    "while",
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
        two_char = {"==", ">=", "<=", "->"}
        one_char = set("()=:+-*/,.<>")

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
        consts: list[ConstDef] = []
        functions: list[FunctionDef] = []
        while not self.at("end", "EOF"):
            if self.at("const"):
                consts.append(self.parse_const())
                continue
            functions.append(self.parse_function())
        self.expect("end")
        return ModuleDef(name=name, consts=consts, functions=functions)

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
        while not self.at("end", "EOF"):
            if self.at("var"):
                self.advance()
                vars_.append(TaskVar(self.expect("IDENT").value, self.expect("IDENT").value))
                continue
            if self.at("const"):
                consts.append(self.parse_const())
                continue
            functions.append(self.parse_function())
        self.expect("end")
        return TaskDef(name=name, base_name=base_name, vars=vars_, consts=consts, functions=functions)

    def parse_const(self) -> ConstDef:
        self.expect("const")
        name = self.expect("IDENT").value
        self.expect("=")
        return ConstDef(name=name, value=self.parse_expr())

    def parse_function(self) -> FunctionDef:
        self.expect("function")
        name = self.expect("IDENT").value
        self.expect("(")
        params: list[Param] = []
        if not self.at(")"):
            while True:
                param_name = self.expect("IDENT").value
                self.expect(":")
                param_type = self.expect("IDENT").value
                params.append(Param(param_name, param_type))
                if not self.at(","):
                    break
                self.advance()
        self.expect(")")
        return_type = "void"
        if self.at("->"):
            self.advance()
            return_type = self.expect("IDENT").value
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
            self.advance()
            name = self.expect("IDENT").value
            self.expect(":")
            type_name = self.expect("IDENT").value
            init = None
            if self.at("="):
                self.advance()
                init = self.parse_expr()
            return LocalDecl(name=name, type_name=type_name, init=init)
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
        if self.at("return"):
            self.advance()
            if self.at("end", "else", "EOF"):
                return ReturnStmt(value=None)
            return ReturnStmt(value=self.parse_expr())
        if self.at("continue"):
            self.advance()
            return ContinueStmt()

        expr = self.parse_expr()
        if self.at("="):
            self.advance()
            return Assign(target=expr, value=self.parse_expr())
        return ExprStmt(expr=expr)

    def parse_expr(self) -> Expr:
        return self.parse_compare()

    def parse_compare(self) -> Expr:
        expr = self.parse_add()
        while self.at("==", ">=", "<=", ">", "<"):
            expr = BinaryOp(self.advance().kind, expr, self.parse_add())
        return expr

    def parse_add(self) -> Expr:
        expr = self.parse_mul()
        while self.at("+", "-"):
            expr = BinaryOp(self.advance().kind, expr, self.parse_mul())
        return expr

    def parse_mul(self) -> Expr:
        expr = self.parse_unary()
        while self.at("*", "/"):
            expr = BinaryOp(self.advance().kind, expr, self.parse_unary())
        return expr

    def parse_unary(self) -> Expr:
        if self.at("not", "-"):
            return UnaryOp(self.advance().kind, self.parse_unary())
        return self.parse_postfix()

    def parse_postfix(self) -> Expr:
        expr = self.parse_primary()
        while True:
            if self.at("."):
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
        if self.at("IDENT"):
            self.advance()
            return Name(tok.value)
        if self.at("("):
            self.advance()
            expr = self.parse_expr()
            self.expect(")")
            return expr
        raise SyntaxError(f"Unexpected token {tok.kind} at {tok.line}:{tok.col}")


def parse_program_text(source: str) -> Program:
    return Parser(Tokenizer(source).tokenize()).parse()
