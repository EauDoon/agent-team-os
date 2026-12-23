#!/usr/bin/env python3
"""Refresh the copies that let the skill and the plan board work on their own.

An installed skill holds only its own folder, so the tools, schemas and
templates it names are copied into ``skill/agent-team-os/`` at the same relative
paths. The board page opens without a server, so the plan schema and the starter
plans are embedded in it. ``scripts/validate.py`` fails when a copy is stale.
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

try:
    from .version import add_version_flag
except ImportError:
    from version import add_version_flag

ROOT = Path(__file__).resolve().parents[1]
SKILL = 'skill/agent-team-os'
BOARD = 'docs/board.html'
STARTERS = (
    ('Compare vendors', 'templates/plans/vendor-comparison.json'),
    ('Build a small tool', 'templates/plans/internal-tool.json'),
    ('Design a workflow', 'templates/plans/support-workflow.json'),
)
BUNDLED = (
    'VERSION',
    BOARD,
    'schemas/audit-closure.schema.json',
    'schemas/connect-v0.2.schema.json',
    'schemas/connect.schema.json',
    'schemas/evidence-ledger.schema.json',
    'schemas/role-brief.schema.json',
    'schemas/routing-plan.schema.json',
    'scripts/author.py',
    'scripts/check.py',
    'scripts/contracts.py',
    'scripts/inspect_records.py',
    'scripts/team.py',
    'scripts/version.py',
    'scripts/workflows.py',
    'templates/audit-closure.json',
    'templates/evidence-ledger.json',
    'templates/plans/internal-tool.json',
    'templates/plans/support-workflow.json',
    'templates/plans/vendor-comparison.json',
)


def embed(page: str, element: str, value: object) -> str:
    """Replace the content of one inert JSON script element."""
    pattern = re.compile(r'(<script type="application/json" id="' + element + r'">)(.*?)(</script>)', re.S)
    if len(pattern.findall(page)) != 1:
        raise ValueError(f'the board needs exactly one {element} element')
    data = json.dumps(value, ensure_ascii=True, separators=(',', ':')).replace('<', chr(92) + 'u003c')
    return pattern.sub(lambda found: found.group(1) + data + found.group(3), page)


def expected_board(root: Path = ROOT) -> str:
    """Return the board page with its embedded schema and starter plans up to date."""
    def load(relative: str) -> object:
        return json.loads((root / relative).read_text(encoding='utf-8'))

    page = (root / BOARD).read_text(encoding='utf-8')
    page = embed(page, 'plan-schema', load('schemas/routing-plan.schema.json'))
    return embed(page, 'starter-plans', [{'name': name, 'plan': load(path)} for name, path in STARTERS])


def stale(root: Path = ROOT) -> list[str]:
    """Name each generated file that differs from its source."""
    found = []
    if (root / BOARD).read_text(encoding='utf-8') != expected_board(root):
        found.append(BOARD)
    for relative in BUNDLED:
        copy = root / SKILL / relative
        if not copy.is_file() or copy.read_bytes() != (root / relative).read_bytes():
            found.append(f'{SKILL}/{relative}')
    return found


def sync(root: Path = ROOT) -> list[str]:
    changed = stale(root)
    if BOARD in changed:
        (root / BOARD).write_bytes(expected_board(root).encode('utf-8'))
    for relative in BUNDLED:
        copy = root / SKILL / relative
        copy.parent.mkdir(parents=True, exist_ok=True)
        copy.write_bytes((root / relative).read_bytes())
    return changed


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    add_version_flag(parser)
    parser.add_argument('--check', action='store_true', help='write nothing; exit 1 when a copy is stale')
    args = parser.parse_args()
    changed = stale() if args.check else sync()
    for relative in changed:
        print(('stale ' if args.check else 'updated ') + relative)
    return 1 if args.check and changed else 0


if __name__ == '__main__':
    raise SystemExit(main())
