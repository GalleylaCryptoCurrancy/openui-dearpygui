"""OpenUI Lang 1.0 renderer for Dear PyGui (native Python desktop).

Quickstart::

    import dearpygui.dearpygui as dpg
    from openui_dearpygui import Renderer, DearPyGuiView

    renderer = Renderer(on_action=print)
    dpg.create_context()
    with dpg.window(tag="main"):
        dpg.add_child_window(tag="content", autosize_y=True, border=False)
    view = DearPyGuiView(renderer, parent="content")
    renderer.feed('root = Card([t])\\nt = TextContent("Hello")')
    renderer.close()
    # in your frame loop: renderer.tick(); view.pump()
"""
from .core import Renderer
from .lang import (KNOWN_COMPONENTS, ActionValue, Binding, Node,
                   merge_statements, parse_program, repair_partial)

__all__ = ["Renderer", "DearPyGuiView", "SUPPORTED_COMPONENTS",
           "Node", "Binding", "ActionValue", "KNOWN_COMPONENTS",
           "parse_program", "repair_partial", "merge_statements"]
__version__ = "0.1.0"


def __getattr__(name):
    # Dear PyGui import is lazy so the parser/core work headless and
    # without dearpygui installed.
    if name in ("DearPyGuiView", "SUPPORTED_COMPONENTS"):
        from . import dpg as _dpg
        return getattr(_dpg, name)
    raise AttributeError(name)
