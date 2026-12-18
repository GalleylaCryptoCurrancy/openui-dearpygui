"""Dear PyGui mapping for OpenUI Lang node trees.

Rebuild strategy: the evaluated tree is re-rendered into a container
whenever the core Renderer re-evaluates (stream chunk, state change,
query refresh). Rebuilds are deferred to :meth:`DearPyGuiView.pump`,
called once per frame by the host loop, so callbacks never delete the
widget that fired them. Input values live in ``$state`` (bound) or a
path-keyed cache (unbound), so re-parsing/rebuilding never loses what
the user typed.
"""
from __future__ import annotations

import math
import os
import re
import tempfile
import urllib.request
from typing import Any, Callable, Dict, List, Optional

import dearpygui.dearpygui as dpg

from .core import Renderer
from .lang import ActionValue, Binding, Node

__all__ = ["DearPyGuiView", "SUPPORTED_COMPONENTS"]


# ---------------------------------------------------------------- helpers

def _is_node(v):
    return isinstance(v, Node)


def _children(node: Node) -> List[Any]:
    """First list arg that holds nodes/strings, else node args."""
    for a in node.args:
        if isinstance(a, list) and any(_is_node(x) or isinstance(x, str) for x in a):
            return a
    return [a for a in node.args if _is_node(a)]


def _strings(node: Node) -> List[str]:
    return [a for a in node.args if isinstance(a, str)]


def _binding(node: Node) -> Optional[Binding]:
    for a in node.args:
        if isinstance(a, Binding):
            return a
    return None


def _action(node: Node):
    for a in node.args:
        if isinstance(a, ActionValue):
            return a
        if isinstance(a, list) and a and all(isinstance(x, ActionValue) for x in a):
            return a
    return None


def _fmt(v) -> str:
    if v is None:
        return ""
    if v is True:
        return "true"
    if v is False:
        return "false"
    if isinstance(v, float):
        return f"{int(v):,}" if v.is_integer() else f"{v:,.2f}".rstrip("0").rstrip(".")
    if isinstance(v, int):
        return f"{v:,}"
    if isinstance(v, Node):
        s = _strings(v)
        return s[0] if s else v.name
    if isinstance(v, list):
        return ", ".join(_fmt(x) for x in v)
    if isinstance(v, dict):
        return ", ".join(f"{k}: {_fmt(x)}" for k, x in v.items())
    return str(v)


def _options(node: Node) -> List[tuple]:
    """[(value, label)] from SelectItem/Option nodes or plain strings."""
    out = []
    for a in node.args:
        if isinstance(a, list):
            for item in a:
                if _is_node(item) and item.name in ("SelectItem", "Option", "Tag"):
                    s = [x for x in item.args if x is not None]
                    if len(s) >= 2:
                        out.append((str(s[0]), str(s[1])))
                    elif s:
                        out.append((str(s[0]), str(s[0])))
                elif isinstance(item, (str, int, float)):
                    out.append((str(item), str(item)))
                elif isinstance(item, dict):
                    out.append((str(item.get("value", "")), str(item.get("label", item.get("value", "")))))
    return out


# ---------------------------------------------------------------- view

