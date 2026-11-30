# Agent Team 2.4.0

Use `planner.py DATABASE deadline-extension TASK --latest WAVE` to find a defensible date for one target with peer deadlines and staffing fixed. A proved minimum has both a valid schedule and evidence ruling out every earlier permitted date. When the search is inconclusive, a checked upper bound can still be useful.

The [worked operator guide](deadline-extension.md) includes a synthetic plan, independent calendar reasoning and a reversible trial on a fork. Existing planning database formats 1 and 2 can be read without migration. The deadline study performs no writes.
