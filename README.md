<p align="center"><img src=".github/assets/banner.svg" alt="Agent Team, an LLM skill. Split work across AI agents without losing track of who does what. Shown as a graph of roles where the link that closes a loop in the order of work lights red." width="100%"></p>

# Agent Team

[![build](https://img.shields.io/github/actions/workflow/status/EauDoon/agent-team-os/ci.yml?branch=main)](https://github.com/EauDoon/agent-team-os/actions)
[![license](https://img.shields.io/github/license/EauDoon/agent-team-os)](https://github.com/EauDoon/agent-team-os/blob/main/LICENSE)
[![last commit](https://img.shields.io/github/last-commit/EauDoon/agent-team-os)](https://github.com/EauDoon/agent-team-os)

Split work across AI agents without losing track of who does what. Agent Team is an LLM skill, a folder of instructions that your agent loads, with a set of offline tools. It turns a plan into briefs, the written instructions for each agent. It shows which briefs can go out now, and it has you accept each output before the next agent builds on it.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset=".github/assets/board-dark.png">
  <img src=".github/assets/board-light.png" alt="The plan board. Four roles in three waves: an accepted Analyst, a Maker and a Writer that are ready to send, and a waiting Auditor. The Maker's full brief is open beside the map." width="100%">
</picture>

It works with any agent that reads skills. Your host, the app that runs your agents such as Claude Code or Codex, starts them and controls their access. Agent Team does neither.

## Install

```sh
npx skills add EauDoon/agent-team-os
```

That uses the open source [skills](https://github.com/vercel-labs/skills) installer, which finds the folder your agent reads. Without Node, use Python 3.11 or later and a copy of this repository:

```sh
git clone https://github.com/EauDoon/agent-team-os
cd agent-team-os
python3 scripts/install_skill.py --project path/to/project
python3 scripts/install_skill.py --project path/to/project --host claude-code
```

The first install command writes `.agents/skills/agent-team-os/`, which Codex and many other agents read. The second is for Claude Code and writes `.claude/skills/agent-team-os/`. Neither replaces an existing copy. Add `--compare` to check a copy against this source.

Then ask for it by name:

> Use Agent Team to plan a comparison of three vendors from the files in `quotes/`. Show me the plan before you send anything.

The host decides when to load a skill on its own. Automatic selection is [not verified](evals/README.md).

## Use it without an agent host

Clone or download this repository, then open `docs/board.html` from that folder in a browser. It is one offline page: draw the plan, clear the checks, copy each brief and mark outputs as accepted. See the [plan board guide](docs/plan-board.md).

In a terminal, from the repository folder and with no packages to install, check a plan, print its briefs, record an accepted output and save the page:

```sh
python3 scripts/team.py status templates/plans/internal-tool.json
python3 scripts/team.py briefs templates/plans/internal-tool.json
python3 scripts/team.py briefs templates/plans/internal-tool.json --accepted checks --input checks=checks.md
python3 scripts/team.py board templates/plans/internal-tool.json --accepted checks --input checks=checks.md --output board.html
```

Save progress for a later session, then check what still blocks a specific role. With the example below, only the usage notes remain to be accepted before review.

```sh
python3 scripts/team.py status templates/plans/internal-tool.json --accepted checks --accepted build --sent usage --input checks=checks.md --save-progress progress.json
python3 scripts/team.py status templates/plans/internal-tool.json --resume progress.json --explain review
python3 scripts/team.py briefs templates/plans/internal-tool.json --resume progress.json --accepted usage
```

Use `--resume` with status, briefs or board. Progress keeps IDs and input locations, so keep it local. It applies only to the exact plan bytes. Save updates to a new filename. The original plan and progress stay unchanged.

To review a handoff, compare the current status with an earlier snapshot. To correct an accepted output, reopen it and save the revised state separately.

```sh
python3 scripts/team.py status templates/plans/internal-tool.json --resume progress.json --accepted usage --input usage=docs/usage.md --save-progress later.json
python3 scripts/team.py status templates/plans/internal-tool.json --resume later.json --compare-progress progress.json
python3 scripts/team.py status templates/plans/internal-tool.json --resume later.json --invalidate checks --save-progress revised.json
```

The comparison names assignments that gained or lost acceptance, dispatch or input locations. It flags changed locations without printing their values. Both files must match the same plan. Repeat `--invalidate ID` for accepted outputs that need rework. This clears those acceptances, dependent acceptances and their input locations. It also removes dependent briefs from the sent list. Other work stays in place. This updates local tracking only. Tell anyone working on a withdrawn brief to pause.

For a dispatch that needs complete input locations, use `briefs --require-inputs`. It lists the missing dependencies before printing or saving any brief. Locations are labels for the recipient. The command does not open them.

```sh
python3 scripts/team.py briefs templates/plans/internal-tool.json --accepted checks --input checks=checks.md --require-inputs --output-dir briefs
```

If an export stops halfway, repeat the command with `--complete-dir`. It checks every selected file before writing, keeps identical briefs and prints only the paths it creates. A changed brief stops the export. Unrelated files stay in place.

Copy one of the three [starter plans](templates/plans) to begin your own.

## What the checks catch

- Two roles that would write the same file, or a folder and a file inside it.
- A loop in the order of work, or a role that needs an output nobody produces.
- A missing brief field, an unknown field or a duplicate output.
- Notes on weak wording, such as an open-ended access scope or a stop condition that says only "when done".

A passing plan is well formed. It can still be the wrong plan, and a role boundary is not a security boundary.

## The role brief contract

| Field | What to write |
| --- | --- |
| Role | Who owns this piece of work? |
| Access scope | Which sources, tools and actions are allowed? |
| Task | What question or deliverable belongs to this role? |
| Evidence | What must they inspect or cite? |
| Output contract | What should they return, in what form, and to whom? |
| Stop condition | What counts as done, blocked, or outside scope? |

A brief works when someone who knows nothing else could do the job and know when to stop. The skill includes [weak and strong wording for each field](skill/agent-team-os/references/briefs.md).

## Go further

- [Operator quickstart](docs/operator-quickstart.md): record sources, hand work over and close a review, from start to finish.
- [Planning workspace](docs/planning-workspace.md): compare staffing, deadlines and blockers.
- [Connect specification](connect.md): exchange requests, handoffs, status and results with another agent system.
- [Tool list](docs/showcase.md#operator-tools) and [architecture map](docs/architecture.html).
- [Package verification](docs/package-verification.md): build `agent-team-2.10.0.zip` from source you reviewed and compare every byte. The [releases page](https://github.com/EauDoon/agent-team-os/releases) lists the archives that were published.

[Contributing](CONTRIBUTING.md) · [Changelog](CHANGELOG.md) · [Provenance](PROVENANCE.md) · [MIT License](LICENSE)
