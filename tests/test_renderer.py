import unittest

from openui_dearpygui import Renderer
from openui_dearpygui.lang import ActionValue, Node


def find_button(r, label):
    found = []
    def walk(v):
        if isinstance(v, Node):
            if v.name == "Button" and v.args and v.args[0] == label:
                found.append(v)
            for a in v.args:
                walk(a)
        elif isinstance(v, list):
            for x in v:
                walk(x)
    walk(r.tree)
    return found[0]


def action_of(button):
    return next(a for a in button.args if isinstance(a, ActionValue))


class TestActions(unittest.TestCase):
    def test_to_assistant_event_shape(self):
        events = []
        r = Renderer(on_action=events.append)
        r.set_program('root = Card([b])\n'
                      'b = Button("Explain", @ToAssistant("Explain chart", {chart: "revenue"}))')
        r.execute_action(action_of(find_button(r, "Explain")),
                         form_name="ticket", form_state={"title": "x"})
        self.assertEqual(events[0]["type"], "continue_conversation")
        self.assertEqual(events[0]["humanFriendlyMessage"], "Explain chart")
        self.assertEqual(events[0]["params"]["context"], {"chart": "revenue"})
        self.assertEqual(events[0]["formName"], "ticket")
        self.assertEqual(events[0]["formState"], {"title": "x"})

    def test_open_url_event(self):
        events = []
        r = Renderer(on_action=events.append)
        r.set_program('root = Card([b])\nb = Button("Docs", @OpenUrl("https://example.com"))')
        r.execute_action(action_of(find_button(r, "Docs")))
        self.assertEqual(events[0], {"type": "open_url",
                                     "params": {"url": "https://example.com"},
                                     "formName": None, "formState": None})

    def test_set_and_reset(self):
        r = Renderer()
        r.set_program('root = Card([t, b, c])\n$open = false\n'
                      't = TextContent($open)\n'
                      'b = Button("Open", @Set($open, true))\n'
                      'c = Button("Reset", @Reset($open))')
        r.execute_action(action_of(find_button(r, "Open")))
        self.assertIs(r.get_state("open"), True)
        r.execute_action(action_of(find_button(r, "Reset")))
        self.assertIs(r.get_state("open"), False)

    def test_action_list_runs_in_order(self):
        events = []
        r = Renderer(on_action=events.append)
        r.set_program('root = Card([b])\n$x = 0\n'
                      'b = Button("Go", Action([@Set($x, 1), @ToAssistant("done")]))')
        r.execute_action(action_of(find_button(r, "Go")))
        self.assertEqual(r.get_state("x"), 1)
        self.assertEqual(events[0]["humanFriendlyMessage"], "done")

    def test_custom_action_delivered_to_host(self):
        events = []
        r = Renderer(on_action=events.append, custom_actions={"CopyToClipboard"})
        r.set_program('root = Card([b])\nb = Button("Copy", @CopyToClipboard("hello"))')
        r.execute_action(action_of(find_button(r, "Copy")))
        self.assertEqual(events[0]["type"], "custom_action")
        self.assertEqual(events[0]["name"], "CopyToClipboard")
        self.assertEqual(events[0]["params"], ["hello"])


