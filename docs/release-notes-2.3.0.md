# Agent Team 2.3.0

A saved forecast can miss a deadline even when current workers can meet it by reordering assignments. Use `planner.py DATABASE deadline-check` to check all outstanding deadlines together. The [decision guide](deadline-check.md) explains how to verify the schedule, interpret a proven shortfall and test one extra slot in a role without increasing total staffing.

The command reads existing format-1 and format-2 databases and can pin a saved revision. It uses Python's standard library. A search limit or unresolved operator decision leaves feasibility unknown. No workspace migration is required.
