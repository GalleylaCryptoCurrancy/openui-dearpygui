import unittest

from openui_dearpygui import Renderer, merge_statements, parse_program
from openui_dearpygui.lang import Binding, Node


def run(program, **kw):
    r = Renderer(**kw)
    r.set_program(program)
    return r


def root_args(r):
    return r.tree.args[0]


class TestPrograms(unittest.TestCase):
    def test_root_and_forward_reference(self):
        r = run('root = Card([t])\nt = TextContent("hi")')
        self.assertEqual(root_args(r)[0].name, "TextContent")
        self.assertEqual(r.errors, [])

    def test_unresolved_omitted_from_list_not_error(self):
        r = run('root = Card([t, missing])\nt = TextContent("hi")')
        self.assertEqual(len(root_args(r)), 1)
        self.assertIn("missing", r.unresolved)
        self.assertEqual(r.errors, [])

    def test_duplicate_later_wins(self):
        r = run('root = Card([t])\nt = TextContent("old")\nt = TextContent("new")')
        self.assertEqual(root_args(r)[0].args[0], "new")

    def test_orphan_not_rendered_and_reported(self):
        r = run('root = Card([t])\nt = TextContent("hi")\nextra = TextContent("x")')
        self.assertEqual(r.orphaned, ["extra"])

    def test_no_root_fallback_first_card(self):
        r = run('page = Card([t])\nt = TextContent("hi")')
        self.assertIsNotNone(r.tree)
        self.assertTrue(any(e["code"] == "no-root" for e in r.errors))

    def test_no_root_at_all(self):
        r = run('x = 1')
        self.assertIsNone(r.tree)
        self.assertTrue(any(e["code"] == "no-root" for e in r.errors))

    def test_fences_only_contents_read(self):
        r = run('Here is UI:\n```openui\nroot = Card([t])\nt = TextContent("hi")\n```\ndone')
        self.assertEqual(root_args(r)[0].args[0], "hi")

    def test_comments_both_kinds(self):
        r = run('// lead\nroot = Card([t]) # trailing\nt = TextContent("a // not comment")')
        self.assertEqual(root_args(r)[0].args[0], "a // not comment")

    def test_single_quotes_and_optional_commas(self):
        r = run("root = Card([t])\nt = TextContent('hi' 'there')")
        self.assertEqual(root_args(r)[0].args, ["hi", "there"])

    def test_multiline_brackets(self):
        r = run('root = Card([\n t,\n u\n])\nt = TextContent("a")\nu = TextContent("b")')
        self.assertEqual(len(root_args(r)), 2)

    def test_multiline_ternary(self):
        r = run('root = Card([t])\nlabel = true ?\n "yes" :\n "no"\nt = TextContent(label)')
        self.assertEqual(root_args(r)[0].args[0], "yes")

    def test_null_skips_positional(self):
        r = run('root = Card([s])\n$days = "7"\ns = Select("days", [SelectItem("7", "7 days")], null, null, $days)')
        sel = root_args(r)[0]
        self.assertIsNone(sel.args[2])
        self.assertEqual(sel.args[4], Binding("days"))

    def test_object_literal(self):
        r = run('root = Card([t])\nobj = {name: "x", n: 3}\nt = TextContent(obj.name)')
        self.assertEqual(root_args(r)[0].args[0], "x")

    def test_unknown_component_dropped_rest_renders(self):
        r = run('root = Card([t, w])\nt = TextContent("hi")\nw = Widget9000("x")')
        self.assertEqual(len(root_args(r)), 1)
        self.assertTrue(any(e["code"] == "unknown-component" for e in r.errors))

    def test_unknown_function_null_and_error(self):
        r = run('root = Card([t])\nv = @Nope(1)\nt = TextContent(v)')
        self.assertIsNone(root_args(r)[0].args[0])
        self.assertTrue(any(e["code"] == "unknown-function" for e in r.errors))

    def test_excess_args_dropped(self):
        r = run('root = Card([t])\nt = TextContent("a", "b", "c", "d", "e")')
        self.assertTrue(any(e["code"] == "excess-args" for e in r.errors))
        self.assertEqual(len(root_args(r)[0].args), 4)

    def test_parse_garbage_does_not_crash(self):
        r = run('this is not a program !!!\nroot = Card([t])\nt = TextContent("ok")')
        self.assertEqual(root_args(r)[0].args[0], "ok")

    def test_circular_reference(self):
        r = run('root = Card([t])\na = b\nb = a\nt = TextContent(a)')
        self.assertTrue(any(e["code"] == "runtime-error" for e in r.errors))

    def test_merge_statements_edit_mode(self):
        cur = 'root = Card([t, u])\nt = TextContent("a")\nu = TextContent("b")\n'
        merged = merge_statements(cur, 't = TextContent("A")\nu = null\n')
        r = run(merged)
        self.assertEqual(len(root_args(r)), 1)
        self.assertEqual(root_args(r)[0].args[0], "A")