class TestQueries(unittest.TestCase):
    def test_query_waits_for_stream_end_then_runs(self):
        calls = []
        def provider(tool, args):
            calls.append((tool, args))
            return {"rows": [{"title": "a"}]}
        r = Renderer(tool_provider=provider)
        r.feed('root = Card([t])\ntickets = Query("list_tickets", {}, {rows: []})\n'
               't = TextContent(@Count(tickets.rows))')
        self.assertEqual(calls, [])                      # not yet
        self.assertEqual(r.tree.args[0][0].args[0], 0)  # defaults shown
        r.close()
        self.assertEqual(len(calls), 1)
        self.assertEqual(r.tree.args[0][0].args[0], 1)

    def test_query_reruns_when_state_arg_changes(self):
        calls = []
        def provider(tool, args):
            calls.append(dict(args))
            return {"rows": []}
        r = Renderer(tool_provider=provider)
        r.set_program('root = Card([t])\n$status = "open"\n'
                      'tickets = Query("list", {status: $status}, {rows: []})\n'
                      't = TextContent(@Count(tickets.rows))')
        r.set_state("status", "closed")
        self.assertEqual(calls, [{"status": "open"}, {"status": "closed"}])

    def test_query_refresh_seconds_via_tick(self):
        ticks = {"n": 0}
        def provider(tool, args):
            ticks["n"] += 1
            return {"tick": ticks["n"]}
        r = Renderer(tool_provider=provider)
        r.set_program('root = Card([t])\nlive = Query("live", {}, {tick: 0}, 2)\n'
                      't = TextContent(live.tick)')
        self.assertEqual(r.tree.args[0][0].args[0], 1)
        import time
        base = time.monotonic()
        self.assertFalse(r.tick(now=base + 1))           # not due
        self.assertTrue(r.tick(now=base + 3))            # due -> poll
        self.assertEqual(r.tree.args[0][0].args[0], 2)  # UI updated, no re-stream

    def test_query_tool_error_keeps_defaults(self):
        def provider(tool, args):
            raise RuntimeError("boom")
        r = Renderer(tool_provider=provider)
        r.set_program('root = Card([t])\nq = Query("x", {}, {rows: [1]})\n'
                      't = TextContent(@Count(q.rows))')
        self.assertEqual(r.tree.args[0][0].args[0], 1)
        self.assertTrue(any(e["code"] == "tool-error" for e in r.errors))

    def test_query_tool_not_found(self):
        r = Renderer(tool_provider={})
        r.set_program('root = Card([t])\nq = Query("missing", {}, {v: 9})\n'
                      't = TextContent(q.v)')
        self.assertEqual(r.tree.args[0][0].args[0], 9)
        self.assertTrue(any(e["code"] == "tool-not-found" for e in r.errors))

    def test_inline_query_is_error(self):
        r = Renderer(tool_provider=lambda t, a: {})
        r.set_program('root = Card([t])\nt = TextContent(Query("x", {}))')
        self.assertTrue(any(e["code"] == "inline-reserved" for e in r.errors))

    def test_dict_tool_provider(self):
        r = Renderer(tool_provider={"ping": lambda args: {"pong": args["n"] + 1}})
        r.set_program('root = Card([t])\nq = Query("ping", {n: 1}, {pong: 0})\n'
                      't = TextContent(q.pong)')
        self.assertEqual(r.tree.args[0][0].args[0], 2)


class TestMutations(unittest.TestCase):
    PROG = ('root = Card([t, b])\n$title = "hi"\n'
            'create = Mutation("create_ticket", {title: $title})\n'
            't = TextContent(create.status)\n'
            'b = Button("Save", Action([@Run(create), @ToAssistant("saved")]))')

    def test_mutation_runs_only_via_run(self):
        calls = []
        r = Renderer(tool_provider=lambda t, a: calls.append((t, a)) or {"id": 1})
        r.set_program(self.PROG)
        self.assertEqual(calls, [])
        self.assertEqual(r.tree.args[0][0].args[0], "idle")

    def test_mutation_success_status(self):
        events = []
        r = Renderer(on_action=events.append,
                     tool_provider=lambda t, a: {"id": 1})
        r.set_program(self.PROG)
        r.execute_action(action_of(find_button(r, "Save")))
        self.assertEqual(r.tree.args[0][0].args[0], "success")
        self.assertEqual(events[0]["humanFriendlyMessage"], "saved")

    def test_failed_mutation_stops_rest(self):
        events = []
        def provider(tool, args):
            raise RuntimeError("nope")
        r = Renderer(on_action=events.append, tool_provider=provider)
        r.set_program(self.PROG)
        ok = r.execute_action(action_of(find_button(r, "Save")))
        self.assertFalse(ok)
        self.assertEqual(events, [])                     # @ToAssistant never ran
        self.assertEqual(r.tree.args[0][0].args[0], "error")

    def test_run_query_refetches(self):
        calls = {"n": 0}
        def provider(tool, args):
            calls["n"] += 1
            return {"v": calls["n"]}
        r = Renderer(tool_provider=provider)
        r.set_program('root = Card([t, b])\nq = Query("x", {}, {v: 0})\n'
                      't = TextContent(q.v)\nb = Button("Refresh", @Run(q))')
        r.execute_action(action_of(find_button(r, "Refresh")))
        self.assertEqual(r.tree.args[0][0].args[0], 2)


class TestDpgMapping(unittest.TestCase):
    def test_supported_component_count(self):
        try:
            from openui_dearpygui import SUPPORTED_COMPONENTS
        except ImportError:
            self.skipTest("dearpygui not installed")
        self.assertGreaterEqual(len(SUPPORTED_COMPONENTS), 30)
        for name in ("Stack", "Card", "Button", "Input", "Select", "Table",
                     "Tabs", "Accordion", "BarChart", "LineChart", "PieChart",
                     "MetricIndicator", "Form", "Modal", "Slider"):
            self.assertIn(name, SUPPORTED_COMPONENTS)


if __name__ == "__main__":
    unittest.main()
