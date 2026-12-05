# US Stock AI Research Showcase

A read-only research runtime for US stocks. A host, such as a Grok Bot, writes an evidence bundle. One deterministic process then checks that bundle, describes indicators, applies an example strategy, updates a simulated ledger, and commits the result. Later reads replay that commit. They do not fetch prices again.

This repository is the public engineering showcase. The production research rule and any private valuation or account inputs are not included. Where the runtime needs a weight, it uses two textbook strategies behind one interface: a 20/50 simple-moving-average crossover, and a 14-session RSI midline. Neither is fitted, and neither is a recommendation.

The figures below are drawings of a synthetic bundle produced by `scripts/dashboard_demo.py`. They are not market data.

## Related project

[qqp-cd-backtest-showcase](https://github.com/Xiaoxun-Liu/qqp-cd-backtest-showcase): Causal backtest engine: next-open fills, fees and slippage, buy-and-hold and DCA benchmarks, and no-lookahead tests.

## Dashboards

![Synthetic daily dashboard with price, moving averages, RSI, a simulated book, and quality gates](docs/images/daily_dashboard.png)

![Synthetic weekly dashboard derived from the same daily series](docs/images/weekly_dashboard.png)

The daily figure is one committed snapshot. Shading marks sessions where the example SMA weight is 1. The weekly candles are derived from those daily bars. A week with fewer than five weekday sessions is omitted rather than padded. The amber weekly line is a display average, not a second rule. Both figures report zero live observations because the bundle is synthetic and the calendar is uncertified.

## Architecture

Three logical roles share one process. They are responsibilities, not three deployed bots. Only the runtime writes the canonical store, so the roles cannot each pull a different snapshot.

```mermaid
flowchart TB
  host[Host writes an evidence bundle]
  archive[Content-addressed raw archive]
  gates[Quality gates]
  features[Indicators and example strategies]
  books[Simulated ledger]
  commit[Single atomic commit]
  views[JSON, Markdown, and dashboards]
  host --> archive --> gates
  gates -->|permit| features --> books --> commit
  gates -->|blocked| commit
  commit --> views
```

| Role | Owns | Must not |
| --- | --- | --- |
| Data and quality | Artifact hashes, timestamps, calendar claims, gate results | Guess a label, fill a missing bar, or read an account |
| Research | Causal indicators and `target(strategy, closes)` | Skip a failed gate or open the database |
| Ledger and report | Append-only simulated books, observations, exports | Rewrite a first price or send an order |

Public calls are `research.run` and `research.read`. A bootstrap or a replay cannot create a live observation. A live tick can create one only when the symbol has a live permit: recorded evidence, a certified calendar that is not itself synthetic, and every required gate passed.

## Design principles

- One run commits quality, indicators, example weights, and simulated books from the same evidence root. A read does not refresh anything.
- Unknown stays unknown. A missing adjustment, calendar, or timestamp is not coerced to a default, and a failed gate blocks that symbol.
- Prices are decimal strings. A JSON number is rejected so a binary float cannot become a price.
- The same command returns the same commit. A revised bar is kept beside the old payload and blocks the symbol. The runtime does not pick a winner.
- Bars that become knowable after the frozen cutoff stay out of the feature window. An old commit, and a read with an earlier `as_known_at`, cannot see later facts.
- Horizon checks at 5, 10, and 20 sessions do not count the discovery session. A missing target session is null. The next available session is not a substitute.
- The simulated book is long-only and rebuildable from its events. A decision uses only earlier closes and fills at the next open. It is not an order and it does not read an account.
- The command line refuses in-process internet sockets. Zero market calls are `not_applicable`, not a 100% success rate.
- Synthetic output is labeled synthetic. It cannot be promoted into a live observation.

The longer form of these contracts is in [docs/DESIGN.md](docs/DESIGN.md).

## Run the demo

Python 3.11 or newer. From the repository root:

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python scripts/dashboard_demo.py --output docs/images --bundle examples/synthetic
```

The script writes a deterministic weekday bundle for three synthetic series, `SYN-A`, `SYN-B`, and `SYN-C`, covering 2022-01-03 through 2024-11-29. It commits that bundle and redraws the two figures. No market-data service is contacted.

Inspect the same snapshot with the runtime:

```bash
.venv/bin/python -m research run \
  --bundle examples/synthetic \
  --workspace var/demo-workspace \
  --namespace demo \
  --request-id demo-1 \
  --cutoff 2024-11-29T21:00:00Z \
  --intent bootstrap

.venv/bin/python -m research read \
  --workspace var/demo-workspace \
  --commit <commit_id from the run command> \
  --format markdown
```

`var/` is local state and is not part of the source tree. Repeating a run with the same request id, cutoff, and bundle returns the original commit.

## Tests

The suite builds temporary bundles. It does not need a network connection or a private data fixture.

```bash
.venv/bin/python -m unittest discover -s tests -v
```

Details are in [docs/TESTING.md](docs/TESTING.md).

## Layout

```text
research/            run/read runtime: intake, gates, indicators, replay, ledger, store
stock_ai/            synthetic dashboard drawing
scripts/dashboard_demo.py
examples/synthetic/  committed synthetic bundle
docs/DESIGN.md
docs/TESTING.md
docs/images/         daily and weekly dashboard figures
tests/
```

The intake path reads a bundle directory, checks SHA-256 bytes, and refuses a path that leaves the directory. The store keeps those bytes as content-addressed blobs and commits gate rows, bar versions, and the snapshot in one transaction. A second process cannot take the writer lock. A reader is opened read-only.
