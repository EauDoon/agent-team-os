# Agent Team 2.10.0

This release makes a plan something you can see and send. It is the first published release since 0.6.0, so it also carries the source versions 2.0.0 to 2.9.0, which were never published. Python 3.11 or later and the standard library are enough.

## New in 2.10.0

- **Plan board.** One offline page where you draw a plan, clear its checks, copy the brief for each role and mark outputs as accepted. [Open the board](https://eaudoon.github.io/agent-team-os/board.html) or read [the guide](https://github.com/EauDoon/agent-team-os/blob/v2.10.0/docs/plan-board.md).
- **`scripts/team.py`.** The `status`, `briefs` and `board` commands do the same work in a terminal and write the same brief text.
- **A skill that works alone.** The installed folder now carries every tool, schema and starter plan that its instructions name.
- **Three starter plans.** A vendor comparison, an internal tool and a support workflow, in `templates/plans/`.
- **Install for Claude Code.** `python3 scripts/install_skill.py --project path/to/project --host claude-code`. The default is still `.agents/skills`.
- **More planning reviews.** Sign off several outputs in one decision and recall that decision later. Preview a change to staffing, effort, deadlines or holds before you record it.
- **Fixes.** The authoring guide runs from top to bottom. The [changelog](https://github.com/EauDoon/agent-team-os/blob/v2.10.0/CHANGELOG.md) lists the rest.

## Install

```sh
npx skills add EauDoon/agent-team-os
```

This command installs the current source on the main branch. To install exactly this release, download the archive below and follow [package verification](https://github.com/EauDoon/agent-team-os/blob/v2.10.0/docs/package-verification.md).

## Upgrade

- **From 0.6.0:** replace the installed skill folder. The installer does not overwrite an existing copy, so remove or rename the old one first. Existing briefs, plans and records need no conversion.
- **Planning workspace from 2.x source:** the first signoff recall changes the SQLite workspace to format 5, which earlier planners refuse to open. Make a backup with `scripts/planner.py backup` first if you still need an older planner.

## Limits

- Agent Team does not start agents. It prepares the plan and the text, and you or your agent host send it.
- A passing check shows that a plan or record is complete and consistent. It does not show that the work is true or good.
