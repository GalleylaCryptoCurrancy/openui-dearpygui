"""Example OpenUI Lang programs streamed by demo.py."""

DASHBOARD = """\
root = Card([header, metrics, chart, filterRow, table, actions])
header = InlineHeader("Sales Dashboard", "OpenUI Lang rendered natively in Dear PyGui")
$days = "30"
metrics = Stack([revenue, orders, avgOrder], "row")
revenue = MetricIndicator("Revenue", @Sum(rows.amount), 12)
orders = MetricIndicator("Orders", @Count(rows), 4)
avgOrder = MetricIndicator("Avg order", @Round(@Avg(rows.amount), 2))
chart = BarChart(labels, [series])
labels = ["Jan", "Feb", "Mar", "Apr", "May", "Jun"]
series = Series("Revenue", [12000, 15000, 14000, 18000, 21000, 25000])
filterRow = Stack([daysSelect, daysLabel], "row")
daysSelect = Select("days", [SelectItem("7", "7 days"), SelectItem("30", "30 days"), SelectItem("90", "90 days")], null, null, $days)
daysLabel = TextContent("Showing last " + $days + " days")
table = Table(["Product", "Region", "Amount"], @Each(rows, "r", [r.product, r.region, r.amount]))
rows = [{product: "Keyboard", region: "EU", amount: 4200}, {product: "Mouse", region: "US", amount: 3100}, {product: "Monitor", region: "EU", amount: 9800}, {product: "Dock", region: "APAC", amount: 2600}]
actions = Buttons([explainBtn, docsBtn])
explainBtn = Button("Explain this chart", @ToAssistant("Explain the revenue chart", {chart: "revenue"}))
docsBtn = Button("Open docs", @OpenUrl("https://openui.com"))
"""

LIVE = """\
root = Card([header, note, metrics, chart, status])
header = InlineHeader("Live Dashboard", "Query refreshSeconds polls a local tool - no re-stream")
note = Callout("Live", "Data below updates every 2 seconds from the host tool_provider.", "success")
live = Query("live_sales", {}, {total: 0, points: [], tick: 0, top: "-"}, 2)
metrics = Stack([totalMetric, tickMetric, topMetric], "row")
totalMetric = MetricIndicator("Revenue (live)", live.total)
tickMetric = MetricIndicator("Poll #", live.tick)
topMetric = MetricIndicator("Top product", live.top)
chart = LineChart(["t-7", "t-6", "t-5", "t-4", "t-3", "t-2", "t-1", "now"], [Series("Sales/min", live.points)])
status = TextContent("Last poll tick: " + live.tick + " - total " + live.total)
"""

FORM = """\
root = Card([header, form])
header = InlineHeader("Create ticket", "Form state travels with the action event")
$title = ""
$priority = "medium"
$tags = []
tickets = Query("list_tickets", {priority: $priority}, {rows: []})
create = Mutation("create_ticket", {title: $title, priority: $priority})
form = Form("ticket", [titleInput, prioritySelect, tagGroup, urgent, due, saveBtn, result, list])
titleInput = Input("title", "What broke?", "text", {required: true, minLength: 3}, $title)
prioritySelect = Select("priority", [SelectItem("low", "Low"), SelectItem("medium", "Medium"), SelectItem("high", "High")], null, null, $priority)
tagGroup = CheckBoxGroup("tags", ["bug", "ui", "billing"], $tags)
urgent = SwitchGroup("flags", ["urgent", "customer-facing"])
due = DatePicker("due", null)
saveBtn = Button("Create ticket", Action([@Run(create), @Run(tickets), @Reset($title)]))
result = TextContent("Mutation status: " + create.status)
list = Table(["Title", "Priority"], @Each(tickets.rows, "t", [t.title, t.priority]))
"""

SHOWCASE = """\
root = Card([header, tabs, accordion, callouts, tags, pie, code, sep, footer])
header = InlineHeader("Component showcase", "Tabs, accordion, callouts, pie, code")
tabs = Tabs([Tab("Overview", [overviewText, progress]), Tab("Details", [detailText, slider])])
overviewText = MarkDownRenderer("## Overview\\nRendered **natively**, no browser.")
progress = Progress(72)
detailText = TextContent("Drag the slider; state binds two ways.")
$volume = 40
slider = Slider("volume", 0, 100, 40, $volume)
accordion = Accordion([AccordionItem("What is OpenUI Lang?", [TextContent("One statement per line; the model streams UI, the client renders it.")]), AccordionItem("Why Dear PyGui?", [TextContent("Native desktop Python - tools, dashboards, internal apps.")])])
callouts = Stack([Callout("Heads up", "Unknown components are dropped, the rest renders.", "warning"), TextCallout("Streaming partials render too.")])
tags = TagBlock([Tag("python"), Tag("dearpygui"), Tag("openui")])
pie = PieChart(["Desktop", "Web", "Mobile"], [Series("Share", [45, 35, 20])])
code = CodeBlock("root = Card([title])\\ntitle = TextContent(\\"hi\\")", "openui")
sep = Separator()
footer = TextContent("Volume: " + $volume)
"""

PROGRAMS = {
    "dashboard": DASHBOARD,
    "live": LIVE,
    "form": FORM,
    "showcase": SHOWCASE,
}