class DearPyGuiView:
    """Renders a :class:`Renderer` tree into a Dear PyGui container."""

    def __init__(self, renderer: Renderer, parent, fetch_images: bool = False):
        self.renderer = renderer
        self.parent = parent
        self.fetch_images = fetch_images
        self._dirty = True
        self._suppress = False
        self._counter = 0
        self._cache: Dict[str, Any] = {}        # unbound input values
        self._form_state: Dict[str, Dict[str, Any]] = {}
        self._textures: Dict[str, Any] = {}
        renderer.add_listener(self._mark_dirty)

    def _mark_dirty(self):
        if not self._suppress:
            self._dirty = True

    def _tag(self, prefix="w"):
        self._counter += 1
        return f"oui_{prefix}_{self._counter}"

    def pump(self):
        """Rebuild if needed. Call once per frame."""
        if not self._dirty:
            return False
        self._dirty = False
        if dpg.does_item_exist(self.parent):
            dpg.delete_item(self.parent, children_only=True)
        self._counter = 0
        tree = self.renderer.tree
        if tree is None:
            dpg.add_text("(waiting for program…)", parent=self.parent)
        else:
            self._render(tree, self.parent, "root", form=None)
        return True

    # -- value plumbing ---------------------------------------------------
    def _value(self, node, key, default):
        b = _binding(node)
        if b:
            v = self.renderer.get_state(b.name)
            return default if v is None else v
        return self._cache.get(key, default)

    def _write(self, node, key, value, form=None, field=None, rebuild=True):
        self._cache[key] = value
        if form and field:
            self._form_state.setdefault(form, {})[field] = value
        b = _binding(node)
        if b:
            self._suppress = not rebuild
            try:
                self.renderer.set_state(b.name, value, from_user=True)
            finally:
                self._suppress = False
        if rebuild:
            self._dirty = True

    def _fire(self, node, form=None):
        action = _action(node)
        if action is not None:
            self.renderer.execute_action(
                action, form_name=form,
                form_state=dict(self._form_state.get(form, {})) if form else None)
            self._dirty = True

    # -- main dispatch ------------------------------------------------------
    def _render(self, value, parent, path, form=None):
        if value is None or isinstance(value, Binding):
            return
        if isinstance(value, list):
            for i, item in enumerate(value):
                self._render(item, parent, f"{path}[{i}]", form)
            return
        if isinstance(value, (str, int, float, bool)):
            dpg.add_text(_fmt(value), parent=parent, wrap=0)
            return
        if not _is_node(value):
            dpg.add_text(_fmt(value), parent=parent, wrap=0)
            return
        handler = _HANDLERS.get(value.name)
        if handler is None:
            # unknown components are dropped by the evaluator; helpers
            # that reach here render their children/text
            for child in _children(value):
                self._render(child, parent, path + "/" + value.name, form)
            return
        handler(self, value, parent, path, form)

    def _render_children(self, node, parent, path, form=None):
        for i, child in enumerate(_children(node)):
            self._render(child, parent, f"{path}/{node.name}[{i}]", form)


# ---------------------------------------------------------------- handlers
# Each: fn(view, node, parent, path, form)

def _stack(view, node, parent, path, form):
    direction = next((a for a in node.args if a in ("row", "column", "horizontal", "vertical")), None)
    if direction in ("row", "horizontal"):
        with dpg.group(parent=parent, horizontal=True):
            view._render_children(node, dpg.last_item(), path, form)
    else:
        view._render_children(node, parent, path, form)


def _card(view, node, parent, path, form):
    title = next((a for a in node.args if isinstance(a, str)), None)
    with dpg.group(parent=parent):
        grp = dpg.last_item()
        if title:
            dpg.add_text(title, parent=grp)
            dpg.add_separator(parent=grp)
        view._render_children(node, grp, path, form)
        dpg.add_separator(parent=grp)


def _card_header(view, node, parent, path, form):
    s = _strings(node)
    if s:
        dpg.add_text(s[0], parent=parent)
    if len(s) > 1:
        dpg.add_text(s[1], parent=parent, color=(160, 160, 160))
    dpg.add_separator(parent=parent)


def _text(view, node, parent, path, form):
    parts = [a for a in node.args if isinstance(a, (str, int, float)) and not isinstance(a, bool)]
    # variant strings like "heading"/"small" are not content
    variants = {"heading", "title", "subtitle", "body", "small", "caption",
                "large", "medium", "bold", "muted", "primary", "secondary"}
    content = [p for p in parts if not (isinstance(p, str) and p in variants and len(parts) > 1)]
    dpg.add_text(_fmt(content[0]) if content else "", parent=parent, wrap=0)


def _markdown(view, node, parent, path, form):
    s = _strings(node)
    text = s[0] if s else ""
    for line in text.splitlines():
        line = re.sub(r"\*\*(.+?)\*\*", r"\1", line)
        line = re.sub(r"`([^`]+)`", r"\1", line)
        heading = re.match(r"^(#{1,6})\s+(.*)$", line)
        if heading:
            dpg.add_text(heading.group(2), parent=parent, wrap=0)
        elif line.strip():
            dpg.add_text(line, parent=parent, wrap=0)


