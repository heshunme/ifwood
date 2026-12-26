"""Unicode formula parser; explicit lexical bindings, no case-based identities."""

from __future__ import annotations

from dataclasses import dataclass, replace

from pcw.models import PCWError, identifier


@dataclass(frozen=True)
class Node:
    op: str
    args: tuple[Node, ...] = ()
    name: str = ""
    type_name: str = ""
    start: int = 0
    end: int = 0


@dataclass(frozen=True)
class Token:
    text: str
    start: int
    end: int


def tokenize(text: str, path: str) -> list[Token]:
    if len(text) > 8192:
        raise PCWError("syntax_limit", "表达式超过 8192 字符。", path)
    result = []
    i = 0
    while i < len(text):
        if text[i].isspace():
            i += 1
            continue
        start = i
        if text[i : i + 2] in {"!=", "=>"}:
            i += 2
        elif text[i] in "(),.:=":
            i += 1
        elif text[i].isidentifier():
            i += 1
            while i < len(text) and ("a" + text[i]).isidentifier():
                i += 1
        elif text[i].isdecimal() or text[i] in "-<>":
            raise PCWError(
                "numeric_formula", "作者公式不支持数值常量、整数运算或大小比较。", path, i, i + 1
            )
        else:
            raise PCWError("syntax", f"无法识别字符 {text[i]!r}。", path, i, i + 1)
        result.append(Token(text[start:i], start, i))
    result.append(Token("", len(text), len(text)))
    return result


class Parser:
    def __init__(self, text: str, path: str):
        self.tokens = tokenize(text, path)
        self.index = 0
        self.path = path
        self.depth = 0

    @property
    def token(self) -> Token:
        return self.tokens[self.index]

    def pop(self) -> Token:
        token = self.token
        self.index += 1
        return token

    def fail(self, message: str):
        raise PCWError("syntax", message, self.path, self.token.start, self.token.end)

    def take(self, text: str) -> Token:
        if self.token.text != text:
            self.fail(f"需要 {text!r}，实际为 {self.token.text!r}。")
        return self.pop()

    def name(self) -> Token:
        token = self.token
        try:
            identifier(token.text)
        except ValueError:
            self.fail(f"需要声明名称或绑定变量，实际为 {token.text!r}。")
        return self.pop()

    def formula(self) -> Node:
        self.depth += 1
        if self.depth > 64:
            self.fail("公式嵌套超过 64 层。")
        left = self.implies()
        if self.token.text == "iff":
            self.pop()
            right = self.implies()
            left = Node("iff", (left, right), start=left.start, end=right.end)
            if self.token.text == "iff":
                self.fail("连续 iff 必须用括号分组。")
        self.depth -= 1
        return left

    def implies(self) -> Node:
        left = self.joined("or", self.conjunction)
        if self.token.text == "=>":
            self.pop()
            right = self.joined("or", self.conjunction)
            left = Node("implies", (left, right), start=left.start, end=right.end)
            if self.token.text == "=>":
                self.fail("连续蕴涵必须用括号分组。")
        return left

    def conjunction(self) -> Node:
        return self.joined("and", self.unary)

    def joined(self, operator, child):
        first = child()
        nodes = [first]
        while self.token.text == operator:
            self.pop()
            nodes.append(child())
        return (
            first
            if len(nodes) == 1
            else Node(operator, tuple(nodes), start=first.start, end=nodes[-1].end)
        )

    def unary(self) -> Node:
        self.depth += 1
        if self.depth > 64:
            self.fail("公式嵌套超过 64 层。")
        node = self.primary()
        self.depth -= 1
        return node

    def primary(self) -> Node:
        t = self.token
        if t.text == "not":
            self.pop()
            inner = self.unary()
            return Node("not", (inner,), start=t.start, end=inner.end)
        if t.text in {"exists", "forall", "exists_one"}:
            self.pop()
            var = self.name()
            self.take(":")
            typ = self.name()
            self.take(".")
            self.take("(")
            body = self.formula()
            end = self.take(")").end
            return Node(t.text, (body,), var.text, typ.text, t.start, end)
        if t.text == "(":
            self.pop()
            node = self.formula()
            end = self.take(")").end
            return replace(node, start=t.start, end=end)
        if t.text in {"true", "false"}:
            self.pop()
            return Node(t.text, start=t.start, end=t.end)
        name = self.name()
        if self.token.text == "(":
            self.pop()
            args = []
            if self.token.text != ")":
                args.append(self.term())
                while self.token.text == ",":
                    self.pop()
                    args.append(self.term())
            end = self.take(")").end
            return Node("call", tuple(args), name=name.text, start=t.start, end=end)
        left = Node("name", name=name.text, start=name.start, end=name.end)
        if self.token.text not in {"=", "!="}:
            self.fail("对象之间需要 = 或 !=；关系需要参数括号。")
        op = self.pop().text
        right = self.term()
        return Node("eq" if op == "=" else "neq", (left, right), start=t.start, end=right.end)

    def term(self) -> Node:
        token = self.name()
        return Node("name", name=token.text, start=token.start, end=token.end)


def parse(text: str, path: str = "expr") -> Node:
    parser = Parser(text, path)
    node = parser.formula()
    if parser.token.text:
        parser.fail("表达式末尾出现多余内容。")
    return node


def render(node: Node, object_names: dict[str, str]) -> str:
    if node.op in {"true", "false"}:
        return node.op
    if node.op in {"name", "var"}:
        return node.name
    if node.op == "object":
        return object_names[node.name]
    args = [render(child, object_names) for child in node.args]
    if node.op == "call":
        return f"{node.name}({', '.join(args)})"
    if node.op == "not":
        return f"not ({args[0]})"
    if node.op in {"exists", "forall", "exists_one"}:
        return f"{node.op} {node.name}: {node.type_name} . ({args[0]})"
    operator = {"eq": "=", "neq": "!=", "implies": "=>"}.get(node.op, node.op)
    return "(" + f" {operator} ".join(args) + ")"
