"""Experimental expression parser: object names, ground integer terms and qualified symbols."""

from __future__ import annotations

from dataclasses import replace

from pcw.logic.syntax import Node, Parser, Token
from pcw.models import PCWError, identifier


def qualified_identifier(name):
    parts = name.split("::")
    if len(parts) > 2:
        raise ValueError("At most one module qualifier is allowed")
    for part in parts:
        identifier(part)
    return name


class HistoryParser(Parser):
    def __init__(self, text, path, *, allow_integers=True):
        if not allow_integers:
            # Keep history productions (including after), using the application's token grammar.
            super().__init__(text, path)
            return
        if len(text) > 8192:
            raise PCWError("syntax_limit", "Expression exceeds 8192 characters", path)
        self.tokens = []
        cursor = 0
        while cursor < len(text):
            if text[cursor].isspace():
                cursor += 1
                continue
            start = cursor
            if text[cursor : cursor + 2] in {"!=", "=>", ">=", "<=", "::"}:
                cursor += 2
            elif text[cursor] in "(),.:=<>-":
                cursor += 1
            elif text[cursor].isascii() and text[cursor].isdigit():
                cursor += 1
                while cursor < len(text) and text[cursor].isascii() and text[cursor].isdigit():
                    cursor += 1
            elif text[cursor].isidentifier():
                cursor += 1
                while cursor < len(text) and ("a" + text[cursor]).isidentifier():
                    cursor += 1
            else:
                raise PCWError("syntax", "Invalid token", path, cursor, cursor + 1)
            self.tokens.append(Token(text[start:cursor], start, cursor))
        self.tokens.append(Token("", len(text), len(text)))
        self.index, self.depth, self.path = 0, 0, path

    def name(self):
        first = super().name()
        if self.token.text != "::":
            return first
        self.pop()
        last = super().name()
        return Token(first.text + "::" + last.text, first.start, last.end)

    def primary(self):
        if self.token.text in {"not", "exists", "forall", "exists_one", "true", "false"}:
            return super().primary()
        left = self.arithmetic()
        operations = {"=": "eq", "!=": "neq", "<": "lt", "<=": "le", ">": "gt", ">=": "ge"}
        if self.token.text in operations:
            op = operations[self.pop().text]
            right = self.arithmetic()
            return Node(op, (left, right), start=left.start, end=right.end)
        return left

    def arithmetic(self):
        left = self.atom()
        while self.token.text == "-":
            self.pop()
            right = self.atom()
            left = Node("sub", (left, right), start=left.start, end=right.end)
        return left

    def atom(self):
        t = self.token
        if t.text == "-":
            self.pop()
            if not self.token.text.isascii() or not self.token.text.isdigit():
                self.fail("Unary minus requires an integer literal")
            value = self.pop()
            return Node("integer", name=str(-int(value.text)), start=t.start, end=value.end)
        if t.text.isascii() and t.text.isdigit():
            self.pop()
            return Node("integer", name=str(int(t.text)), start=t.start, end=t.end)
        if t.text == "(":
            self.pop()
            node = self.formula()
            return replace(node, start=t.start, end=self.take(")").end)
        if t.text == "after":
            self.pop()
            self.take("(")
            node = self.atom()
            if node.op != "call":
                self.fail("after requires a base location")
            return Node("after", (node,), start=t.start, end=self.take(")").end)
        name = self.name()
        if self.token.text != "(":
            return Node("name", name=name.text, start=name.start, end=name.end)
        self.pop()
        args = []
        if self.token.text != ")":
            args.append(self.term())
            while self.token.text == ",":
                self.pop()
                args.append(self.term())
        return Node("call", tuple(args), name=name.text, start=t.start, end=self.take(")").end)


def render(node):
    if node.op in {"true", "false"}:
        return node.op
    if node.op in {"name", "object", "var", "integer"}:
        return node.name
    if node.op == "call":
        return f"{node.name}({', '.join(render(a) for a in node.args)})"
    if node.op == "after":
        return f"after({render(node.args[0])})"
    if node.op == "not":
        return f"not ({render(node.args[0])})"
    if node.op in {"forall", "exists", "exists_one"}:
        return f"{node.op} {node.name}: {node.type_name} . ({render(node.args[0])})"
    op = {
        "eq": "=",
        "neq": "!=",
        "lt": "<",
        "le": "<=",
        "gt": ">",
        "ge": ">=",
        "sub": "-",
        "implies": "=>",
    }.get(node.op, node.op)
    return "(" + f" {op} ".join(render(a) for a in node.args) + ")"
