# Agent Team 2.0.0

Agent Team now saves planning decisions across sessions. Start with an existing routing plan, model staffing and deadlines in independent scenarios, then record acceptance, exceptions and recovery decisions. The [operator walkthrough](planning-workspace.md) gives a runnable example and explains how to interpret incomplete forecasts.

## Upgrade from 0.6.0

Run `scripts/planner.py DATABASE init PLAN --actor NAME --reason TEXT` with Python 3.11 or later. Supply a new database path on local storage. Record any previously accepted outputs in dependency order. Existing wire contracts, checks, inspections and packages need no record conversion. The planner uses SQLite from the Python standard library.

The changelog includes the source changes accumulated since the last package version. A published release requires its own tag and package provenance.
