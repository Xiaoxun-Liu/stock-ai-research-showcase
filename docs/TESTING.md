# Testing

The tests are ordinary `unittest` modules. They build temporary bundles.
They do not need a network connection, a market-data fixture, or an account.

From the repository root, with the matplotlib requirement installed:

```bash
python3 -m unittest discover -s tests -v
```

A smaller slice:

```bash
python3 -m unittest tests.test_quality_and_pipeline tests.test_replay_ledger_strategy -v
```

What the suite covers:

- Hash mismatch, escaped paths, and JSON numbers are rejected before a commit.
- A bad price or an unknown adjustment blocks that symbol and does not invent indicators.
- A bar that becomes knowable after the cutoff stays out of the feature window.
- A revised payload is retained and blocks the symbol. An identical reimport does not.
- Repeating a command returns the same commit.
- A second process cannot take the writer lock, and a reader cannot write.
- Synthetic evidence cannot create a live observation. Recorded evidence with a certified calendar can, and a missing horizon stays null instead of skipping ahead.
- An old commit and an earlier `as_known_at` hide later facts.
- The simulated book charges fees, rejects a short, rebuilds from its events, and does not use the execution session's close when it decides.
- Both example strategies share `target`, and a short prefix is refused.
- The in-process socket guard rejects an internet socket.
- `scripts/dashboard_demo.py` writes two non-empty PNG dashboards and reports zero live observations.

The command-line runtime installs the socket guard. The library calls used by the tests do not, so a test can install and remove the guard without affecting the rest of the process.

Regenerate the committed figures after a code change:

```bash
python3 scripts/dashboard_demo.py --output docs/images --bundle examples/synthetic
```

That command also rewrites `examples/synthetic` and `var/demo-workspace`. The workspace directory is local state and is not part of the source tree.