def _button(view, node, parent, path, form):
    s = _strings(node)
    label = s[0] if s else "Button"
    dpg.add_button(label=label, parent=parent,
                   callback=lambda: view._fire(node, form))


def _buttons(view, node, parent, path, form):
    kids = _children(node)
    with dpg.group(parent=parent, horizontal=True):
        grp = dpg.last_item()
        if kids and all(_is_node(k) for k in kids):
            for i, k in enumerate(kids):
                view._render(k, grp, f"{path}/Buttons[{i}]", form)
        else:
            for label in _strings(node):
                dpg.add_button(label=label, parent=grp)


def _label(view, node, parent, path, form):
    s = _strings(node)
    dpg.add_text(s[0] if s else "", parent=parent)


def _separator(view, node, parent, path, form):
    dpg.add_separator(parent=parent)


def _spacer(view, node, parent, path, form):
    nums = [a for a in node.args if isinstance(a, (int, float))]
    dpg.add_spacer(parent=parent, height=int(nums[0]) if nums else 8)


def _tag(view, node, parent, path, form):
    s = _strings(node)
    dpg.add_button(label=f" {s[0] if s else ''} ", parent=parent, enabled=False)


def _tag_block(view, node, parent, path, form):
    with dpg.group(parent=parent, horizontal=True):
        grp = dpg.last_item()
        for i, child in enumerate(_children(node)):
            if isinstance(child, str):
                dpg.add_button(label=f" {child} ", parent=grp, enabled=False)
            else:
                view._render(child, grp, f"{path}/TagBlock[{i}]", form)


def _chips(view, node, parent, path, form):
    opts = _options(node) or [(s, s) for s in _strings(node)]
    key = path + "/Chips"
    current = view._value(node, key, None)
    with dpg.group(parent=parent, horizontal=True):
        grp = dpg.last_item()
        for value, label in opts:
            mark = "[x] " if str(current) == value else ""
            dpg.add_button(label=mark + label, parent=grp,
                           callback=lambda v=value: view._write(node, key, v, form))


def _callout(view, node, parent, path, form):
    s = _strings(node)
    variants = {"info", "success", "warning", "error", "danger"}
    texts = [x for x in s if x not in variants]
    variant = next((x for x in s if x in variants), "info")
    colors = {"info": (90, 160, 255), "success": (90, 200, 120),
              "warning": (240, 190, 80), "error": (240, 100, 100),
              "danger": (240, 100, 100)}
    with dpg.child_window(parent=parent, height=30 + 22 * max(1, len(texts)), border=True):
        win = dpg.last_item()
        if texts:
            dpg.add_text(texts[0], parent=win, color=colors[variant], wrap=0)
        for extra in texts[1:]:
            dpg.add_text(extra, parent=win, wrap=0)
        view._render_children(node, win, path, form)


def _metric(view, node, parent, path, form):
    label = next((a for a in node.args if isinstance(a, str)), "")
    nums = [a for a in node.args if isinstance(a, (int, float)) and not isinstance(a, bool)]
    rest = [a for a in node.args if isinstance(a, str) and a != label]
    with dpg.child_window(parent=parent, height=88, border=True, width=210):
        win = dpg.last_item()
        dpg.add_text(label, parent=win, color=(160, 160, 160))
        dpg.add_text(_fmt(nums[0]) if nums else (rest[0] if rest else ""), parent=win)
        delta = nums[1] if len(nums) > 1 else None
        if delta is not None:
            color = (90, 200, 120) if delta >= 0 else (240, 100, 100)
            dpg.add_text(("+" if delta >= 0 else "-") + _fmt(abs(delta)),
                         parent=win, color=color)
        elif len(rest) > 1:
            dpg.add_text(rest[1], parent=win, color=(160, 160, 160))


def _steps(view, node, parent, path, form):
    for i, child in enumerate(_children(node)):
        if _is_node(child):
            s = _strings(child)
            title = s[0] if s else f"Step {i + 1}"
            desc = s[1] if len(s) > 1 else ""
        else:
            title, desc = str(child), ""
        dpg.add_text(f"{i + 1}. {title}", parent=parent, wrap=0)
        if desc:
            dpg.add_text(f"    {desc}", parent=parent, color=(160, 160, 160), wrap=0)


