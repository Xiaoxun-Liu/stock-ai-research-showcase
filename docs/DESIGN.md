# Design

This note is the public shape of the runtime. It keeps the engineering
contracts and leaves the private research rule unpublished. Where a weight
is required, the showcase uses the textbook strategies in `research/strategy.py`.

## Problem

A research workflow has to keep raw evidence, fail closed, and remember the
first time something was knowable. A later price, a revised bar, or a second
pass over history must not be written back into that first record. The host
that captures data and the process that studies it are different trust
boundaries. The runtime has to be able to publish a clearly paused result.
It must not invent a timestamp, a calendar, or an adjustment in order to
produce a weight.

## Caller view

```text
research.run(bundle_ref, Bootstrap | Replay | LiveTick) -> CommitReceipt
research.read(RunReport | SymbolReport | SignalReport | ExportReport) -> view
```

One `run` call qualifies the bundle, describes indicators, applies the
example strategies, updates simulated books, and commits those results
together. `read` does not fetch data and does not rewrite the commit.
`Bootstrap` and `Replay` never create a live observation. A `LiveTick`
creates one only when the symbol holds a live permit.

There is no second public path for accepting orders or advancing an account.

## Shape

Three logical roles share one process and one writer:

| Role | Owns | Must not |
| --- | --- | --- |
| Data and quality | Artifacts, hashes, calendar claims, quality gates | Guess a label, fill a bar, or read an account |
| Research | Indicators and the example-strategy interface | Skip a failed gate or write the database |
| Ledger and report | Simulated books, observations, exports | Rewrite a first price or send an order |

The host writes an evidence bundle into an inbox. The runtime archives the
bytes, then commits. Roles return values. Only the runtime opens the writer.

```mermaid
flowchart TB
  host[Host writes an evidence bundle]
  archive[Content-addressed archive]
  gates[Quality gates]
  features[Indicators and example strategies]
  books[Simulated ledger]
  commit[Single atomic commit]
  views[Read-only JSON, Markdown, and dashboards]
  host --> archive --> gates
  gates -->|permit| features --> books --> commit
  gates -->|blocked| commit
  commit --> views
```

## Contracts that stay in force

- Prices are decimal strings. A JSON number is rejected, so a binary float
  cannot become a price. Unknown stays unknown: it is not coerced to zero,
  false, or a default adjustment.
- An artifact path cannot leave the bundle, and a symlink is not accepted.
  The manifest hash has to match the bytes. A mismatch rejects the run
  before a commit exists.
- The same command identity returns the original commit. A new request id is
  a new command. The identity does not include a moving retry clock.
- The same lineage with a different payload is a revision. Both payloads are
  kept. The symbol is blocked. The runtime does not pick a winner.
- Bars whose known time is after the frozen cutoff are excluded from
  features. A missing known time on an in-range bar blocks the symbol.
- A descriptive permit allows indicators and simulated books. A live permit
  also requires recorded evidence and a certified calendar that is not itself
  synthetic. Synthetic evidence cannot be promoted by setting a flag.
- `Bootstrap` and `Replay` suppress live observations even when the gates
  would allow them.
- An observation's discovery session is not counted in the 5, 10, and 20
  session checks. A missing target session is null. The next available
  session is not a substitute. An uncertified calendar produces nulls rather
  than a measured change. The measured value is a price change from the
  decision session's close, not an execution profit.
- `read` of an old commit, and `read` of an observation with an earlier
  `as_known_at`, cannot see later bars or later revisions.
- The database has one writer. Blob bytes are fsynced and checked against
  their hash before a transaction references them. A reader is opened
  read-only.
- The command-line entry point refuses internet sockets in-process. That
  guard is not a host firewall. Zero market calls are reported as
  `not_applicable`, not as a 100% success rate.
- The commit acknowledgement time is `unknown` unless a separate observation
  of that clock was recorded. File modification time is not used as a
  substitute.

## Example strategies

`target(strategy_id, closes)` receives a prefix of completed closes and
returns a weight of 0 or 1.

| Id | Rule | Warmup |
| --- | --- | --- |
| `sma-crossover-example` | Weight 1 when the 20-session average is strictly above the 50-session average. Equality is flat. | 50 closes |
| `rsi-midline-example` | Weight 1 when 14-session Wilder RSI is strictly above 50. | 15 closes |

The lengths are the usual textbook settings. They are not searched or
fitted. Simulated fills use the next session's open, so the decision does
not see the execution session. Books are long-only, append-only, and
rebuildable. Fees and slippage are explicit assumptions. A short position,
negative cash, and moving a loss onto another book are rejected.

## Tradeoffs

- One writer can pause the whole snapshot. In return, the permit, the
  observations, and the books come from the same evidence root.
- A failed gate produces no example weight for that symbol. In return, the
  runtime does not quietly drop to a weaker rule.
- Horizon values stay null when the calendar is uncertified. In return, a
  demo cannot be mistaken for a measured study.
- The example strategies are crude. In return, the interface is easy to
  audit and is clearly labeled as an example.

## What this showcase does not claim

The figures in `docs/images/` are drawings of the synthetic bundle. They are
not market data and they are not a performance record. A passing test shows
that the runtime obeyed these contracts on constructed input. It does not
show that either example strategy has economic value.
