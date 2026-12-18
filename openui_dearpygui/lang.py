"""OpenUI Lang 1.0 parser + evaluator (pure stdlib).

Implements the language described in the OpenUI Lang 1.0 reference:
one ``name = expression`` statement per line, forward references,
later-wins duplicates, fenced programs, comments, optional commas,
multi-line brackets/strings/ternaries, operators, member access with
list projection, ``@`` built-ins, ``$state``, actions, and
``Query``/``Mutation`` as whole right-hand sides.

Streaming: :func:`repair_partial` closes open strings/brackets so every
partial program parses and renders, matching the spec.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

__all__ = [
    "Node", "Binding", "ActionValue", "UNRESOLVED", "ParseResult",
    "parse_program", "repair_partial", "merge_statements",
    "KNOWN_COMPONENTS", "BUILTINS", "ACTION_BUILTINS",
]

# ---------------------------------------------------------------- values

class _Unresolved:
    _inst = None
    def __new__(cls):
        if cls._inst is None:
            cls._inst = super().__new__(cls)
        return cls._inst
    def __repr__(self):
        return "<unresolved>"
    def __bool__(self):
        return False

UNRESOLVED = _Unresolved()


@dataclass
class Node:
    """An evaluated component call."""
    name: str
    args: List[Any] = field(default_factory=list)
    statement: Optional[str] = None

    def __repr__(self):
        return f"Node({self.name!r}, {self.args!r})"


@dataclass(frozen=True)
class Binding:
    """A ``$var`` passed directly as a component prop (two-way binding)."""
    name: str


@dataclass
class ActionValue:
    """An unevaluated action: ``@Set($x, 1)``, ``Action([...])``, custom…"""
    name: str                      # 'Set' | 'Reset' | 'Run' | 'ToAssistant' |
                                   # 'OpenUrl' | 'Action' | custom name
    arg_asts: List[Any] = field(default_factory=list)
    statement: Optional[str] = None


# component registry: name -> (min_args, max_args)
def _reg(names, lo=0, hi=8):
    return {n: (lo, hi) for n in names}

KNOWN_COMPONENTS: Dict[str, Tuple[int, int]] = {}
KNOWN_COMPONENTS.update(_reg([
    "Accordion", "AccordionItem", "Button", "Buttons", "Callout", "Card",
    "CardHeader", "CheckBoxGroup", "Chips", "CodeBlock", "DatePicker",
    "EditableTable", "EntityList", "Entity", "Form", "FormControl", "Icon",
    "Image", "ImageBlock", "ImageGallery", "InlineHeader", "Input", "Label",
    "MarkDownRenderer", "MetricIndicator", "Modal", "OptionCards",
    "RadioGroup", "Select", "SelectItem", "Separator", "Slider", "Stack",
    "Steps", "Step", "SwitchGroup", "Table", "Tabs", "Tab", "Tag",
    "TagBlock", "Text", "TextArea", "TextCallout", "TextContent",
    # charts
    "BarChart", "LineChart", "PieChart", "AreaChart", "ScatterChart",
    "RadarChart", "Series",
    # common aliases / helpers seen in examples
    "Header", "Row", "Column", "List", "ListItem", "Option", "Divider",
    "Spacer", "Link", "Badge", "Progress", "Avatar",
]))
KNOWN_COMPONENTS.update({
    "Button": (1, 6), "Text": (1, 4), "TextContent": (1, 4),
    "Tag": (1, 4), "Input": (1, 8), "Select": (2, 8),
    "Series": (2, 4), "SelectItem": (1, 4), "Image": (1, 6),
    "CodeBlock": (1, 4), "Label": (1, 4), "Icon": (1, 4),
})

# components whose props include a $binding<type> (two-way state)
BINDABLE_COMPONENTS = {"Input", "TextArea", "Select", "Slider", "DatePicker",
                       "RadioGroup", "CheckBoxGroup", "SwitchGroup", "Chips",
                       "OptionCards", "Modal", "EditableTable"}

BUILTINS = {"Count", "Sum", "Avg", "Min", "Max", "First", "Last",
            "Filter", "Sort", "Round", "Abs", "Floor", "Ceil", "Each"}
ACTION_BUILTINS = {"Set", "Reset", "Run", "ToAssistant", "OpenUrl"}
RESERVED = {"true", "false", "null", "Query", "Mutation", "Action"}


def _err(code, statement=None, component=None, path=None, message="", hint=""):
    return {"code": code, "statementId": statement, "component": component,
            "path": path, "message": message or code, "hint": hint}


# ---------------------------------------------------------------- text prep

def _extract_fences(text: str) -> str:
    if "```" not in text:
        return text
    parts, inside, buf = [], False, []
    for line in text.splitlines():
        if line.strip().startswith("```"):
            if inside:
                parts.append("\n".join(buf)); buf = []
            inside = not inside
            continue
        if inside:
            buf.append(line)
    if inside and buf:            # unclosed fence while streaming
        parts.append("\n".join(buf))
    return "\n".join(parts) if parts else text


def _strip_comments(text: str) -> str:
    out, i, n, quote = [], 0, len(text), None
    while i < n:
        c = text[i]
        if quote:
            out.append(c)
            if c == "\\" and i + 1 < n:
                out.append(text[i + 1]); i += 2; continue
            if c == quote:
                quote = None
            i += 1; continue
        if c in "\"'":
            quote = c; out.append(c); i += 1; continue
        if c == "#" or (c == "/" and i + 1 < n and text[i + 1] == "/"):
            while i < n and text[i] != "\n":
                i += 1
            continue
        out.append(c); i += 1
    return "".join(out)


def _scan_state(text: str):
    """Return (open_bracket_stack, open_quote_or_None) ignoring strings."""
    stack, quote, i, n = [], None, 0, len(text)
    pairs = {")": "(", "]": "[", "}": "{"}
    while i < n:
        c = text[i]
        if quote:
            if c == "\\":
                i += 2; continue
            if c == quote:
                quote = None
        elif c in "\"'":
            quote = c
        elif c in "([{":
            stack.append(c)
        elif c in ")]}":
            if stack and stack[-1] == pairs[c]:
                stack.pop()
        i += 1
    return stack, quote


def repair_partial(text: str) -> str:
    """Close open strings/brackets and drop a dangling operator tail so a
    partial (streaming) program parses. Complete programs pass through
    essentially unchanged."""
    text = _extract_fences(text)
    text = _strip_comments(text)
    stack, quote = _scan_state(text)
    if quote:
        # drop a trailing lone backslash inside the open string
        if text.endswith("\\"):
            text = text[:-1]
        text += quote
        stack, _ = _scan_state(text)
    # trim dangling operators / separators at the very end
    stripped = text.rstrip()
    while stripped and stripped[-1] in "+-*/%<>=!&|?:,.@":
        # keep a leading '-' of a number etc. only at tail; safe to trim
        if stripped[-1] == "." and len(stripped) > 1 and stripped[-2].isdigit():
            break
        stripped = stripped[:-1].rstrip()
        # re-check brackets after trimming (e.g. "a = [1,")
        stack, _ = _scan_state(stripped)
    text = stripped
    closers = {"(": ")", "[": "]", "{": "}"}
    text += "".join(closers[c] for c in reversed(stack))
    return text


def _split_statements(text: str) -> List[str]:
    """Split into logical statements: a statement continues across lines
    inside unclosed brackets/strings and across a multi-line ternary."""
    stmts, buf = [], []
    for line in text.splitlines():
        if not buf and not line.strip():
            continue
        buf.append(line)
        joined = "\n".join(buf)
        stack, quote = _scan_state(joined)
        tail = joined.rstrip()
        continues = bool(stack or quote) or tail.endswith(("?", ":", "&&", "||", "+", ","))
        if not continues:
            stmts.append(joined); buf = []
    if buf:
        stmts.append("\n".join(buf))
    return stmts


# ---------------------------------------------------------------- lexer

_TOKEN_RE = re.compile(r"""
    (?P<ws>\s+)
  | (?P<num>\d+(?:\.\d+)?(?:[eE][+-]?\d+)?|\.\d+)
  | (?P<str>"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')
  | (?P<state>\$[A-Za-z_]\w*)
  | (?P<at>@[A-Za-z_]\w*)
  | (?P<ident>[A-Za-z_]\w*)
  | (?P<op>&&|\|\||==|!=|>=|<=|[()\[\]{},.:?+\-*/%<>!=])
""", re.VERBOSE)

_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "\\": "\\", '"': '"',
            "'": "'", "/": "/", "b": "\b", "f": "\f"}


def _unquote(tok: str) -> str:
    body = tok[1:-1]
    out, i = [], 0
    while i < len(body):
        c = body[i]
        if c == "\\" and i + 1 < len(body):
            nxt = body[i + 1]
            if nxt == "u" and i + 5 < len(body) + 1 and len(body) >= i + 6:
                try:
                    out.append(chr(int(body[i + 2:i + 6], 16))); i += 6; continue
                except ValueError:
                    pass
            out.append(_ESCAPES.get(nxt, nxt)); i += 2
        else:
            out.append(c); i += 1
    return "".join(out)


@dataclass
class Tok:
    kind: str
    value: Any


def _tokenize(text: str) -> List[Tok]:
    toks, pos = [], 0
    while pos < len(text):
        m = _TOKEN_RE.match(text, pos)
        if not m:
            pos += 1            # skip stray char; parser stays alive
            continue
        pos = m.end()
        kind = m.lastgroup
        if kind == "ws":
            continue
        raw = m.group()
        if kind == "num":
            toks.append(Tok("num", float(raw) if any(c in raw for c in ".eE") else int(raw)))
        elif kind == "str":
            toks.append(Tok("str", _unquote(raw)))
        elif kind == "state":
            toks.append(Tok("state", raw[1:]))
        elif kind == "at":
            toks.append(Tok("at", raw[1:]))
        elif kind == "ident":
            toks.append(Tok("ident", raw))
        else:
            toks.append(Tok("op", raw))
    toks.append(Tok("eof", None))
    return toks


# ---------------------------------------------------------------- AST parser
# AST tuples: ('lit',v) ('ref',name) ('state',name) ('list',[..])
# ('obj',[(k,ast)]) ('call',name,[args]) ('builtin',name,[args])
# ('action',name,[args]) ('bin',op,l,r) ('un',op,x) ('cond',c,a,b)
# ('member',x,field) ('index',x,idx)

class _ParseError(Exception):
    pass


class _Parser:
    def __init__(self, toks: List[Tok]):
        self.toks, self.i = toks, 0

    def peek(self):
        return self.toks[self.i]

    def next(self):
        t = self.toks[self.i]
        if self.i < len(self.toks) - 1:
            self.i += 1
        return t

    def expect_op(self, op):
        t = self.next()
        if t.kind != "op" or t.value != op:
            raise _ParseError(f"expected {op!r}, got {t.value!r}")

    def at_op(self, *ops):
        t = self.peek()
        return t.kind == "op" and t.value in ops

    def parse(self):
        node = self.ternary()
        return node

    def ternary(self):
        node = self.or_()
        if self.at_op("?"):
            self.next()
            yes = self.ternary()
            self.expect_op(":")
            no = self.ternary()
            return ("cond", node, yes, no)
        return node

    def _binlevel(self, sub, ops):
        node = sub()
        while self.peek().kind == "op" and self.peek().value in ops:
            op = self.next().value
            rhs = sub()
            node = ("bin", op, node, rhs)
        return node

    def or_(self):
        return self._binlevel(self.and_, ("||",))

    def and_(self):
        return self._binlevel(self.equality, ("&&",))

    def equality(self):
        return self._binlevel(self.comparison, ("==", "!="))

    def comparison(self):
        return self._binlevel(self.additive, ("<", ">", "<=", ">="))

    def additive(self):
        return self._binlevel(self.multiplicative, ("+", "-"))

    def multiplicative(self):
        return self._binlevel(self.unary, ("*", "/", "%"))

    def unary(self):
        if self.at_op("!", "-"):
            op = self.next().value
            return ("un", op, self.unary())
        return self.postfix()

    def postfix(self):
        node = self.primary()
        while True:
            if self.at_op("."):
                self.next()
                t = self.next()
                if t.kind != "ident":
                    raise _ParseError("expected field after '.'")
                node = ("member", node, t.value)
            elif self.at_op("["):
                self.next()
                idx = self.ternary()
                self.expect_op("]")
                node = ("index", node, idx)
            else:
                return node

    def _args(self):
        """Parse '(...)' — commas optional."""
        self.expect_op("(")
        args = []
        while not self.at_op(")") and self.peek().kind != "eof":
            if self.at_op(","):
                self.next(); continue
            args.append(self.ternary())
            if self.at_op(","):
                self.next()
        self.expect_op(")")
        return args

    def primary(self):
        t = self.next()
        if t.kind in ("num", "str"):
            return ("lit", t.value)
        if t.kind == "state":
            return ("state", t.value)
        if t.kind == "at":
            args = self._args() if self.at_op("(") else []
            if t.value in ACTION_BUILTINS:
                return ("action", t.value, args)
            return ("builtin", t.value, args)
        if t.kind == "ident":
            if t.value == "true":
                return ("lit", True)
            if t.value == "false":
                return ("lit", False)
            if t.value == "null":
                return ("lit", None)
            if self.at_op("("):
                args = self._args()
                if t.value == "Action":
                    return ("action", "Action", args)
                return ("call", t.value, args)
            return ("ref", t.value)
        if t.kind == "op":
            if t.value == "(":
                node = self.ternary()
                self.expect_op(")")
                return node
            if t.value == "[":
                items = []
                while not self.at_op("]") and self.peek().kind != "eof":
                    if self.at_op(","):
                        self.next(); continue
                    items.append(self.ternary())
                    if self.at_op(","):
                        self.next()
                self.expect_op("]")
                return ("list", items)
            if t.value == "{":
                pairs = []
                while not self.at_op("}") and self.peek().kind != "eof":
                    if self.at_op(","):
                        self.next(); continue
                    kt = self.next()
                    if kt.kind not in ("ident", "str"):
                        raise _ParseError("bad object key")
                    self.expect_op(":")
                    pairs.append((kt.value, self.ternary()))
                    if self.at_op(","):
                        self.next()
                self.expect_op("}")
                return ("obj", pairs)
            if t.value == "-":
                return ("un", "-", self.unary())
        raise _ParseError(f"unexpected token {t.value!r}")


# ---------------------------------------------------------------- program

@dataclass
class Statement:
    name: str
    ast: Any
    raw: str
    is_state: bool = False
    kind: str = "value"          # value | query | mutation


@dataclass
class ParseResult:
    statements: Dict[str, Statement]
    order: List[str]
    errors: List[Dict[str, Any]]
    root_name: Optional[str]
    incomplete: bool = False


_STMT_RE = re.compile(r"^(\$?[A-Za-z_]\w*)\s*=(?!=)\s*(.*)$", re.DOTALL)


def parse_program(text: str, streaming: bool = False) -> ParseResult:
    """Parse program text into statements. Never raises."""
    errors: List[Dict[str, Any]] = []
    prepared = repair_partial(text) if streaming else _strip_comments(_extract_fences(text))
    statements: Dict[str, Statement] = {}
    order: List[str] = []
    for chunk in _split_statements(prepared):
        m = _STMT_RE.match(chunk.strip())
        if not m:
            if chunk.strip():
                errors.append(_err("parse-failed", message=f"cannot read statement: {chunk.strip()[:60]!r}",
                                   hint="one 'name = expression' per line"))
            continue
        name, rhs = m.group(1), m.group(2).strip()
        if not rhs:
            continue
        try:
            ast = _Parser(_tokenize(rhs)).parse()
        except _ParseError as exc:
            errors.append(_err("parse-failed", statement=name, message=str(exc)))
            continue
        kind = "value"
        if ast[0] == "call" and ast[1] in ("Query", "Mutation"):
            kind = ast[1].lower()
        stmt = Statement(name=name.lstrip("$"), ast=ast, raw=chunk,
                         is_state=name.startswith("$"), kind=kind)
        if stmt.name not in statements:
            order.append(stmt.name)
        statements[stmt.name] = stmt          # later wins
    root_name = None
    if "root" in statements and not statements["root"].is_state:
        root_name = "root"
    else:
        for name in order:
            st = statements[name]
            if not st.is_state and st.ast[0] == "call" and st.ast[1] in ("Card", "Stack"):
                root_name = name
                errors.append(_err("no-root", statement=name,
                                   message="no 'root' statement; using first Card/Stack as entry",
                                   hint="name the entry statement 'root'"))
                break
    return ParseResult(statements, order, errors, root_name,
                       incomplete=streaming)


def merge_statements(current: str, patch: str) -> str:
    """Edit-mode merge: patch statements replace by name, ``name = null``
    deletes, statements root no longer reaches are removed."""
    cur = parse_program(current)
    pat = parse_program(patch)
    merged: Dict[str, Statement] = dict(cur.statements)
    order = list(cur.order)
    for name in pat.order:
        st = pat.statements[name]
        if st.ast == ("lit", None) and not st.is_state:
            merged.pop(name, None)
            if name in order:
                order.remove(name)
            continue
        if name not in merged:
            order.append(name)
        merged[name] = st
    # reachability from root
    reachable: Set[str] = set()
    def visit(n):
        if n in reachable or n not in merged:
            return
        reachable.add(n)
        for ref in _refs_in(merged[n].ast):
            visit(ref)
    if "root" in merged:
        visit("root")
        keep = [n for n in order if n in reachable or merged[n].is_state]
    else:
        keep = order
    lines = []
    for n in keep:
        st = merged[n]
        lines.append(("$" if st.is_state else "") + n + " = " + _ast_to_source(st.ast))
    return "\n".join(lines) + "\n"


def _refs_in(ast) -> Set[str]:
    refs: Set[str] = set()
    def walk(a):
        if not isinstance(a, tuple) or not a:
            return
        if a[0] == "ref":
            refs.add(a[1]); return
        for x in a[1:]:
            if isinstance(x, tuple):
                walk(x)
            elif isinstance(x, list):
                for y in x:
                    if isinstance(y, tuple):
                        walk(y)
                    elif isinstance(y, list):
                        for z in y:
                            if isinstance(z, tuple):
                                walk(z)
    walk(ast)
    return refs


def _state_deps_in(ast) -> Set[str]:
    deps: Set[str] = set()
    def walk(a):
        if not isinstance(a, tuple) or not a:
            return
        if a[0] == "state":
            deps.add(a[1]); return
        for x in a[1:]:
            if isinstance(x, tuple):
                walk(x)
            elif isinstance(x, list):
                for y in x:
                    if isinstance(y, tuple):
                        walk(y)
                    elif isinstance(y, list):
                        for z in y:
                            if isinstance(z, tuple):
                                walk(z)
    walk(ast)
    return deps


def _ast_to_source(ast) -> str:
    kind = ast[0]
    if kind == "lit":
        v = ast[1]
        if v is None: return "null"
        if v is True: return "true"
        if v is False: return "false"
        if isinstance(v, str): return '"' + v.replace("\\", "\\\\").replace('"', '\\"') + '"'
        return repr(v)
    if kind == "ref": return ast[1]
    if kind == "state": return "$" + ast[1]
    if kind == "list": return "[" + ", ".join(_ast_to_source(x) for x in ast[1]) + "]"
    if kind == "obj":
        return "{" + ", ".join(f"{k}: {_ast_to_source(v)}" for k, v in ast[1]) + "}"
    if kind == "call":
        return f"{ast[1]}(" + ", ".join(_ast_to_source(x) for x in ast[2]) + ")"
    if kind == "builtin":
        return f"@{ast[1]}(" + ", ".join(_ast_to_source(x) for x in ast[2]) + ")"
    if kind == "action":
        if ast[1] == "Action":
            return "Action(" + ", ".join(_ast_to_source(x) for x in ast[2]) + ")"
        return f"@{ast[1]}(" + ", ".join(_ast_to_source(x) for x in ast[2]) + ")"
    if kind == "bin": return f"({_ast_to_source(ast[2])} {ast[1]} {_ast_to_source(ast[3])})"
    if kind == "un": return f"{ast[1]}{_ast_to_source(ast[2])}"
    if kind == "cond":
        return f"({_ast_to_source(ast[1])} ? {_ast_to_source(ast[2])} : {_ast_to_source(ast[3])})"
    if kind == "member": return f"{_ast_to_source(ast[1])}.{ast[2]}"
    if kind == "index": return f"{_ast_to_source(ast[1])}[{_ast_to_source(ast[2])}]"
    return "null"


# ---------------------------------------------------------------- evaluator

class Evaluator:
    """Evaluates statements against state + query data. Collects errors,
    never raises out of :meth:`evaluate_root`."""

    def __init__(self, result: ParseResult, state: Dict[str, Any],
                 query_values: Optional[Dict[str, Any]] = None,
                 custom_functions: Optional[Dict[str, Callable]] = None,
                 custom_actions=None):
        self.result = result
        self.state = state
        self.query_values = query_values or {}
        self.custom = custom_functions or {}
        self.custom_actions = set(custom_actions or ())
        self.errors: List[Dict[str, Any]] = list(result.errors)
        self.unresolved: Set[str] = set()
        self._cache: Dict[str, Any] = {}
        self._visiting: Set[str] = set()
        self._stmt: Optional[str] = None

    # -- entry ----------------------------------------------------------
    def evaluate_root(self):
        if self.result.root_name is None:
            if self.result.statements:
                self.errors.append(_err("no-root", message="no usable entry statement",
                                        hint="add a 'root = …' statement"))
            return None
        value = self._eval_statement(self.result.root_name)
        return None if value is UNRESOLVED else value

    def orphaned(self) -> List[str]:
        if self.result.root_name is None:
            return []
        reachable: Set[str] = set()
        def visit(n):
            if n in reachable or n not in self.result.statements:
                return
            reachable.add(n)
            for ref in _refs_in(self.result.statements[n].ast):
                visit(ref)
        visit(self.result.root_name)
        return [n for n in self.result.order
                if n not in reachable and not self.result.statements[n].is_state]

    # -- statements -----------------------------------------------------
    def _eval_statement(self, name: str):
        if name in self._cache:
            return self._cache[name]
        stmt = self.result.statements.get(name)
        if stmt is None:
            self.unresolved.add(name)
            return UNRESOLVED
        if stmt.kind in ("query", "mutation"):
            value = self.query_values.get(name, self._query_default(stmt))
            self._cache[name] = value
            return value
        if name in self._visiting:            # reference cycle
            self.errors.append(_err("runtime-error", statement=name,
                                    message=f"circular reference to {name!r}"))
            return None
        self._visiting.add(name)
        prev, self._stmt = self._stmt, name
        try:
            value = self.eval(stmt.ast, {})
        except Exception as exc:              # noqa: BLE001 - error model
            self.errors.append(_err("runtime-error", statement=name, message=str(exc)))
            value = None
        finally:
            self._stmt = prev
            self._visiting.discard(name)
        self._cache[name] = value
        return value

    def _query_default(self, stmt: Statement):
        if stmt.kind == "mutation":
            return {"status": "idle", "data": None, "error": None}
        args = stmt.ast[2]
        if len(args) >= 3:
            try:
                return self.eval(args[2], {})
            except Exception:
                return None
        return None

    # -- expressions ----------------------------------------------------
    def eval(self, ast, env: Dict[str, Any], binding_ok: bool = False):
        kind = ast[0]
        if kind == "lit":
            return ast[1]
        if kind == "state":
            if binding_ok:
                return Binding(ast[1])
            return self.state.get(ast[1])
        if kind == "ref":
            if ast[1] in env:
                return env[ast[1]]
            return self._eval_statement(ast[1])
        if kind == "list":
            out = []
            for item in ast[1]:
                v = self.eval(item, env)
                if v is UNRESOLVED:
                    continue                  # left out of lists
                if v is None and item[0] == "call":
                    continue                  # dropped component
                out.append(v)
            return out
        if kind == "obj":
            return {k: (None if (v := self.eval(a, env)) is UNRESOLVED else v)
                    for k, a in ast[1]}
        if kind == "un":
            v = self.eval(ast[2], env)
            if v is UNRESOLVED:
                return UNRESOLVED
            if ast[1] == "!":
                return not _truthy(v)
            return -v if isinstance(v, (int, float)) and not isinstance(v, bool) else None
        if kind == "cond":
            c = self.eval(ast[1], env)
            if c is UNRESOLVED:
                return UNRESOLVED
            return self.eval(ast[2] if _truthy(c) else ast[3], env)
        if kind == "bin":
            return self._bin(ast, env)
        if kind == "member":
            return self._member(self.eval(ast[1], env), ast[2])
        if kind == "index":
            base = self.eval(ast[1], env)
            idx = self.eval(ast[2], env)
            return self._index(base, idx)
        if kind == "builtin":
            return self._builtin(ast[1], ast[2], env)
        if kind == "action":
            return ActionValue(ast[1], list(ast[2]), self._stmt)
        if kind == "call":
            return self._call(ast[1], ast[2], env)
        return None

    def _bin(self, ast, env):
        _, op, last, rast = ast
        if op == "&&":
            left = self.eval(last, env)
            if left is UNRESOLVED:
                return UNRESOLVED
            return self.eval(rast, env) if _truthy(left) else left
        if op == "||":
            left = self.eval(last, env)
            if left is UNRESOLVED:
                return UNRESOLVED
            return left if _truthy(left) else self.eval(rast, env)
        left, right = self.eval(last, env), self.eval(rast, env)
        if left is UNRESOLVED or right is UNRESOLVED:
            return UNRESOLVED
        try:
            if op == "+":
                if isinstance(left, str) or isinstance(right, str):
                    return _to_str(left) + _to_str(right)
                if isinstance(left, list) and isinstance(right, list):
                    return left + right
                return left + right
            if op == "-": return left - right
            if op == "*": return left * right
            if op == "/": return left / right if right else None
            if op == "%": return left % right if right else None
            if op == "==": return left == right
            if op == "!=": return left != right
            if op == "<": return left < right
            if op == ">": return left > right
            if op == "<=": return left <= right
            if op == ">=": return left >= right
        except TypeError:
            self.errors.append(_err("type-mismatch", statement=self._stmt,
                                    message=f"cannot apply {op} to {type(left).__name__} and {type(right).__name__}"))
            return None
        return None

    def _member(self, base, field_name):
        if base is UNRESOLVED:
            return UNRESOLVED
        if base is None:
            return None
        if isinstance(base, list):
            if field_name == "length":
                return len(base)
            return [self._member(item, field_name) for item in base]  # projection
        if isinstance(base, dict):
            return base.get(field_name)
        if isinstance(base, str) and field_name == "length":
            return len(base)
        return getattr(base, field_name, None)

    def _index(self, base, idx):
        if base is UNRESOLVED or idx is UNRESOLVED:
            return UNRESOLVED
        try:
            if isinstance(base, (list, str)) and isinstance(idx, (int, float)):
                i = int(idx)
                return base[i] if -len(base) <= i < len(base) else None
            if isinstance(base, dict):
                return base.get(idx)
        except Exception:
            return None
        return None

    def _call(self, name, arg_asts, env):
        if name in ("Query", "Mutation"):
            self.errors.append(_err("inline-reserved", statement=self._stmt, component=name,
                                    message=f"{name} must be the whole right-hand side of a statement",
                                    hint=f"move {name}(…) to its own statement"))
            return None
        if name not in KNOWN_COMPONENTS:
            self.errors.append(_err("unknown-component", statement=self._stmt, component=name,
                                    message=f"component {name!r} is not in the library",
                                    hint="check the component name"))
            return UNRESOLVED               # dropped, rest renders
        bindable = name in BINDABLE_COMPONENTS
        args = []
        for a in arg_asts:
            v = self.eval(a, env, binding_ok=bindable)
            args.append(None if v is UNRESOLVED else v)
        lo, hi = KNOWN_COMPONENTS[name]
        if len(args) > hi:
            self.errors.append(_err("excess-args", statement=self._stmt, component=name,
                                    message=f"{name} takes at most {hi} arguments, got {len(args)}"))
            args = args[:hi]
        if len(args) < lo or (lo and all(a is None for a in args[:lo])):
            self.errors.append(_err("missing-required", statement=self._stmt, component=name,
                                    message=f"{name} is missing a required argument"))
            if len(args) < lo:
                return UNRESOLVED
        return Node(name, args, self._stmt)

    # -- built-ins --------------------------------------------------------
    def _builtin(self, name, arg_asts, env):
        if name == "Each":
            if len(arg_asts) < 3:
                return []
            lst = self.eval(arg_asts[0], env)
            var = self.eval(arg_asts[1], env)
            if lst is UNRESOLVED:
                return UNRESOLVED
            if not isinstance(lst, list) or not isinstance(var, str):
                return []
            out = []
            for item in lst:
                sub = dict(env); sub[var] = item
                v = self.eval(arg_asts[2], sub)
                if v is not UNRESOLVED and v is not None:
                    out.append(v)
            return out
        args = [self.eval(a, env) for a in arg_asts]
        if any(a is UNRESOLVED for a in args):
            return UNRESOLVED
        if name in self.custom:
            try:
                return self.custom[name](*args)
            except Exception as exc:
                self.errors.append(_err("runtime-error", statement=self._stmt,
                                        message=f"@{name} failed: {exc}"))
                return None
        if name not in BUILTINS:
            if name in self.custom_actions:
                return ActionValue(name, list(arg_asts), self._stmt)
            self.errors.append(_err("unknown-function", statement=self._stmt,
                                    message=f"unknown function @{name}",
                                    hint="built-ins start with @; check the name"))
            return None
        try:
            return _run_builtin(name, args)
        except Exception as exc:
            self.errors.append(_err("runtime-error", statement=self._stmt,
                                    message=f"@{name} failed: {exc}"))
            return None


def _truthy(v) -> bool:
    return bool(v)


def _to_str(v) -> str:
    if v is None:
        return ""
    if v is True:
        return "true"
    if v is False:
        return "false"
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


def _nums(v):
    if isinstance(v, list):
        return [x for x in v if isinstance(x, (int, float)) and not isinstance(x, bool)]
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return [v]
    return []


def _run_builtin(name, args):
    if name == "Count":
        v = args[0] if args else None
        return len(v) if isinstance(v, (list, str, dict)) else 0
    if name in ("Sum", "Avg", "Min", "Max"):
        nums = _nums(args[0] if args else None)
        if not nums:
            return 0 if name == "Sum" else None
        if name == "Sum": return sum(nums)
        if name == "Avg": return sum(nums) / len(nums)
        if name == "Min": return min(nums)
        return max(nums)
    if name == "First":
        v = args[0] if args else None
        return v[0] if isinstance(v, list) and v else None
    if name == "Last":
        v = args[0] if args else None
        return v[-1] if isinstance(v, list) and v else None
    if name == "Filter":
        lst, fld, op, val = (args + [None] * 4)[:4]
        if not isinstance(lst, list):
            return []
        def keep(item):
            cell = item.get(fld) if isinstance(item, dict) else item
            try:
                if op == "==": return cell == val
                if op == "!=": return cell != val
                if op == ">": return cell > val
                if op == "<": return cell < val
                if op == ">=": return cell >= val
                if op == "<=": return cell <= val
                if op == "contains":
                    return val in cell if cell is not None else False
            except TypeError:
                return False
            return False
        return [x for x in lst if keep(x)]
    if name == "Sort":
        lst = args[0] if args else []
        fld = args[1] if len(args) > 1 else None
        desc = len(args) > 2 and args[2] == "desc"
        if not isinstance(lst, list):
            return []
        def key(item):
            v = item.get(fld) if isinstance(item, dict) and fld else item
            return (v is None, v)
        try:
            return sorted(lst, key=key, reverse=desc)
        except TypeError:
            return sorted(lst, key=lambda x: str(key(x)), reverse=desc)
    if name == "Round":
        n = args[0] if args else 0
        d = int(args[1]) if len(args) > 1 and isinstance(args[1], (int, float)) else 0
        return round(float(n), d) if isinstance(n, (int, float)) else None
    if name == "Abs":
        return abs(args[0]) if args and isinstance(args[0], (int, float)) else None
    if name == "Floor":
        return math.floor(args[0]) if args and isinstance(args[0], (int, float)) else None
    if name == "Ceil":
        return math.ceil(args[0]) if args and isinstance(args[0], (int, float)) else None
    return None