def _code_block(view, node, parent, path, form):
    s = _strings(node)
    code = max(s, key=len) if s else ""
    lang = next((x for x in s if x != code), "")
    with dpg.child_window(parent=parent, height=44 + 20 * max(1, len(code.splitlines())), border=True):
        win = dpg.last_item()
        if lang:
            dpg.add_text(lang, parent=win, color=(160, 160, 160))
        for line in code.splitlines() or [""]:
            dpg.add_text(line if line else " ", parent=win)


def _icon(view, node, parent, path, form):
    s = _strings(node)
    dpg.add_text(f"[{s[0] if s else 'icon'}]", parent=parent)


def _link(view, node, parent, path, form):
    s = _strings(node)
    label = s[0] if s else "link"
    url = s[1] if len(s) > 1 else label
    dpg.add_button(label=label, parent=parent,
                   callback=lambda: view.renderer.execute_action(
                       ActionValue("OpenUrl", [("lit", url)]), form_name=form))


def _progress(view, node, parent, path, form):
    nums = [a for a in node.args if isinstance(a, (int, float))]
    v = nums[0] if nums else 0
    frac = v / 100.0 if v > 1 else float(v)
    dpg.add_progress_bar(parent=parent, default_value=max(0.0, min(1.0, frac)),
                         overlay=f"{frac * 100:.0f}%", width=-1)


# -- inputs ---------------------------------------------------------------

def _field_name(node, fallback):
    s = _strings(node)
    return s[0] if s else fallback


def _validation_error(node, value):
    rules = next((a for a in node.args if isinstance(a, dict)), None)
    if not rules:
        return None
    text = "" if value is None else str(value)
    if rules.get("required") and not text.strip():
        return "required"
    if text and rules.get("email") and not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", text):
        return "invalid email"
    if text and rules.get("url") and not re.match(r"^https?://", text):
        return "invalid url"
    if text and rules.get("numeric") and not re.match(r"^-?\d+(\.\d+)?$", text):
        return "must be numeric"
    if rules.get("minLength") and len(text) < rules["minLength"]:
        return f"min {rules['minLength']} characters"
    if rules.get("maxLength") and len(text) > rules["maxLength"]:
        return f"max {rules['maxLength']} characters"
    if text and rules.get("pattern") and not re.search(str(rules["pattern"]), text):
        return "invalid format"
    return None


def _input(view, node, parent, path, form, multiline=False):
    name = _field_name(node, "input")
    s = _strings(node)
    placeholder = s[1] if len(s) > 1 else ""
    itype = s[2] if len(s) > 2 else "text"
    key = f"{path}/{node.name}:{name}"
    value = view._value(node, key, "")
    if form:
        view._form_state.setdefault(form, {})[name] = value
    dpg.add_text(name, parent=parent, color=(160, 160, 160))
    kwargs = dict(parent=parent, default_value=str(value), hint=placeholder,
                  width=-1, multiline=multiline,
                  password=(itype == "password"),
                  callback=lambda sender, app_data: view._write(
                      node, key, app_data, form, name, rebuild=False))
    if multiline:
        kwargs["height"] = 80
    dpg.add_input_text(**kwargs)
    if key in view._cache:
        err = _validation_error(node, value)
        if err:
            dpg.add_text(err, parent=parent, color=(240, 100, 100))


def _textarea(view, node, parent, path, form):
    _input(view, node, parent, path, form, multiline=True)


def _select(view, node, parent, path, form):
    name = _field_name(node, "select")
    opts = _options(node)
    labels = [label for _, label in opts]
    key = f"{path}/Select:{name}"
    current = view._value(node, key, opts[0][0] if opts else "")
    current_label = next((l for v, l in opts if str(current) == v),
                         labels[0] if labels else "")
    if form:
        view._form_state.setdefault(form, {})[name] = current
    dpg.add_text(name, parent=parent, color=(160, 160, 160))
    def _cb(sender, app_data):
        value = next((v for v, l in opts if l == app_data), app_data)
        view._write(node, key, value, form, name)
    dpg.add_combo(items=labels, default_value=current_label, parent=parent,
                  width=260, callback=_cb)


