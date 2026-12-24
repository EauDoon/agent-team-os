# Plan, brief and track the work

Use the plan board in a browser or `scripts/team.py` in a terminal. Both read
the same [routing plan](routing-plans.md), apply the same checks and write the
same brief text. One difference: a browser cannot see a repeated key in a JSON
file, which `team.py` refuses. Neither starts an agent, sends a message or grants access.

## Open the board

Open [`board.html`](board.html) from a checkout, an extracted package or an
installed skill. It is one file. It loads nothing from the network, and your
plan stays in the browser until you save it.

1. Pick a starter plan under **Start from**, or press **Open plan** to load a
   JSON file.
2. Write the outcome and the test that proves it is finished.
3. Select a role on the map. **Edit role** holds the six brief fields, the
   outputs it needs and the files it may write.
4. Clear the checks under the map. Briefs stay locked while the plan fails a
   check. Notes do not lock anything; read each one and decide.
5. Press **Copy** on the map to take every brief that can start now, or
   **Copy brief** for one role. Paste each brief into its own agent. The board
   marks a ready brief as sent once you copy it, and leaves it out of the next
   copy.
6. Open the returned output and compare it with the output contract. Enter where
   it is, then press **Accept output**. The next roles become ready, and their
   briefs name the output you accepted.
7. Press **Save plan** to download the JSON.

The browser keeps the last plan in its local storage, so a reload brings it back.
**Undo** reverses the last change.

## Use the terminal

```sh
python3 scripts/team.py status templates/plans/internal-tool.json
```

```text
Build a small fictional work-item tracker that adds, lists and filters items with a title, owner, status and note.
team route, 4 assignments, 3 waves, 0 sent, 0 accepted

Wave 1
  ready     checks  Analyst -> acceptance-checks  writes checks.md
Wave 2
  waiting   build   Maker -> tracker  after checks  writes src, tests
  waiting   usage   Writer -> usage-notes  after checks  writes docs
Wave 3
  waiting   review  Auditor -> review-findings  after checks, build, usage

Send next: checks
```

Print the briefs that can start, then the next ones once an output is accepted:

```sh
python3 scripts/team.py briefs templates/plans/internal-tool.json
python3 scripts/team.py briefs templates/plans/internal-tool.json --accepted checks --input checks=checks.md
```

| Option | Effect |
| --- | --- |
| `--accepted ID` | Marks an output you accepted. Repeat it for each one, on any command. Accept dependencies before the roles that use them. |
| `--sent ID` | Marks a brief that is already with an agent, so it is not printed again. It can stay on the command line after its output is accepted. |
| `--input ID=PATH` | Writes the place of an accepted output into the briefs that need it. `ID` is the assignment's `id`. |
| `--assignment ID` | Renders one named role in any state. Repeat it for more. A brief names each output that is not accepted yet. |
| `--all` | Renders every role in wave order. |
| `--output-dir DIR` | Writes one Markdown file per brief. It never replaces a file. It also names each brief that it did not save and the outputs that brief waits for. |
| `briefs --complete-dir` | With `--output-dir`, keeps matching files in the folder and writes only the missing briefs. |
| `briefs --require-inputs` | Prints or saves nothing until each brief has its accepted inputs and their places. |
| `status --save-progress FILE` | Saves accepted outputs, their places and sent briefs to a new file. |
| `--resume FILE` | Restores that progress, on any command, for the same plan file. |
| `status --compare-progress FILE` | Shows what changed since an earlier progress file. |
| `status --invalidate ID` | With `--resume`, reopens an accepted output and the work that depends on it. |
| `status --explain ID` | Shows what one role still waits for. |
| `status --json` | Prints the waves, the ready list and the notes as JSON. |
| `status --strict` | Exits 1 when the plan has a note. |

When the plan has a `budget`, `max_parallel` limits how many briefs are out at
once. A sent brief keeps its place until you accept its output. The status output
lists the others as ready later.

Save a page to share, with the plan, your progress and the places of accepted outputs inside it:

```sh
python3 scripts/team.py board templates/plans/internal-tool.json --accepted checks --input checks=checks.md --output tracker-board.html
```

The command never replaces a file, so use a new name each time. Anyone who has
that page can read the whole plan. If a browser holds local
changes to the page, it shows them with a button that returns to the saved plan.

## What a brief contains

The six fields appear word for word. The tool adds what the plan already states:
the overall objective, the completion test, the files the role may write, the
accepted outputs it receives, who reads its result, and five lines to report at
the end. The receiving agent sees
nothing else, so name each source by a path it can open or put the text in the
plan. An accepted output without a recorded place shows
`<add the path or paste it here>`.

## Read the notes

A plan can pass every check and still be hard to act on. Notes point at wording
that often causes trouble:

- a blank field;
- an access scope that reads as open-ended;
- a read-only scope on a role that is assigned files to write;
- a stop condition that covers completion only;
- the same task given to two roles;
- written files that no later role reads;
- a team route with one role.

They match a short list of phrases and simple structure. A plan with no notes
can still be a poor plan, and a note can be wrong for your case.

## Limits

- Ready means that every dependency was accepted. It does not authorize work.
- Sent means that you copied or named the brief. Neither tool knows whether an
  agent received it.
- Accepting an output records your decision. Neither tool opens the output.
- Two tabs on the same page share one stored plan. The last change wins.
