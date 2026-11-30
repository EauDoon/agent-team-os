# Agent Team 2.2.0

Share the numeric evidence for a selected range of planning revisions in a portable file. The [planning handoff walkthrough](planning-handoff.md) covers export, independent digest verification, forecast comparison and the private alias lookup.

## Existing workspaces

Database formats 1 and 2 work directly with the export command. Export does not migrate the source database. Use the 2.2 reviewer for `agent-team-planning-handoff/v1`. Retain the export receipt independently when the recipient needs to check the exact bytes.

## Corrected deadline classification

The planner now reports certain lateness when the entire known completion interval follows the deadline. Rows include minimum and maximum lateness while the exact delay can remain unknown.