def _slider(view, node, parent, path, form):
    name = _field_name(node, "slider")
    nums = [a for a in node.args if isinstance(a, (int, float)) and not isinstance(a, bool)]
    lo = nums[0] if len(nums) > 0 else 0
    hi = nums[1] if len(nums) > 1 else 100
    default = nums[2] if len(nums) > 2 else lo
    if lo > hi:
        lo, hi = hi, lo
    key = f"{path}/Slider:{name}"
    value = view._value(node, key, default)
    try:
        value = float(value)
    except (TypeError, ValueError):
        value = float(default)
    if form:
        view._form_state.setdefault(form, {})[name] = value
    dpg.add_text(f"{name}: {_fmt(value)}", parent=parent, color=(160, 160, 160))
    dpg.add_slider_float(parent=parent, default_value=value, min_value=float(lo),
                         max_value=float(hi), width=-1,
                         callback=lambda s, v: view._write(node, key, v, form, name,
                                                           rebuild=False))


def _choice_group(view, node, parent, path, form, kind):
    name = _field_name(node, kind)
    opts = _options(node) or [(s, s) for s in _strings(node)[1:]]
    key = f"{path}/{node.name}:{name}"
    dpg.add_text(name, parent=parent, color=(160, 160, 160))
    if kind == "radio":
        current = view._value(node, key, opts[0][0] if opts else "")
        labels = [l for _, l in opts]
        cur_label = next((l for v, l in opts if str(current) == v),
                         labels[0] if labels else "")
        if form:
            view._form_state.setdefault(form, {})[name] = current
        def _cb(sender, app_data):
            value = next((v for v, l in opts if l == app_data), app_data)
            view._write(node, key, value, form, name)
        dpg.add_radio_button(items=labels, default_value=cur_label,
                             parent=parent, callback=_cb)
        return
    # checkbox / switch: value is a list of selected values
    current = view._value(node, key, [])
    if not isinstance(current, list):
        current = [current]
    selected = [str(x) for x in current]
    if form:
        view._form_state.setdefault(form, {})[name] = list(selected)
    for value, label in opts:
        def _cb(sender, app_data, v=value):
            cur = list(selected)
            if app_data and v not in cur:
                cur.append(v)
            elif not app_data and v in cur:
                cur.remove(v)
            view._write(node, key, cur, form, name)
        if kind == "switch":
            # Dear PyGui has no switch widget; a checkbox is the honest map
            dpg.add_checkbox(label=label, default_value=value in selected,
                             parent=parent, callback=_cb)
        else:
            dpg.add_checkbox(label=label, default_value=value in selected,
                             parent=parent, callback=_cb)


def _date_picker(view, node, parent, path, form):
    name = _field_name(node, "date")
    key = f"{path}/DatePicker:{name}"
    value = view._value(node, key, "")
    if form:
        view._form_state.setdefault(form, {})[name] = value
    dpg.add_text(f"{name} (YYYY-MM-DD)", parent=parent, color=(160, 160, 160))
    dpg.add_input_text(parent=parent, default_value=str(value), hint="2026-12-19",
                       width=-1,
                       callback=lambda s, v: view._write(node, key, v, form, name,
                                                         rebuild=False))


def _option_cards(view, node, parent, path, form):
    opts = _options(node)
    key = path + "/OptionCards"
    current = view._value(node, key, None)
    for value, label in opts:
        mark = "[x] " if str(current) == value else "[ ] "
        dpg.add_button(label=mark + label, parent=parent, width=-1,
                       callback=lambda v=value: view._write(node, key, v, form))


# -- containers -------------------------------------------------------------

def _form(view, node, parent, path, form):
    name = _field_name(node, "form")
    view._form_state.setdefault(name, {})
    with dpg.group(parent=parent):
        view._render_children(node, dpg.last_item(), path, form=name)


def _form_control(view, node, parent, path, form):
    s = _strings(node)
    if s:
        dpg.add_text(s[0], parent=parent)
    view._render_children(node, parent, path, form)


