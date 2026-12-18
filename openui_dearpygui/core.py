"""Headless Renderer core: streaming feed, $state, actions, queries.

The Dear PyGui layer (``dpg.py``) sits on top of this; everything here is
pure stdlib and testable without a display.
"""
from __future__ import annotations

import time
import webbrowser
from typing import Any, Callable, Dict, List, Optional, Set

from .lang import (ActionValue, Evaluator, Node, ParseResult, _err,
                   _state_deps_in, parse_program)

__all__ = ["Renderer"]


class Renderer:
    """Stream an OpenUI Lang program in, get an evaluated node tree out.

    >>> r = Renderer(on_action=print)
    >>> r.feed('root = Card([t])\\nt = TextContent("hi")')
    >>> tree = r.close()

    ``tool_provider`` runs Query/Mutation tools: either a callable
    ``(tool_name, args_dict) -> data`` or a dict of ``name -> callable``.
    Queries run when the stream closes, again when a ``$variable`` written
    directly in their args changes, and on ``refreshSeconds`` via
    :meth:`tick` (call it from your frame loop; the Dear PyGui demo does).
    """

    def __init__(self, on_action: Optional[Callable[[Dict[str, Any]], None]] = None,
                 tool_provider=None,
                 custom_functions: Optional[Dict[str, Callable]] = None,
                 custom_actions=None,
                 open_urls: bool = False):
        self.on_action = on_action
        self.tool_provider = tool_provider
        self.custom_functions = custom_functions or {}
        self.custom_actions = set(custom_actions or ())
        self.open_urls = open_urls

        self._buffer = ""
        self._closed = False
        self._result: Optional[ParseResult] = None
        self.tree = None
        self.errors: List[Dict[str, Any]] = []
        self.unresolved: Set[str] = set()
        self.orphaned: List[str] = []

        self.state: Dict[str, Any] = {}
        self._state_defaults: Dict[str, Any] = {}
        self._declared_seen: Set[str] = set()
        self._user_touched: Set[str] = set()

        self._query_values: Dict[str, Any] = {}
        self._query_deps: Dict[str, Set[str]] = {}
        self._query_refresh: Dict[str, float] = {}
        self._query_last_run: Dict[str, float] = {}
        self._mutation_values: Dict[str, Any] = {}
        self._listeners: List[Callable[[], None]] = []

    # ------------------------------------------------------------ streaming
    def feed(self, chunk: str):
        """Feed a streamed chunk; partial programs render (spec)."""
        self._buffer += chunk
        self._closed = False
        return self._reparse(streaming=True)

    def close(self):
        """End the stream: final parse, then queries run."""
        self._closed = True
        tree = self._reparse(streaming=False)
        self._run_all_queries()
        return self._reevaluate()

    def set_program(self, text: str):
        """Replace the whole program (demo replay / example switch)."""
        self.reset()
        self.feed(text)
        return self.close()

    def reset(self):
        self._buffer = ""
        self._closed = False
        self.tree = None
        self.errors, self.unresolved, self.orphaned = [], set(), []
        self.state, self._state_defaults = {}, {}
        self._declared_seen, self._user_touched = set(), set()
        self._query_values, self._query_deps = {}, {}
        self._query_refresh, self._query_last_run = {}, {}
        self._mutation_values = {}

    @property
    def streaming(self) -> bool:
        return not self._closed

    def add_listener(self, fn: Callable[[], None]):
        """Called after every re-evaluation (UI rebuild hook)."""
        self._listeners.append(fn)

    # ------------------------------------------------------------ state
    def set_state(self, name: str, value: Any, from_user: bool = True):
        if from_user:
            self._user_touched.add(name)
        if self.state.get(name, object()) == value:
            return
        self.state[name] = value
        if self._closed:
            for qname, deps in list(self._query_deps.items()):
                if name in deps:
                    self._run_query(qname)
        self._reevaluate()

    def get_state(self, name: str, default=None):
        return self.state.get(name, default)

    # ------------------------------------------------------------ queries
    def tick(self, now: Optional[float] = None) -> bool:
        """Run due refreshSeconds queries. Returns True if any ran.
        Call from the host frame loop — this is what makes a live
        dashboard poll without re-streaming."""
        if not self._closed:
            return False
        now = time.monotonic() if now is None else now
        ran = False
        for name, interval in list(self._query_refresh.items()):
            if interval and now - self._query_last_run.get(name, 0) >= interval:
                self._run_query(name, now=now)
                ran = True
        if ran:
            self._reevaluate()
        return ran

    def _call_tool(self, tool: str, args: Dict[str, Any]):
        tp = self.tool_provider
        if tp is None:
            raise LookupError(f"no tool_provider registered for {tool!r}")
        if isinstance(tp, dict):
            fn = tp.get(tool)
            if fn is None:
                raise LookupError(f"tool {tool!r} not found")
            return fn(args)
        return tp(tool, args)

    def _query_spec(self, stmt):
        """(tool, args_dict, defaults, refresh, deps) evaluated now."""
        ev = Evaluator(self._result, self.state, self._all_values(),
                       self.custom_functions, self.custom_actions)
        arg_asts = stmt.ast[2]
        tool = ev.eval(arg_asts[0], {}) if arg_asts else None
        args = ev.eval(arg_asts[1], {}) if len(arg_asts) > 1 else {}
        defaults = ev.eval(arg_asts[2], {}) if len(arg_asts) > 2 else None
        refresh = ev.eval(arg_asts[3], {}) if len(arg_asts) > 3 else None
        deps = _state_deps_in(arg_asts[1]) if len(arg_asts) > 1 else set()
        return tool, (args if isinstance(args, dict) else {}), defaults, refresh, deps

    def _all_values(self):
        merged = dict(self._query_values)
        merged.update(self._mutation_values)
        return merged

    def _run_all_queries(self):
        if not self._result:
            return
        for name in self._result.order:
            stmt = self._result.statements[name]
            if stmt.kind == "query":
                self._run_query(name)
            elif stmt.kind == "mutation":
                self._mutation_values.setdefault(
                    name, {"status": "idle", "data": None, "error": None})

    def _run_query(self, name: str, now: Optional[float] = None):
        stmt = self._result.statements.get(name) if self._result else None
        if stmt is None or stmt.kind != "query":
            return False
        tool, args, defaults, refresh, deps = self._query_spec(stmt)
        self._query_deps[name] = deps
        if isinstance(refresh, (int, float)) and refresh > 0:
            self._query_refresh[name] = float(refresh)
        self._query_last_run[name] = time.monotonic() if now is None else now
        if not isinstance(tool, str):
            self.errors.append(_err("tool-not-found", statement=name,
                                    message="Query tool name must be a string"))
            self._query_values.setdefault(name, defaults)
            return False
        try:
            self._query_values[name] = self._call_tool(tool, args)
            return True
        except LookupError as exc:
            self.errors.append(_err("tool-not-found", statement=name, message=str(exc)))
        except Exception as exc:  # noqa: BLE001
            self.errors.append(_err("tool-error", statement=name, message=str(exc)))
        self._query_values.setdefault(name, defaults)   # keep defaults
        return False

    def _run_mutation(self, name: str) -> bool:
        stmt = self._result.statements.get(name) if self._result else None
        if stmt is None:
            self.errors.append(_err("tool-not-found", statement=name,
                                    message=f"@Run target {name!r} not found"))
            return False
        if stmt.kind == "query":
            ok = self._run_query(name)
            self._reevaluate()
            return ok
        if stmt.kind != "mutation":
            return False
        ev = Evaluator(self._result, self.state, self._all_values(),
                       self.custom_functions, self.custom_actions)
        arg_asts = stmt.ast[2]
        tool = ev.eval(arg_asts[0], {}) if arg_asts else None
        args = ev.eval(arg_asts[1], {}) if len(arg_asts) > 1 else {}
        self._mutation_values[name] = {"status": "loading", "data": None, "error": None}
        try:
            data = self._call_tool(tool, args if isinstance(args, dict) else {})
            self._mutation_values[name] = {"status": "success", "data": data, "error": None}
            return True
        except LookupError as exc:
            self.errors.append(_err("tool-not-found", statement=name, message=str(exc)))
            self._mutation_values[name] = {"status": "error", "data": None, "error": str(exc)}
        except Exception as exc:  # noqa: BLE001
            self.errors.append(_err("tool-error", statement=name, message=str(exc)))
            self._mutation_values[name] = {"status": "error", "data": None, "error": str(exc)}
        return False

    # ------------------------------------------------------------ actions
    def execute_action(self, action, form_name=None, form_state=None) -> bool:
        """Run an ActionValue (or list of them) in order. A failed
        mutation stops the rest (spec)."""
        if action is None:
            return True
        if isinstance(action, list):
            for item in action:
                if not self.execute_action(item, form_name, form_state):
                    return False
            return True
        if not isinstance(action, ActionValue):
            return True
        ev = Evaluator(self._result, self.state, self._all_values(),
                       self.custom_functions, self.custom_actions) \
            if self._result else None

        def val(ast):
            return ev.eval(ast, {}) if ev else None

        name, args = action.name, action.arg_asts
        if name == "Action":
            inner = val(args[0]) if args else []
            return self.execute_action(inner, form_name, form_state)
        if name == "Set":
            if len(args) >= 2 and args[0][0] == "state":
                self.set_state(args[0][1], val(args[1]), from_user=False)
                self._user_touched.add(args[0][1])
            return True
        if name == "Reset":
            for a in args:
                if a[0] == "state":
                    self._user_touched.discard(a[1])
                    self.state[a[1]] = self._state_defaults.get(a[1])
            self._reevaluate()
            return True
        if name == "Run":
            if args and args[0][0] == "ref":
                ok = self._run_mutation(args[0][1])
                self._reevaluate()
                return ok
            return False
        if name == "ToAssistant":
            event = {"type": "continue_conversation",
                     "humanFriendlyMessage": val(args[0]) if args else "",
                     "params": {"context": val(args[1]) if len(args) > 1 else {}},
                     "formName": form_name,
                     "formState": form_state if form_state is not None else dict(self.state)}
            self._emit(event)
            return True
        if name == "OpenUrl":
            url = val(args[0]) if args else ""
            self._emit({"type": "open_url", "params": {"url": url},
                        "formName": form_name, "formState": form_state})
            if self.open_urls and isinstance(url, str) and url.startswith(("http://", "https://")):
                webbrowser.open(url)
            return True
        # custom action -> host
        self._emit({"type": "custom_action", "name": name,
                    "params": [val(a) for a in args],
                    "formName": form_name, "formState": form_state})
        return True

    def _emit(self, event: Dict[str, Any]):
        if self.on_action:
            self.on_action(event)

    # ------------------------------------------------------------ internals
    def _reparse(self, streaming: bool):
        self._result = parse_program(self._buffer, streaming=streaming)
        self._apply_state_declarations()
        return self._reevaluate()

    def _apply_state_declarations(self):
        """$name = value declares a default. Reparsing never overwrites a
        value the user (or an action) entered."""
        if not self._result:
            return
        for name in self._result.order:
            stmt = self._result.statements[name]
            if not stmt.is_state:
                continue
            ev = Evaluator(self._result, self.state, self._all_values(),
                           self.custom_functions, self.custom_actions)
            try:
                default = ev.eval(stmt.ast, {})
            except Exception:
                default = None
            self._state_defaults[name] = default
            if name not in self._declared_seen:
                self._declared_seen.add(name)
                if name not in self._user_touched:
                    self.state[name] = default

    def _reevaluate(self):
        if not self._result:
            self.tree = None
            return None
        ev = Evaluator(self._result, self.state, self._all_values(),
                       self.custom_functions, self.custom_actions)
        self.tree = ev.evaluate_root()
        # keep query/tool errors accumulated outside evaluation
        tool_errors = [e for e in self.errors
                       if e["code"] in ("tool-not-found", "tool-error", "mcp-error")]
        self.errors = ev.errors + [e for e in tool_errors if e not in ev.errors]
        if not self._closed:
            # incomplete/unresolved are normal while streaming; no-root
            # only becomes an error at close
            self.errors = [e for e in self.errors if e["code"] != "no-root"]
        self.unresolved = set(ev.unresolved)
        self.orphaned = ev.orphaned()
        for fn in list(self._listeners):
            fn()
        return self.tree
