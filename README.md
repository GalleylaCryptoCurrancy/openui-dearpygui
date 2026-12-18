# openui-dearpygui

**OpenUI Lang 1.0 renderer for [Dear PyGui](https://github.com/hoffstadt/DearPyGui)** — native Python desktop generative UI. A model (or any producer) streams an OpenUI Lang program; this package parses it incrementally and renders real Dear PyGui widgets. No browser, no Electron, no JavaScript.

![Sales dashboard example](screenshots/dashboard.png)
![Live dashboard example](screenshots/live.png)

## Install

```bash
pip install dearpygui
pip install -e .
```

Python ≥ 3.9. The parser/evaluator core is pure stdlib — `dearpygui` is only needed to draw. You can use `Renderer` headless (tests, servers, other UI toolkits) without it installed.

## Quickstart

```python
import dearpygui.dearpygui as dpg
from openui_dearpygui import Renderer, DearPyGuiView

renderer = Renderer(on_action=print)          # host receives action events
dpg.create_context()
dpg.create_viewport(title="OpenUI", width=900, height=650)
with dpg.window(tag="main"):
    dpg.add_child_window(tag="content", border=False)
dpg.set_primary_window("main", True)
view = DearPyGuiView(renderer, parent="content")
dpg.setup_dearpygui(); dpg.show_viewport()

renderer.feed('root = Card([t, b])\n')         # stream chunks as they arrive
renderer.feed('t = TextContent("Hello from OpenUI Lang")\n')
renderer.feed('b = Button("Explain", @ToAssistant("Explain this"))')
renderer.close()                               # queries run now

while dpg.is_dearpygui_running():
    renderer.tick()                            # refreshSeconds queries
    view.pump()                                # rebuild if tree changed
    dpg.render_dearpygui_frame()
```

## Run the demo

```bash
python examples/demo.py                    # streams a sales dashboard live
python examples/demo.py --example live     # live dashboard: Query refreshSeconds
python examples/demo.py --example form     # form + Mutation + Query refetch
python examples/demo.py --example showcase # tabs/accordion/pie/code/…
python examples/demo.py --screenshot out.png --example dashboard
```

The demo streams the program in small chunks so the UI visibly grows, exactly like a model generating it. The **live** example is the interesting one for data apps: its `Query("live_sales", {}, {...}, 2)` polls a local `tool_provider` every 2 seconds and the metrics + line chart update in place — no re-streaming, no browser polling loop to hand-write.

## What is implemented (OpenUI Lang 1.0)

**Language** — one `name = expression` statement per line, `root` entry (first `Card`/`Stack` fallback with a `no-root` warning), forward references (unresolved renders nothing, left out of lists), later-wins duplicates, orphans not rendered, lists, single/double-quoted strings, `//` and `#` comments, code fences (only fence contents read), multi-line brackets/strings/ternaries, positional args with `null` skipping, optional commas, object literals, member access `a.field` / `a[i]` / `list.length` and list projection `rows.amount`, arithmetic/comparison/`&&`/`||`/`!`/ternary, string `+` concat, edit-mode `merge_statements` (`name = null` deletes).

**Built-ins** — `@Count @Sum @Avg @Min @Max @First @Last @Filter @Sort @Round @Abs @Floor @Ceil @Each`, plus host-registered custom functions (`custom_functions={"Percent": fn}`).

**Streaming** — `renderer.feed(chunk)` after every chunk; open strings/brackets are closed and dangling operators trimmed so every partial program renders. `close()` equals parsing the full text at once (tested character-by-character).

**State** — `$name` declarations, two-way `$binding` props on inputs, dependents re-render on change, re-parsing never overwrites a user-entered value.

**Actions** — `@Set @Reset @Run @ToAssistant @OpenUrl`, `Action([...])` in order (a failed mutation stops the rest), custom actions delivered to `on_action`. Events match the spec shape: `{type: "continue_conversation", humanFriendlyMessage, params: {context}, formName, formState}` and `{type: "open_url", params: {url}}`.

**Queries & mutations** — `Query(tool, args, defaults, refreshSeconds?)` and `Mutation(tool, args)` as whole right-hand sides (`inline-reserved` otherwise), run through the host `tool_provider` (callable or dict of callables) at stream end, again when a `$variable` in args changes, on `@Run`, and on `refreshSeconds` via `renderer.tick()` from your frame loop. Defaults show until data arrives; tool failures keep defaults and report `tool-error`/`tool-not-found`.

**Error model** — mistakes remove the smallest broken piece; the rest renders. `renderer.errors` collects `{code, statementId, component, path, message, hint}` with codes `unknown-component`, `missing-required`, `excess-args`, `inline-reserved`, `unknown-function`, `no-root`, `parse-failed`, `runtime-error`, `type-mismatch`, `tool-not-found`, `tool-error`. Nothing raises out of `feed`/`close`.

## Component coverage

43 of 43 official react-ui components render, plus `Series` (consumed by charts) and aliases (`Header`, `Row`, `Column`, `Divider`, `Link`, `Badge`, `Progress`, `List`, …) — 57 names in `SUPPORTED_COMPONENTS`.

| Group | Components |
|---|---|
| Layout | `Stack` (row/column), `Card`, `CardHeader`, `InlineHeader`, `Separator`, `Tabs`+`Tab`, `Accordion`+`AccordionItem`, `Modal`, `Form`, `FormControl` |
| Text | `Text`, `TextContent`, `Label`, `MarkDownRenderer`, `CodeBlock`, `Callout`, `TextCallout`, `Tag`, `TagBlock`, `Chips`, `Icon`, `MetricIndicator`, `Steps` |
| Inputs | `Input` (validation rules: required/email/url/numeric/minLength/maxLength/pattern), `TextArea`, `Select`+`SelectItem`, `Slider`, `RadioGroup`, `CheckBoxGroup`, `SwitchGroup`, `DatePicker`, `OptionCards`, `Button`, `Buttons` |
| Data | `Table`, `EditableTable`, `EntityList`, `Image`, `ImageBlock`, `ImageGallery`, `BarChart`, `LineChart`, `AreaChart`, `ScatterChart`, `RadarChart`, `PieChart`, `Series` |

Charts use Dear PyGui plots (bar/line/scatter) and a drawlist pie. Images render as labelled placeholders by default; pass `DearPyGuiView(..., fetch_images=True)` to download and texture them.

## Architecture

```
openui_dearpygui/
  lang.py   lexer, recursive-descent parser, evaluator, built-ins,
            streaming repair, merge_statements      (pure stdlib)
  core.py   Renderer: feed/close, $state, actions, Query/Mutation,
            refreshSeconds tick                     (pure stdlib)
  dpg.py    DearPyGuiView: node tree -> widgets, deferred rebuild
examples/   demo.py + programs.py (dashboard / live / form / showcase)
tests/      59 unittest cases, stdlib only
```

Rebuild strategy: when the tree changes, the view re-renders its container on the next frame (`view.pump()`), never inside a widget callback. Input values live in `$state` (bound) or a path-keyed cache (unbound), so rebuilds and re-parses never lose typed input. Text inputs and sliders write state silently while editing (dependents refresh on the next rebuild) to avoid stealing focus mid-keystroke.

## Tests

```bash
python -m unittest discover -s tests -v   # 59 tests
```

Parser, evaluator, built-ins, state, streaming partials (every prefix of a program), actions, queries/mutations/refresh, error cases.

## Honest limits

- Prop order follows the react-ui examples in the spec; where a component's exact signature is ambiguous the mapper extracts by type (first string = label, first list = children/options), so unusual prop combinations may render approximately rather than exactly.
- `SwitchGroup` maps to checkboxes (Dear PyGui has no switch widget); `DatePicker` is a `YYYY-MM-DD` text field; `MarkDownRenderer` handles headings/bold/code spans only; `Modal` renders inline and hides when its bound `$var` is false; `RadarChart`/`AreaChart` render as line charts.
- Rebuild is whole-container (deferred to frame boundary), not a fine-grained diff: scroll position and keyboard focus inside the container reset on rebuild. Fine for dashboards/forms; not yet for long scrolling documents.
- Validation messages show after first edit; form submission gating is the host's job via `formState` in the action event.
- Query refresh is driven by `renderer.tick()` in the host loop — deliberate: no hidden threads.

## License

MIT
