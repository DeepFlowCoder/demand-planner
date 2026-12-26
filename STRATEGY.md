# demand-planner Strategy

## Vision

<!-- vision: author-approved 2026-12-26 -->

`demand-planner` exists so that a store manager can decide tomorrow's supplier orders with a number they can check, and see what each product line costs in pesos.
It serves the store manager who orders every morning, and it turns the store's daily sales and stock into a suggested order with a reason on every line.
It owns exactly one thing: the suggested order, and the measurement that says whether that order costs less than last week's rule.

### Who the page is for

The manager page is for the store manager, who edits the order and confirms it.
The case study in the README is for the reader who asks whether the method works, and it says what its numbers do and do not show.
Head office, suppliers and investors are not users of the page; a view for them is a new scope, not a tweak of this one.

### Decisions are priced in pesos

A forecast is judged by what its order costs in pesos over a day-by-day replay: lost sales, waste and inventory together.
Forecast error is reported, and it never decides alone.
One rule beats another only when the paired 95% interval of their cost difference, over the same stores, excludes zero.
When that interval includes zero, the text says the two cannot be separated; it never calls the difference a saving.

### The manager keeps the order

The tool suggests, explains each line in words with its numbers, and lets the manager edit before anything is saved.
The tool does not send orders to suppliers, and it does not write to any system of the chain.
A quantity without a reason on screen is a defect, not a missing feature.

### Local and simple by default

Sales and stock files are processed on the computer that runs the command, which makes no network connections.
The default forecaster runs without keys, downloads or a GPU on one CPU, and fits in the nightly run.
A heavier model is accepted only if it fits those limits and wins on the paired interval.
The MCP server is read-only, local and limited to one folder.
Saved orders belong to the person who made them, can be deleted, and CSV exports neutralize spreadsheet formulas.

### Claims stay inside the data

The data are fictitious, so the results show that a method works when the generator's effects are present, not that a real chain behaves the same way.
A model trained on sales cut by stockouts first estimates the demand the shelf hid, because cut sales are not demand.
A pilot keeps a control arm and a twin world, and its estimate is judged against the twin's truth; if the two disagree, the pilot estimator is what is in question.

### Scope

The project is not an ERP, a purchasing system, a supplier portal, or a multi-store login for a whole chain.
Real sales and stock enter the project only after a store's manager has agreed in writing and that store's current rule is measured against the tool.
Until then the repository holds fictitious data only, and real files stay on the computer that uses them; they are never committed.
The repository holds itself to its own standard: tests run in CI, README figures are generated from results, and every decision that changes a winner is recorded in `docs/decisions/`.

A change aligns when it makes a suggested quantity easier to check against its reason, lowers the peso cost of the replay, or keeps sales and stock on the manager's computer.
A change should be resisted when it sends sales or orders off the computer without consent, adds a write path to the MCP server, claims a saving whose interval includes zero, or adds a model that needs keys, downloads or a paid plan to run the nightly chain.