def _tabs(view, node, parent, path, form):
    kids = [k for k in _children(node) if _is_node(k)]
    with dpg.tab_bar(parent=parent):
        bar = dpg.last_item()
        if kids and all(k.name == "Tab" for k in kids):
            for i, tab in enumerate(kids):
                s = _strings(tab)
                with dpg.tab(label=s[0] if s else f"Tab {i + 1}", parent=bar):
                    view._render_children(tab, dpg.last_item(), f"{path}/Tab[{i}]", form)
        else:
            labels = _strings(node)
            for i, kid in enumerate(kids):
                with dpg.tab(label=labels[i] if i < len(labels) else f"Tab {i + 1}",
                             parent=bar):
                    view._render(kid, dpg.last_item(), f"{path}/Tabs[{i}]", form)


def _accordion(view, node, parent, path, form):
    kids = [k for k in _children(node) if _is_node(k)]
    if not kids:
        view._render_children(node, parent, path, form)
        return
    for i, item in enumerate(kids):
        s = _strings(item)
        title = s[0] if s else f"Section {i + 1}"
        with dpg.collapsing_header(label=title, parent=parent, default_open=(i == 0)):
            view._render_children(item, dpg.last_item(), f"{path}/Accordion[{i}]", form)


def _modal(view, node, parent, path, form):
    b = _binding(node)
    if b and not view.renderer.get_state(b.name):
        return
    s = _strings(node)
    with dpg.group(parent=parent):
        win = dpg.last_item()
        if s:
            dpg.add_text(s[0], parent=win)
            dpg.add_separator(parent=win)
        view._render_children(node, win, path, form)
        if b:
            dpg.add_button(label="Close", parent=win,
                           callback=lambda: view._write(node, path + "/Modal", False, form))


def _entity_list(view, node, parent, path, form):
    for i, child in enumerate(_children(node)):
        if _is_node(child):
            s = _strings(child)
            dpg.add_text(s[0] if s else child.name, parent=parent, wrap=0)
            if len(s) > 1:
                dpg.add_text(s[1], parent=parent, color=(160, 160, 160), wrap=0)
            view._render_children(child, parent, f"{path}/Entity[{i}]", form)
        elif isinstance(child, dict):
            title = child.get("title") or child.get("name") or _fmt(child)
            dpg.add_text(str(title), parent=parent, wrap=0)
            sub = child.get("subtitle") or child.get("description")
            if sub:
                dpg.add_text(str(sub), parent=parent, color=(160, 160, 160), wrap=0)
        else:
            dpg.add_text(_fmt(child), parent=parent, wrap=0)
        dpg.add_separator(parent=parent)


# -- tables -----------------------------------------------------------------

def _table_data(node):
    """(headers, rows) from Table(headers, rows) / Table(rows) shapes."""
    lists = [a for a in node.args if isinstance(a, list)]
    if len(lists) >= 2:
        headers = [_fmt(x) for x in lists[0]]
        rows = lists[1]
    elif len(lists) == 1:
        rows = lists[0]
        headers = []
        if rows and isinstance(rows[0], dict):
            headers = list(rows[0].keys())
    else:
        return [], []
    norm = []
    for row in rows:
        if isinstance(row, dict):
            if not headers:
                headers = list(row.keys())
            norm.append([row.get(h) for h in headers])
        elif isinstance(row, list):
            norm.append(list(row))
        else:
            norm.append([row])
    if not headers and norm:
        headers = [f"Column {i + 1}" for i in range(max(len(r) for r in norm))]
    return headers, norm


