<p align="center"><img src=".github/assets/banner.svg" alt="Agent Team, an LLM skill. A wire format and tool pack for bounded, evidence-backed multi-role work: a versioned role-brief contract, an interop specification, and Python checks for authored JSON. Shown as a graph of roles where the link that closes a dependency cycle lights red." width="100%"></p>

# Agent Team

[![build](https://img.shields.io/github/actions/workflow/status/EauDoon/agent-team-os/ci.yml?branch=main)](https://github.com/EauDoon/agent-team-os/actions)
[![license](https://img.shields.io/github/license/EauDoon/agent-team-os)](https://github.com/EauDoon/agent-team-os/blob/main/LICENSE)
[![last commit](https://img.shields.io/github/last-commit/EauDoon/agent-team-os)](https://github.com/EauDoon/agent-team-os)

Give each specialist a clear job, the evidence to use, and a point to stop. Agent Team supplies a shared format for briefs and handoffs. Your host runs the agents and controls their access; installing this skill does neither.

## Quick start

**Copy into the assistant where you want to use the skill:**

```text
Set up Agent Team from https://github.com/EauDoon/agent-team-os for this
project. Read skill/agent-team-os/SKILL.md. Check which instruction format
and project location my assistant supports, then adapt the setup before
saving. Keep the six required brief fields. Use it when work needs distinct
specialist handoffs or a handoff must be checked; skip simple solo tasks.
If automatic selection isn't supported, tell me how to say “use Agent Team.”
Don't overwrite existing instructions, dispatch work, or grant new access.
```

For a first brief, try: **“Use Agent Team to brief one reviewer on whether our launch checklist covers failed payments. Have them return the missing cases and their sources.”**

### Package and install

The installed skill is instructions only. For the optional tools, use Python 3.11+ from a reviewed checkout. Install into an existing project, then compare the copy:

```sh
python3 scripts/install_skill.py --project path/to/project
python3 scripts/install_skill.py --project path/to/project --compare
```

The installer writes to `.agents/skills/agent-team-os/` and refuses to replace an existing installation. Templates, schemas, and tools stay in the source package. Before using a release such as `agent-team-2.9.0.zip`, follow [package verification](docs/package-verification.md). Native automatic routing is [not verified](evals/README.md).

## The role brief contract

| Field | What to write |
| --- | --- |
| Role | Who owns this piece of work? |
| Access scope | Which sources, tools and actions are allowed? |
| Task | What question or deliverable belongs to this role? |
| Evidence | What must they inspect or cite? |
| Output contract | What should they return, in what form, and to whom? |
| Stop condition | What counts as done, blocked, or outside scope? |

Start with the [brief template](templates/role-brief.md), then check the authored JSON against the [schema](schemas/role-brief.schema.json). To try the tools on a shipped example:

```sh
python3 scripts/check.py plan templates/routing-plan.json --json
```

## Go further

- [Operator quickstart](docs/operator-quickstart.md): check a plan, evidence ledger or audit. A valid record doesn't establish truth or authorize action.
- [Architecture map](docs/architecture.html): open it from a checkout or extracted package to explore contracts and checkers offline.
- [Planning workspace](docs/planning-workspace.md): compare staffing, deadlines and blockers without dispatching work.
- [Connect specification](connect.md): exchange task, result and refusal records with another host.

[Provenance](PROVENANCE.md) · [MIT License](LICENSE)
