# Weak and strong wording for each field

Every example is fictional.

| Field | Weak | Strong |
| --- | --- | --- |
| Role | Expert engineer | Auditor of the import script |
| Access scope | The repo, read-only | Read `src/import.py`, `tests/` and the three sample files in `samples/`. Run the test suite. Change no file. |
| Task | Review the code | Find inputs that make the import lose or duplicate a row. |
| Evidence | The code | The script, the sample files and a test run you started. Cite the line or the command for each finding. |
| Output contract | A report | A table of findings: input, observed result, expected result, line. Finish with pass or revise. |
| Stop condition | When done | Stop after every sample and each edge case in `checks.md` has a result. Report blocked if the suite does not run. |

## Signs that a brief will fail

- **The task has an "and" in the middle.** Split it, unless one agent needs the
  same evidence for both halves.
- **The output contract describes effort.** "Look carefully at" cannot be judged.
  Name the artifact and what makes it acceptable.
- **The evidence is a summary written by another role.** Give the reviewer the
  original source as well, or it can only agree.
- **The reviewer is told the expected answer.** Pass the criteria and the
  artifact. Leave out the author's conclusion.
- **Two roles share a file.** One owns it. The other returns proposed changes.
- **The scope allows more than the task needs.** Remove it. A role cannot misuse
  access it never had.

## Decide what each role receives

`scripts/team.py briefs` adds the objective, the completion test, the files the
role may write, its accepted inputs and who reads the result. It leaves the six
fields as you wrote them. Put anything else the agent needs in `evidence`, since
it cannot see your conversation.

## Shapes that often fit

| Shape | Plan to copy |
| --- | --- |
| Read several sources separately, then compare and review | `templates/plans/vendor-comparison.json` |
| Fix the checks, build and document in parallel, then review | `templates/plans/internal-tool.json` |
| Map, set requirements, design in parallel, then walk through cases | `templates/plans/support-workflow.json` |