def _table(view, node, parent, path, form, editable=False):
    headers, rows = _table_data(node)
    if not headers:
        dpg.add_text("(empty table)", parent=parent, color=(160, 160, 160))
        return
    with dpg.table(parent=parent, header_row=True, borders_innerH=True,
                   borders_outerH=True, borders_innerV=True, borders_outerV=True,
                   resizable=True):
        tbl = dpg.last_item()
        for h in headers:
            dpg.add_table_column(label=h, parent=tbl)
        for r, row in enumerate(rows):
            with dpg.table_row(parent=tbl):
                row_item = dpg.last_item()
                for c in range(len(headers)):
                    cell = row[c] if c < len(row) else None
                    if editable:
                        key = f"{path}/EditableTable[{r}][{c}]"
                        value = view._cache.get(key, _fmt(cell))
                        dpg.add_input_text(parent=row_item, default_value=str(value),
                                           width=-1,
                                           callback=lambda s, v, k=key: view._cache.__setitem__(k, v))
                    elif _is_node(cell):
                        view._render(cell, row_item, f"{path}/cell[{r}][{c}]", form)
                    else:
                        dpg.add_text(_fmt(cell), parent=row_item)


def _editable_table(view, node, parent, path, form):
    _table(view, node, parent, path, form, editable=True)


# -- images -------------------------------------------------------------------

def _image(view, node, parent, path, form):
    s = _strings(node)
    src = next((x for x in s if x.startswith(("http://", "https://", "/", "."))), s[0] if s else "")
    alt = next((x for x in s if x != src), "image")
    if view.fetch_images and src.startswith(("http://", "https://")):
        tex = view._textures.get(src)
        if tex is None:
            try:
                fd, tmp = tempfile.mkstemp(suffix=".png")
                os.close(fd)
                urllib.request.urlretrieve(src, tmp)  # noqa: S310 - opt-in
                w, h, _ch, data = dpg.load_image(tmp)
                with dpg.texture_registry():
                    tex = dpg.add_static_texture(w, h, data)
                view._textures[src] = tex
            except Exception:
                tex = False
                view._textures[src] = False
        if tex:
            dpg.add_image(tex, parent=parent)
            return
    with dpg.child_window(parent=parent, height=90, border=True):
        win = dpg.last_item()
        dpg.add_text(f"[image] {alt}", parent=win, color=(160, 160, 160), wrap=0)
        if src:
            dpg.add_text(src, parent=win, color=(120, 120, 120), wrap=0)


def _image_gallery(view, node, parent, path, form):
    for i, child in enumerate(_children(node)):
        if isinstance(child, str):
            _image(view, Node("Image", [child]), parent, f"{path}/Gallery[{i}]", form)
        else:
            view._render(child, parent, f"{path}/Gallery[{i}]", form)


# -- charts -------------------------------------------------------------------

def _chart_data(node):
    """(labels, [(series_name, [values])])"""
    labels, series = [], []
    for a in node.args:
        if isinstance(a, list) and a and all(isinstance(x, str) for x in a):
            labels = list(a)
        elif isinstance(a, list):
            for item in a:
                if _is_node(item) and item.name == "Series":
                    name = next((x for x in item.args if isinstance(x, str)), "series")
                    vals = next((x for x in item.args if isinstance(x, list)), [])
                    series.append((name, [float(v) if isinstance(v, (int, float)) else 0.0
                                          for v in vals]))
                elif isinstance(item, (int, float)):
                    series.append(("value", [float(x) if isinstance(x, (int, float)) else 0.0
                                             for x in a]))
                    break
    return labels, series


def _xy_chart(view, node, parent, path, form, kind):
    labels, series = _chart_data(node)
    title = next((a for a in node.args if isinstance(a, str)), node.name)
    if not series:
        dpg.add_text(f"({node.name}: no data yet)", parent=parent, color=(160, 160, 160))
        return
    with dpg.plot(label=title, parent=parent, height=230, width=-1):
        plot = dpg.last_item()
        dpg.add_plot_legend(parent=plot)
        x_axis = dpg.add_plot_axis(dpg.mvXAxis, label="", parent=plot)
        y_axis = dpg.add_plot_axis(dpg.mvYAxis, label="", parent=plot)
        n = max(len(vals) for _, vals in series)
        if labels:
            dpg.set_axis_ticks(x_axis, tuple((labels[i], float(i))
                                             for i in range(min(len(labels), n))))
        for name, vals in series:
            xs = [float(i) for i in range(len(vals))]
            if kind == "bar":
                dpg.add_bar_series(xs, vals, label=name, parent=y_axis, weight=0.6)
            elif kind == "scatter":
                dpg.add_scatter_series(xs, vals, label=name, parent=y_axis)
            else:
                dpg.add_line_series(xs, vals, label=name, parent=y_axis)
        dpg.fit_axis_data(x_axis)
        dpg.fit_axis_data(y_axis)