class TestExpressions(unittest.TestCase):
    def value(self, expr):
        r = run(f'root = Card([t])\nt = TextContent({expr})')
        return root_args(r)[0].args[0]

    def test_arithmetic_precedence(self):
        self.assertEqual(self.value("1 + 2 * 3"), 7)
        self.assertEqual(self.value("(1 + 2) * 3"), 9)
        self.assertEqual(self.value("10 % 3"), 1)
        self.assertEqual(self.value("-2 + 5"), 3)

    def test_string_concat_coerces(self):
        self.assertEqual(self.value('"n=" + 42'), "n=42")
        self.assertEqual(self.value('1 + "x"'), "1x")

    def test_comparison_and_logic(self):
        self.assertIs(self.value("1 < 2 && 3 >= 3"), True)
        self.assertIs(self.value("false || true"), True)
        self.assertIs(self.value("!false"), True)
        self.assertIs(self.value('"a" == "a"'), True)
        self.assertIs(self.value("1 != 2"), True)

    def test_ternary(self):
        self.assertEqual(self.value('2 > 1 ? "big" : "small"'), "big")

    def test_member_index_length(self):
        r = run('root = Card([t])\nrows = [{amount: 5}, {amount: 7}]\n'
                't = TextContent(rows[1].amount + rows.length)')
        self.assertEqual(root_args(r)[0].args[0], 9)

    def test_list_projection(self):
        r = run('root = Card([t])\nrows = [{amount: 5}, {amount: 7}]\n'
                't = TextContent(@Sum(rows.amount))')
        self.assertEqual(root_args(r)[0].args[0], 12)

    def test_index_out_of_range_null(self):
        self.assertIsNone(self.value("[1, 2][9]"))

    def test_divide_by_zero_null(self):
        self.assertIsNone(self.value("1 / 0"))


