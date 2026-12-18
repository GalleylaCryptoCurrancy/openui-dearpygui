#!/usr/bin/env python3
"""Dear PyGui demo: streams an OpenUI Lang program chunk by chunk so the
UI visibly grows, exactly like a model streaming it.

    python examples/demo.py                  # GUI, streamed
    python examples/demo.py --example live   # live Query-refresh dashboard
    python examples/demo.py --screenshot out.png --example dashboard
    python examples/demo.py --smoke          # headless-ish smoke (needs display/Xvfb)

The "live" example polls a local tool_provider every 2 seconds via
Query(..., refreshSeconds) — the UI updates with no re-streaming.
"""
from __future__ import annotations

import argparse
import os
import random
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import dearpygui.dearpygui as dpg  # noqa: E402

from openui_dearpygui import DearPyGuiView, Renderer  # noqa: E402
from programs import PROGRAMS  # noqa: E402


class LocalTools:
    """Host tool_provider: plain local functions, no network, no keys."""

    def __init__(self):
        self.tick = 0
        self.points = [42, 55, 48, 63, 58, 71, 66, 74]
        self.rng = random.Random(7)
        self.tickets = [
            {"title": "Login button misaligned", "priority": "medium"},
            {"title": "Export CSV empty", "priority": "high"},
        ]

    def __call__(self, tool, args):
        if tool == "live_sales":
            self.tick += 1
            nxt = max(10, self.points[-1] + self.rng.randint(-14, 16))
            self.points = self.points[1:] + [nxt]
            return {"total": sum(self.points) * 137, "points": list(self.points),
                    "tick": self.tick,
                    "top": ["Keyboard", "Monitor", "Dock"][self.tick % 3]}
        if tool == "list_tickets":
            prio = args.get("priority")
            rows = [t for t in self.tickets if not prio or t["priority"] == prio]
            return {"rows": rows or self.tickets}
        if tool == "create_ticket":
            title = (args.get("title") or "").strip()
            if not title:
                raise ValueError("title is required")
            self.tickets.append({"title": title,
                                  "priority": args.get("priority", "medium")})
            return {"ok": True, "count": len(self.tickets)}
        raise LookupError(f"unknown tool {tool!r}")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--example", choices=sorted(PROGRAMS), default="dashboard")
    ap.add_argument("--screenshot", metavar="PNG",
                    help="render the example fully, save a PNG, exit")
    ap.add_argument("--smoke", action="store_true",
                    help="render a few frames and exit (CI/Xvfb check)")
    ap.add_argument("--chunk", type=int, default=24,
                    help="stream chunk size in characters")
    args = ap.parse_args()

    status = {"text": "streaming…"}

    def on_action(event):
        status["text"] = f"action: {event}"
        print("[on_action]", event, flush=True)
        if dpg.does_item_exist("status"):
            dpg.set_value("status", status["text"][:160])

    renderer = Renderer(on_action=on_action, tool_provider=LocalTools())

    dpg.create_context()
    dpg.create_viewport(title="OpenUI Lang x Dear PyGui", width=1120, height=820)
    with dpg.window(tag="main", label="OpenUI Lang x Dear PyGui"):
        with dpg.group(horizontal=True):
            for name in PROGRAMS:
                dpg.add_button(label=name, callback=lambda s, a, n=name: start(n))
            dpg.add_button(label="replay", callback=lambda: start(current["name"]))
        dpg.add_text("", tag="status")
        dpg.add_separator()
        dpg.add_child_window(tag="content", autosize_y=True, border=False)
    dpg.set_primary_window("main", True)
    view = DearPyGuiView(renderer, parent="content")

    current = {"name": args.example}
    stream = {"text": "", "pos": 0, "done": True}

    def start(name):
        current["name"] = name
        renderer.reset()
        stream.update(text=PROGRAMS[name], pos=0, done=False)
        dpg.set_value("status", f"streaming {name}…")

    dpg.setup_dearpygui()
    dpg.show_viewport()

    if args.screenshot or args.smoke:
        renderer.set_program(PROGRAMS[args.example])
        if args.example == "live":
            # let the refresh poll fire a few times so the shot is live
            for i in range(3):
                renderer.tick(now=time.monotonic() + 10 * (i + 1))
        view.pump()
        for _ in range(30):
            view.pump()
            dpg.render_dearpygui_frame()
        print(f"example={args.example} errors={renderer.errors} "
              f"unresolved={sorted(renderer.unresolved)}")
        if args.screenshot:
            dpg.output_frame_buffer(file=args.screenshot)
            for _ in range(5):
                dpg.render_dearpygui_frame()
            print(f"screenshot saved: {args.screenshot}")
        dpg.destroy_context()
        return 0

    start(args.example)
    last_feed = 0.0
    while dpg.is_dearpygui_running():
        now = time.monotonic()
        if not stream["done"] and now - last_feed > 0.03:
            last_feed = now
            nxt = stream["pos"] + args.chunk
            renderer.feed(stream["text"][stream["pos"]:nxt])
            stream["pos"] = nxt
            if stream["pos"] >= len(stream["text"]):
                stream["done"] = True
                renderer.close()
                dpg.set_value("status",
                              f"{current['name']} streamed; errors={len(renderer.errors)} "
                              f"(live example keeps polling)")
        renderer.tick()          # refreshSeconds queries (live dashboard)
        view.pump()
        dpg.render_dearpygui_frame()
    dpg.destroy_context()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