def _pie_chart(view, node, parent, path, form):
    labels, series = _chart_data(node)
    values = series[0][1] if series else []
    total = sum(values)
    if not values or total <= 0:
        dpg.add_text("(PieChart: no data yet)", parent=parent, color=(160, 160, 160))
        return
    palette = [(90, 160, 255), (90, 200, 120), (240, 190, 80),
               (240, 100, 100), (180, 120, 255), (80, 210, 210)]
    size, cx, cy, r = 220, 110, 110, 95
    with dpg.drawlist(width=size + 190, height=size, parent=parent):
        dl = dpg.last_item()
        angle = -math.pi / 2
        for i, v in enumerate(values):
            sweep = 2 * math.pi * v / total
            steps = max(2, int(sweep / 0.15))
            pts = [(cx, cy)] + [
                (cx + r * math.cos(angle + sweep * k / steps),
                 cy + r * math.sin(angle + sweep * k / steps))
                for k in range(steps + 1)]
            dpg.draw_polygon(pts, parent=dl, fill=palette[i % len(palette)],
                             color=(30, 30, 30), thickness=1)
            label = labels[i] if i < len(labels) else f"#{i + 1}"
            dpg.draw_text((size + 12, 14 + i * 20), f"{label}: {_fmt(v)}",
                          parent=dl, color=palette[i % len(palette)], size=14)
            angle += sweep


_HANDLERS: Dict[str, Callable] = {
    "Stack": _stack, "Row": lambda v, n, p, pa, f: _stack(
        v, Node("Stack", n.args + ["row"]), p, pa, f),
    "Column": _stack, "Card": _card, "CardHeader": _card_header,
    "InlineHeader": _card_header, "Header": _card_header,
    "Text": _text, "TextContent": _text, "MarkDownRenderer": _markdown,
    "Button": _button, "Buttons": _buttons, "Label": _label,
    "Separator": _separator, "Divider": _separator, "Spacer": _spacer,
    "Tag": _tag, "Badge": _tag, "TagBlock": _tag_block, "Chips": _chips,
    "Callout": _callout, "TextCallout": _callout, "MetricIndicator": _metric,
    "Steps": _steps, "Step": _steps, "CodeBlock": _code_block,
    "Icon": _icon, "Link": _link, "Progress": _progress, "Avatar": _icon,
    "Input": _input, "TextArea": _textarea, "Select": _select,
    "Slider": _slider, "DatePicker": _date_picker,
    "RadioGroup": lambda v, n, p, pa, f: _choice_group(v, n, p, pa, f, "radio"),
    "CheckBoxGroup": lambda v, n, p, pa, f: _choice_group(v, n, p, pa, f, "checkbox"),
    "SwitchGroup": lambda v, n, p, pa, f: _choice_group(v, n, p, pa, f, "switch"),
    "OptionCards": _option_cards,
    "Form": _form, "FormControl": _form_control, "Tabs": _tabs,
    "Accordion": _accordion, "Modal": _modal, "EntityList": _entity_list,
    "List": _entity_list, "Table": _table, "EditableTable": _editable_table,
    "Image": _image, "ImageBlock": _image, "ImageGallery": _image_gallery,
    "BarChart": lambda v, n, p, pa, f: _xy_chart(v, n, p, pa, f, "bar"),
    "LineChart": lambda v, n, p, pa, f: _xy_chart(v, n, p, pa, f, "line"),
    "AreaChart": lambda v, n, p, pa, f: _xy_chart(v, n, p, pa, f, "line"),
    "ScatterChart": lambda v, n, p, pa, f: _xy_chart(v, n, p, pa, f, "scatter"),
    "RadarChart": lambda v, n, p, pa, f: _xy_chart(v, n, p, pa, f, "line"),
    "PieChart": _pie_chart,
}

SUPPORTED_COMPONENTS = sorted(_HANDLERS.keys())