class TestBuiltins(unittest.TestCase):
    def value(self, expr, extra=""):
        r = run(f'root = Card([t])\n{extra}\nt = TextContent({expr})')
        return root_args(r)[0].args[0]

    def test_aggregations(self):
        self.assertEqual(self.value("@Count([1,2,3])"), 3)
        self.assertEqual(self.value("@Sum([1,2,3])"), 6)
        self.assertEqual(self.value("@Avg([2,4])"), 3)
        self.assertEqual(self.value("@Min([2,4])"), 2)
        self.assertEqual(self.value("@Max([2,4])"), 4)
        self.assertEqual(self.value("@First([9,4])"), 9)
        self.assertEqual(self.value("@Last([9,4])"), 4)

    def test_math(self):
        self.assertEqual(self.value("@Round(3.14159, 2)"), 3.14)
        self.assertEqual(self.value("@Abs(-5)"), 5)
        self.assertEqual(self.value("@Floor(3.9)"), 3)
        self.assertEqual(self.value("@Ceil(3.1)"), 4)

    def test_filter_ops(self):
        extra = 'rows = [{p: "high", n: 3}, {p: "low", n: 1}]'
        self.assertEqual(self.value('@Count(@Filter(rows, "p", "==", "high"))', extra), 1)
        self.assertEqual(self.value('@Count(@Filter(rows, "n", ">", 1))', extra), 1)
        self.assertEqual(self.value('@Count(@Filter(rows, "p", "contains", "ig"))', extra), 1)

    def test_sort_desc(self):
        extra = 'rows = [{n: 1}, {n: 9}, {n: 5}]'
        self.assertEqual(self.value('@First(@Sort(rows, "n", "desc")).n', extra), 9)
        self.assertEqual(self.value('@First(@Sort(rows, "n")).n', extra), 1)

    def test_each_template(self):
        r = run('root = Card([list])\nrows = [{title: "a"}, {title: "b"}]\n'
                'list = Stack(@Each(rows, "r", TextContent(r.title)))')
        stack = root_args(r)[0]
        self.assertEqual([n.args[0] for n in stack.args[0]], ["a", "b"])

    def test_custom_function(self):
        r = run('root = Card([t])\nt = TextContent(@Percent(1, 4))',
                custom_functions={"Percent": lambda a, b: a / b * 100})
        self.assertEqual(root_args(r)[0].args[0], 25.0)


class TestState(unittest.TestCase):
    def test_state_default_and_read(self):
        r = run('root = Card([t])\n$days = "7"\nt = TextContent("last " + $days)')
        self.assertEqual(root_args(r)[0].args[0], "last 7")

    def test_undeclared_state_null(self):
        r = run('root = Card([t])\nt = TextContent($nope)')
        self.assertIsNone(root_args(r)[0].args[0])

    def test_binding_preserved_as_prop(self):
        r = run('root = Card([i])\n$name = ""\ni = Input("name", "hint", "text", null, $name)')
        self.assertEqual(root_args(r)[0].args[4], Binding("name"))

    def test_set_state_rerenders_dependents(self):
        r = run('root = Card([t])\n$days = "7"\nt = TextContent($days)')
        r.set_state("days", "30")
        self.assertEqual(root_args(r)[0].args[0], "30")

    def test_reparse_never_overwrites_user_value(self):
        r = Renderer()
        prog = 'root = Card([t])\n$days = "7"\nt = TextContent($days)'
        r.feed(prog)
        r.set_state("days", "30")
        r.feed("\n")          # reparse same declaration
        r.close()
        self.assertEqual(root_args(r)[0].args[0], "30")


class TestStreaming(unittest.TestCase):
    PROG = ('root = Card([header, chart])\n'
            'header = InlineHeader("Monthly Revenue", "Last 6 months")\n'
            'chart = BarChart(labels, [series])\n'
            'labels = ["Jan", "Feb"]\n'
            'series = Series("Revenue", [12000, 15000])\n')

    def test_every_prefix_renders_without_crash(self):
        r = Renderer()
        for i in range(0, len(self.PROG), 7):
            r.feed(self.PROG[i:i + 7])   # must not raise
        r.close()
        self.assertEqual(r.errors, [])
        self.assertEqual(len(root_args(r)), 2)

    def test_partial_string_and_bracket_closed(self):
        r = Renderer()
        r.feed('root = Card([t])\nt = TextContent("hel')
        self.assertEqual(root_args(r)[0].args[0], "hel")

    def test_streaming_result_equals_full_parse(self):
        streamed = Renderer()
        for ch in self.PROG:
            streamed.feed(ch)
        streamed.close()
        whole = run(self.PROG)
        self.assertEqual(repr(streamed.tree), repr(whole.tree))

    def test_no_root_error_while_streaming(self):
        r = Renderer()
        r.feed('root = Card([')
        self.assertFalse(any(e["code"] == "no-root" for e in r.errors))


if __name__ == "__main__":
    unittest.main()
