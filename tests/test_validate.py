import contextlib
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from itertools import product
from pathlib import Path
from unittest.mock import patch

from scripts.contracts import violations
from scripts.package import files_for, version_for
from scripts.package import main as package_main
from scripts.sync_skill import BUNDLED, sync
from scripts.validate import Checker, _display_path, schema_problems
from scripts.sync_skill import BUNDLED, sync
from scripts.validate import main as validate_main


def _symlinks_supported() -> bool:
    """Return True when this platform lets the test user create symlinks.

    Windows requires elevation (or developer mode) to create symlinks, so the
    symlink-specific checks are skipped there instead of erroring.
    """
    with tempfile.TemporaryDirectory() as directory:
        base = Path(directory)
        target = base / "symlink-target"
        target.write_text("x", encoding="utf-8")
        probe = base / "symlink-probe"
        try:
            probe.symlink_to(target.name)
            return True
        except (OSError, NotImplementedError):
            return False
        finally:
            try:
                probe.unlink()
            except OSError:
                pass


SYMLINKS_SUPPORTED = _symlinks_supported()


class ValidateTests(unittest.TestCase):
    def test_package_version_cannot_escape_artifact_paths(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            version_path = root / "VERSION"
            version_path.write_text("1.2.3\n", encoding="utf-8")
            self.assertEqual(version_for(root), "1.2.3")

            for invalid in (
                "",
                "1.2",
                "01.2.3",
                "1.2.3-alpha",
                "../1.2.3",
                "1.2.3/../../escape",
            ):
                with self.subTest(version=invalid):
                    version_path.write_text(invalid, encoding="utf-8")
                    with self.assertRaisesRegex(ValueError, "semantic X.Y.Z"):
                        version_for(root)

    def test_invalid_rebuild_preserves_previous_release(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "project"
            (root / "scripts").mkdir(parents=True)
            for name in ("package.py", "version.py"):
                shutil.copy2(
                    Path(__file__).resolve().parents[1] / "scripts" / name,
                    root / "scripts" / name,
                )
            (root / "VERSION").write_text("0.1.1\n", encoding="utf-8")
            (root / "payload.txt").write_text("release content\n", encoding="utf-8")
            manifest = root / "package-manifest.json"
            manifest.write_text(json.dumps(["payload.txt"]), encoding="utf-8")
            output = root / "dist"
            command = [
                sys.executable,
                str(root / "scripts/package.py"),
                "--output",
                str(output),
            ]

            first = subprocess.run(command, capture_output=True, text=True, check=False)
            self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
            archive = output / "agent-team-0.1.1.zip"
            checksum = archive.with_suffix(".zip.sha256")
            previous = archive.read_bytes(), checksum.read_bytes()

            manifest.write_text(json.dumps(["missing.txt"]), encoding="utf-8")
            failed = subprocess.run(command, capture_output=True, text=True, check=False)

            self.assertNotEqual(failed.returncode, 0)
            self.assertEqual((archive.read_bytes(), checksum.read_bytes()), previous)

    def test_second_promotion_failure_restores_release_pair(self) -> None:
        for archive_existed, checksum_existed, aliased_output in product((True, False), repeat=3):
            with self.subTest(
                archive_existed=archive_existed,
                checksum_existed=checksum_existed,
                aliased_output=aliased_output,
            ), tempfile.TemporaryDirectory() as directory:
                # The builder resolves its output path. Windows temporary paths
                # can be short-name aliases, so compare canonical destinations.
                output = Path(directory).resolve()
                requested_output = output / '..' / output.name if aliased_output else Path(directory)
                version = version_for(Path(__file__).resolve().parents[1])
                archive = output / f"agent-team-{version}.zip"
                checksum = archive.with_suffix(".zip.sha256")
                old_archive = b"previous archive bytes\n"
                old_checksum = b"previous checksum bytes\n"
                if archive_existed:
                    archive.write_bytes(old_archive)
                if checksum_existed:
                    checksum.write_bytes(old_checksum)

                original_replace = Path.replace
                checksum_failure_raised = False

                def fail_checksum_once(source: Path, target: Path) -> Path:
                    nonlocal checksum_failure_raised
                    if Path(target).resolve() == checksum and not checksum_failure_raised:
                        checksum_failure_raised = True
                        raise PermissionError("checksum is locked")
                    return original_replace(source, target)

                with patch(
                    "sys.argv",
                    ["package.py", "--output", str(requested_output)],
                ), patch.object(
                    Path,
                    "replace",
                    autospec=True,
                    side_effect=fail_checksum_once,
                ), self.assertRaisesRegex(PermissionError, "checksum is locked"):
                    package_main()

                self.assertTrue(checksum_failure_raised)
                self.assertEqual(archive.exists(), archive_existed)
                self.assertEqual(checksum.exists(), checksum_existed)
                if archive_existed:
                    self.assertEqual(archive.read_bytes(), old_archive)
                if checksum_existed:
                    self.assertEqual(checksum.read_bytes(), old_checksum)
                expected = {
                    path.name
                    for path, existed in (
                        (archive, archive_existed),
                        (checksum, checksum_existed),
                    )
                    if existed
                }
                self.assertEqual({path.name for path in output.iterdir()}, expected)

    def test_incomplete_rollback_retains_original_pair_and_reports_recovery_path(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory).resolve()
            version = version_for(Path(__file__).resolve().parents[1])
            archive = output / f'agent-team-{version}.zip'
            checksum = archive.with_suffix('.zip.sha256')
            originals = {archive.name: b'old archive', checksum.name: b'old checksum'}
            for name, raw in originals.items():
                (output / name).write_bytes(raw)
            original_replace = Path.replace

            def fail_promotion_and_recovery(source: Path, target: Path) -> Path:
                if source.parent.name == 'rollback' or Path(target) == checksum:
                    raise PermissionError('injected locked target')
                return original_replace(source, target)

            with patch('sys.argv', ['package.py', '--output', str(output)]), \
                 patch.object(Path, 'replace', fail_promotion_and_recovery), \
                 self.assertRaisesRegex(RuntimeError, 'rollback was incomplete') as raised:
                package_main()
            recovery = list(output.glob('.agent-team-package-*/rollback'))
            self.assertEqual(len(recovery), 1)
            self.assertIn(str(recovery[0]), str(raised.exception))
            self.assertEqual({path.name: path.read_bytes() for path in recovery[0].iterdir()}, originals)
            self.assertNotEqual(archive.read_bytes(), originals[archive.name])
            self.assertEqual(checksum.read_bytes(), originals[checksum.name])

    def test_release_validates_before_packaging(self) -> None:
        workflow = (Path(__file__).resolve().parents[1] / ".github/workflows/release.yml").read_text(encoding="utf-8")
        package = workflow.index("python3 scripts/package.py --output dist")
        self.assertLess(workflow.index("python3 scripts/validate.py"), package)
        self.assertLess(workflow.index("python3 -m unittest discover -s tests -v"), package)
        self.assertLess(workflow.index("python3 evals/runner.py"), package)
        # The release step must require a versioned notes file, not silently fall back to a stale one.
        self.assertIn('NOTES="docs/release-notes-${VERSION}.md"', workflow)
        self.assertNotIn('release-notes-v0.1.0.md', workflow)

    def test_release_tag_must_match_version_changelog_and_notes(self) -> None:
        source = Path(__file__).resolve().parents[1]
        version = version_for(source)
        script = source / "scripts" / "validate.py"
        passed = subprocess.run([sys.executable, str(script), "--release-tag", f"v{version}"],
                                capture_output=True, text=True, encoding="utf-8", check=False)
        self.assertEqual(passed.returncode, 0, passed.stdout[-2000:])
        self.assertIn("PASS release tag matches VERSION", passed.stdout)
        for tag in ("v9.9.9", "release-1", version, f"v{version}-rc1"):
            with self.subTest(tag=tag):
                checker = Checker(source)
                checker.check_release_tag(tag)
                self.assertEqual(checker.failures, ["release tag matches VERSION"])
        failed = subprocess.run([sys.executable, str(script), "--release-tag", "v9.9.9"],
                                capture_output=True, text=True, encoding="utf-8", check=False)
        self.assertEqual(failed.returncode, 1)
        self.assertIn("FAIL release tag matches VERSION", failed.stdout)

    def test_release_tag_needs_a_dated_changelog_entry_and_shipped_notes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "docs").mkdir()
            (root / "VERSION").write_text("1.2.3\n", encoding="utf-8")
            (root / "CHANGELOG.md").write_text("# Changelog\n\n## 1.2.3\n\n- undated\n", encoding="utf-8")
            (root / "docs/release-notes-1.2.3.md").write_text("# Agent Team 1.2.3\n", encoding="utf-8")
            (root / "package-manifest.json").write_text("[]", encoding="utf-8")
            checker = Checker(root)
            checker.check_release_tag("v1.2.3")
            self.assertEqual(checker.failures, ["CHANGELOG has a dated entry for the release",
                                                "release notes exist and ship for the release"])
            (root / "CHANGELOG.md").write_text("# Changelog\n\n## [Unreleased]\n\n## [1.2.3] - 2026-10-09\n",
                                               encoding="utf-8")
            (root / "package-manifest.json").write_text('["docs/release-notes-1.2.3.md"]', encoding="utf-8")
            checker = Checker(root)
            checker.check_release_tag("v1.2.3")
            self.assertEqual(checker.failures, [])

    def test_readme_package_commands_track_version(self) -> None:
        checker = Checker(Path(__file__).resolve().parents[1])
        checker.run()
        self.assertIn("README package commands use VERSION", checker.checks)

    def test_release_notes_references_must_exist(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "docs").mkdir()
            (root / "docs" / "release-notes-0.1.0.md").write_text(
                "notes\n", encoding="utf-8"
            )
            (root / "README.md").write_text(
                "good: release-notes-0.1.0.md\nbad: release-notes-v0.1.0.md\n",
                encoding="utf-8",
            )
            checker = Checker(root)
            checker.check_release_notes_references()
            failures = "\n".join(checker.failures)
            self.assertIn("release-notes-v0.1.0.md", failures)
            self.assertNotIn("release-notes-0.1.0.md", failures)

    def test_documented_package_name_rejects_a_stale_archive_name(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "docs").mkdir()
            (root / "docs" / "package-verification.md").write_text(
                "python3 scripts/verify_package.py dist/agent-team-0.1.0.zip\n", encoding="utf-8"
            )
            # Past versions are legitimate in the changelog and release notes.
            (root / "CHANGELOG.md").write_text("built dist/agent-team-0.1.0.zip\n", encoding="utf-8")
            (root / "docs" / "release-notes-0.1.0.md").write_text(
                "built dist/agent-team-0.1.0.zip\n", encoding="utf-8"
            )
            checker = Checker(root)
            checker.check_documented_package_name("0.4.0")
            failures = "\n".join(checker.failures)
            self.assertIn("docs/package-verification.md", failures)
            self.assertNotIn("CHANGELOG.md", failures)
            self.assertNotIn("release-notes-0.1.0.md", failures)
            (root / "docs" / "package-verification.md").write_text(
                "python3 scripts/verify_package.py dist/agent-team-0.4.0.zip\n", encoding="utf-8"
            )
            checker = Checker(root)
            checker.check_documented_package_name("0.4.0")
            self.assertEqual(checker.failures, [])

    def test_schema_version_table_is_checked_against_the_schemas(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "schemas").mkdir()
            (root / "schemas" / "plan.schema.json").write_text(
                json.dumps({"properties": {"plan_version": {"const": "agent-team-plan/v0.1"}}}),
                encoding="utf-8",
            )
            (root / "schemas" / "receipt.schema.json").write_text(
                json.dumps({"properties": {"receipt_version": {"const": "agent-team-packet-receipt/v0.1"}}}),
                encoding="utf-8",
            )
            table = (
                "| Schema file | Version metadata |\n"
                "| --- | --- |\n"
                "| `schemas/plan.schema.json` | `agent-team-plan/v0.1` (`plan_version` const) |\n"
                "| `schemas/receipt.schema.json` | `agent-team-packet-receipt/v0.1` |\n"
            )

            def check(document):
                (root / "schemas" / "VERSIONS.md").write_text(document, encoding="utf-8")
                checker = Checker(root)
                checker.check_schema_versions()
                return "\n".join(checker.failures)

            self.assertEqual(check(table), "")
            self.assertIn(
                "documented schema version matches the schema: schemas/plan.schema.json",
                check(table.replace("agent-team-plan/v0.1` (`plan_version`", "agent-team-plan/v0.2` (`plan_version`")),
            )
            self.assertIn(
                "schemas/VERSIONS.md lists every shipped schema",
                check("\n".join(line for line in table.splitlines() if "receipt.schema.json" not in line) + "\n"),
            )
            self.assertIn(
                "schemas/VERSIONS.md lists every shipped schema",
                check(table + "| `schemas/gone.schema.json` | `agent-team-plan/v0.1` |\n"),
            )

    def test_schema_problems_find_unenforceable_keywords_and_references(self) -> None:
        idle = {
            "type": "object",
            "required": ["claims"],
            "properties": {"claims": {"type": "array"}},
            "$defs": {"claim": {"type": "object", "requred": ["next_step"]}},
        }
        # The misspelling is silent while checking a document, so only the
        # up-front walk can report it.
        self.assertEqual(violations({"claims": [{"status": "unsupported"}]}, idle), [])
        self.assertEqual(
            schema_problems(idle), ["$.$defs.claim: unsupported keyword requred"]
        )
        dangling = {
            "type": "object",
            "properties": {"brief": {"$ref": "#/$defs/brif"}},
            "$defs": {"brief": {"type": "object"}},
        }
        self.assertEqual(
            schema_problems(dangling), ["$.properties.brief: unresolved local reference #/$defs/brif"]
        )
        self.assertEqual(schema_problems(idle["$defs"]["claim"]), ["$: unsupported keyword requred"])
        self.assertEqual(
            schema_problems({"properties": {"a": {"enum": ["x", "y"]}}, "enum": [1, 2]}), []
        )

    def test_schema_ids_must_be_present_and_unique(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "schemas").mkdir()
            (root / "evals").mkdir()

            def write(relative, identifier):
                document = {"$id": identifier} if identifier else {}
                (root / relative).write_text(json.dumps(document), encoding="utf-8")

            write("schemas/one.schema.json", "https://example.invalid/one")
            write("schemas/two.schema.json", "https://example.invalid/two")
            write("schemas/plain.schema.json", None)
            write("evals/run.schema.json", "https://example.invalid/one")
            checker = Checker(root)
            checker.check_schema_ids()
            joined = "\n".join(checker.failures)
            self.assertIn("schema declares an $id: schemas/plain.schema.json", joined)
            self.assertIn("schema $id is unique: evals/run.schema.json", joined)
            self.assertNotIn("schema $id is unique: schemas/one.schema.json", joined)
            self.assertNotIn("schema $id is unique: schemas/two.schema.json", joined)

    def test_schema_id_cannot_be_only_whitespace(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "schemas").mkdir()
            (root / "evals").mkdir()
            (root / "schemas" / "one.schema.json").write_text(
                json.dumps({"$id": " \t "}), encoding="utf-8"
            )
            (root / "schemas" / "plan.schema.json").write_text(
                json.dumps({
                    "$id": "https://example.invalid/plan",
                    "$defs": {"brief": {"$id": " "}},
                }),
                encoding="utf-8",
            )
            checker = Checker(root)
            checker.check_schema_ids()
            joined = "\n".join(checker.failures)
            self.assertIn("schema declares an $id: schemas/one.schema.json", joined)
            self.assertIn("schema declares an $id: schemas/plan.schema.json $.$defs.brief", joined)

    def test_nested_schema_ids_cannot_reuse_another_contract(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "schemas").mkdir()
            (root / "evals").mkdir()
            (root / "schemas" / "role.schema.json").write_text(
                json.dumps({"$id": "https://example.invalid/role"}), encoding="utf-8"
            )
            (root / "schemas" / "plan.schema.json").write_text(
                json.dumps({
                    "$id": "https://example.invalid/plan",
                    "$defs": {"brief": {"$id": "https://example.invalid/role"}},
                }),
                encoding="utf-8",
            )
            checker = Checker(root)
            checker.check_schema_ids()
            joined = "\n".join(checker.failures)
            self.assertIn("schema $id is unique: schemas/plan.schema.json $.$defs.brief", joined)

    def test_shipped_routing_plan_does_not_reuse_the_role_brief_id(self) -> None:
        root = Path(__file__).resolve().parents[1]
        schema = json.loads((root / "schemas/routing-plan.schema.json").read_text(encoding="utf-8"))
        self.assertNotIn("$id", schema["$defs"]["brief"])
        checker = Checker(root)
        checker.check_schema_ids()
        self.assertFalse([item for item in checker.failures if item.startswith("schema $id is unique")])

    def test_every_shipped_schema_is_enforceable(self) -> None:
        root = Path(__file__).resolve().parents[1]
        paths = sorted((root / "schemas").glob("*.json")) + sorted((root / "evals").glob("*.schema.json"))
        self.assertTrue(paths)
        for path in paths:
            with self.subTest(schema=path.name):
                self.assertEqual(schema_problems(json.loads(path.read_text(encoding="utf-8"))), [])

    def test_result_fixture_must_conform_to_schema(self) -> None:
        schema = {
            "required": ["result_version", "status", "arms", "claims"],
            "properties": {
                "result_version": {"const": "agent-team-eval/v0.1"},
                "status": {"enum": ["calibration_fixture", "complete"]},
                "arms": {"items": {"required": ["id", "label", "results"]}},
            },
        }
        good = {
            "result_version": "agent-team-eval/v0.1",
            "status": "calibration_fixture",
            "arms": [{"id": "solo", "label": "s", "results": []}],
            "claims": [],
        }
        checker = Checker(Path("."))
        checker.check_result_conformance(schema, good)
        self.assertEqual(checker.failures, [])

        bad = {k: v for k, v in good.items() if k != "claims"}
        bad["status"] = "not-a-real-status"
        bad["result_version"] = "wrong"
        bad["arms"] = [{"id": "solo"}]
        checker = Checker(Path("."))
        checker.check_result_conformance(schema, bad)
        joined = "\n".join(checker.failures)
        self.assertIn("result.status is a schema-allowed value", joined)
        self.assertIn("result.result_version matches schema const", joined)
        self.assertIn("arm has required key label", joined)
        self.assertIn("result has required key claims", joined)

    def test_result_conformance_rejects_schema_violations_the_partial_check_misses(self) -> None:
        root = Path(__file__).resolve().parents[1]
        schema = json.loads((root / "evals/result.schema.json").read_text(encoding="utf-8"))
        result = json.loads((root / "evals/results.v0.1.json").read_text(encoding="utf-8"))
        checker = Checker(root)
        checker.check_result_conformance(schema, result)
        self.assertEqual(checker.failures, [])
        broken = dict(result)
        broken["extra"] = True
        broken["arms"] = result["arms"][:1]
        checker = Checker(root)
        checker.check_result_conformance(schema, broken)
        joined = "\n".join(checker.failures)
        self.assertIn("unknown field", joined)
        self.assertIn("too few items", joined)

    def test_unenforceable_result_schema_is_reported_without_a_traceback(self) -> None:
        source = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "evals").mkdir()
            schema = json.loads((source / "evals/result.schema.json").read_text(encoding="utf-8"))
            schema["typo_keyword"] = True
            (root / "evals/result.schema.json").write_text(json.dumps(schema), encoding="utf-8")
            shutil.copy2(source / "evals/results.v0.1.json", root / "evals/results.v0.1.json")
            checker = Checker(root)
            checker.run()
            self.assertIn(
                "schema is enforceable: evals/result.schema.json $: unsupported keyword typo_keyword",
                checker.failures,
            )
            self.assertIn("schema is usable: evals/result.schema.json", checker.failures)
            completed = subprocess.run(
                [sys.executable, str(source / "scripts/validate.py"), "--repo-root", str(root)],
                capture_output=True, text=True, encoding="utf-8", check=False,
            )
            self.assertEqual(completed.returncode, 1)
            self.assertNotIn("Traceback", completed.stderr)
            self.assertIn("FAIL schema is usable: evals/result.schema.json", completed.stdout)

    def test_unusable_connect_schema_is_reported_once(self) -> None:
        checker = Checker(Path("."))
        schema = {"type": ["object", "null"]}
        message = {"type": "request"}
        self.assertIn("schema could not be applied", checker.connect_violations(message, schema, "schemas/x.json"))
        self.assertIn("schema could not be applied", checker.connect_violations(message, schema, "schemas/x.json"))
        self.assertEqual(checker.failures.count("schema is usable: schemas/x.json"), 1)

    def test_link_destination_with_parenthesis_is_parsed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "target(x).md").write_text("ok\n", encoding="utf-8")
            (root / "README.md").write_text(
                "[ok](target(x).md)\n",
                encoding="utf-8",
            )
            checker = Checker(root)
            checker.check_links()
            self.assertEqual(checker.failures, [])
            self.assertTrue(
                any("link exists" in item and "target(x).md" in item for item in checker.checks),
            )

    def test_ancestor_named_dist_or_git_does_not_silence_checks(self) -> None:
        # An extracted package lives under dist/expanded/, and it ships this
        # validator. A parent directory name must not exempt the whole tree.
        for ancestor in ("dist", ".git"):
            with self.subTest(ancestor=ancestor), tempfile.TemporaryDirectory() as directory:
                root = Path(directory) / ancestor / "checkout"
                (root / "docs").mkdir(parents=True)
                (root / "docs" / "a.md").write_text("[x](missing.md) \u2014\n", encoding="utf-8")
                checker = Checker(root)
                checker.check_links()
                checker.check_text_files()
                self.assertIn("link exists: docs/a.md -> missing.md", checker.failures)
                self.assertIn("no em dash: docs/a.md", checker.failures)

    def test_environment_and_build_directories_below_the_root_are_pruned(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for relative in (".venv", "node_modules", "docs/dist", ".git", "venv"):
                folder = root / relative
                folder.mkdir(parents=True)
                (folder / "x.md").write_text("[x](missing.md) \u2014\n", encoding="utf-8")
            (root / "kept.md").write_text("plain\n", encoding="utf-8")
            checker = Checker(root)
            self.assertEqual(checker.repo_files(), [root / "kept.md"])
            checker.check_links()
            checker.check_text_files()
            self.assertEqual(checker.failures, [])

    def test_empty_link_target_is_reported_without_a_traceback(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "a.md").write_text("See [the guide]().\nAnd [x](   ).\n", encoding="utf-8")
            checker = Checker(root)
            checker.check_links()
            self.assertEqual(
                checker.failures,
                ["link target is not empty: a.md", "link target is not empty: a.md"],
            )
            script = Path(__file__).resolve().parents[1] / "scripts" / "validate.py"
            completed = subprocess.run(
                [sys.executable, str(script), "--repo-root", str(root)],
                capture_output=True, text=True, encoding="utf-8", check=False,
            )
            self.assertEqual(completed.returncode, 1)
            self.assertNotIn("Traceback", completed.stderr)
            self.assertIn("FAIL link target is not empty: a.md", completed.stdout)

    def test_connect_violations_detects_contract_breaks(self) -> None:
        schema = {
            "required": ["connect_version", "type", "message_id", "correlation_id", "from", "to", "payload"],
            "properties": {
                "connect_version": {"const": "agent-team-connect/v0.1"},
                "type": {"enum": ["request", "response", "handoff", "status", "result"]},
            },
            "$defs": {
                "request": {"required": ["objective", "completion_test"]},
                "handoff": {
                    "properties": {
                        "role_brief": {
                            "required": ["role", "access_scope", "task", "evidence", "output_contract", "stop_condition"]
                        }
                    }
                },
            },
        }
        checker = Checker(Path("."))

        good = {
            "connect_version": "agent-team-connect/v0.1",
            "type": "request",
            "message_id": "m",
            "correlation_id": "c",
            "from": "a",
            "to": "b",
            "payload": {"objective": "o", "completion_test": "t"},
        }
        self.assertEqual(checker.connect_violations(good, schema), [])

        missing_field = {k: v for k, v in good.items() if k != "correlation_id"}
        self.assertIn(
            "missing required field correlation_id",
            checker.connect_violations(missing_field, schema),
        )

        wrong_type = dict(good, type="ping")
        self.assertTrue(
            any(v.startswith("type must be one of") for v in checker.connect_violations(wrong_type, schema))
        )

        missing_payload_key = dict(good, payload={"objective": "o"})
        self.assertIn(
            "payload missing required field completion_test",
            checker.connect_violations(missing_payload_key, schema),
        )

        bad_handoff = {
            "connect_version": "agent-team-connect/v0.1",
            "type": "handoff",
            "message_id": "m",
            "correlation_id": "c",
            "from": "a",
            "to": "b",
            "payload": {"role_brief": {"role": "Scout"}},
        }
        self.assertIn(
            "role_brief missing required field task",
            checker.connect_violations(bad_handoff, schema),
        )

    def test_connect_conformance_suite_outcomes_are_checked(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "schemas").mkdir()
            (root / "conformance" / "connect").mkdir(parents=True)
            schema = {
                "required": ["connect_version", "type", "message_id", "correlation_id", "from", "to", "payload"],
                "properties": {
                    "connect_version": {"const": "agent-team-connect/v0.1"},
                    "type": {"enum": ["request", "response", "handoff", "status", "result"]},
                },
                "$defs": {"request": {"required": ["objective", "completion_test"]}},
            }
            (root / "schemas" / "connect.schema.json").write_text(json.dumps(schema), encoding="utf-8")

            def msg(payload):
                return {
                    "connect_version": "agent-team-connect/v0.1",
                    "type": "request",
                    "message_id": "m",
                    "correlation_id": "c",
                    "from": "a",
                    "to": "b",
                    "payload": payload,
                }

            good = msg({"objective": "o", "completion_test": "t"})
            bad = msg({"objective": "o"})
            suite = {
                "cases": [
                    {"name": "good-1", "expect": "valid", "message": good},
                    {"name": "good-2", "expect": "valid", "message": good},
                    {"name": "good-3", "expect": "valid", "message": good},
                    {"name": "bad", "expect": "invalid", "message": bad},
                    {"name": "lying", "expect": "valid", "message": bad},
                ]
            }
            (root / "conformance" / "connect" / "cases.json").write_text(
                json.dumps(suite), encoding="utf-8"
            )
            checker = Checker(root)
            checker.check_connect_conformance()
            joined = "\n".join(checker.failures)
            self.assertIn("connect conformance case lying matches its expectation", joined)
            self.assertNotIn("connect conformance case good-1", joined)
            self.assertNotIn("connect conformance case bad", joined)

    def test_connect_conformance_rejects_an_undeclared_expectation(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "schemas").mkdir()
            (root / "conformance" / "connect").mkdir(parents=True)
            schema = {
                "required": ["connect_version", "type", "message_id", "correlation_id", "from", "to", "payload"],
                "properties": {
                    "connect_version": {"const": "agent-team-connect/v0.1"},
                    "type": {"enum": ["request", "response", "handoff", "status", "result"]},
                },
                "$defs": {"request": {"required": ["objective", "completion_test"]}},
            }
            (root / "schemas" / "connect.schema.json").write_text(json.dumps(schema), encoding="utf-8")
            bad = {
                "connect_version": "agent-team-connect/v0.1",
                "type": "request",
                "message_id": "m",
                "correlation_id": "c",
                "from": "a",
                "to": "b",
                "payload": {"objective": "o"},
            }
            cases = [{"name": f"bad-{index}", "expect": "invalid", "message": bad} for index in range(4)]
            for declared in ["Valid", "VALID", "invalid ", "", None, True, ["invalid"]]:
                with self.subTest(expect=declared):
                    suite = {"cases": cases + [{"name": "broken", "expect": declared, "message": bad}]}
                    (root / "conformance" / "connect" / "cases.json").write_text(
                        json.dumps(suite), encoding="utf-8"
                    )
                    checker = Checker(root)
                    checker.check_connect_conformance()
                    joined = "\n".join(checker.failures)
                    self.assertIn(
                        "connect conformance case broken declares valid or invalid", joined
                    )
                    self.assertNotIn("connect conformance case broken matches its expectation", joined)

    def test_connect_conformance_checks_the_declared_violation(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "schemas").mkdir()
            (root / "conformance" / "connect").mkdir(parents=True)
            schema = {
                "required": ["type"],
                "properties": {"type": {"const": "request"}},
            }
            (root / "schemas" / "connect.schema.json").write_text(json.dumps(schema), encoding="utf-8")
            message = {"type": "ping"}
            cases = [{"name": f"ok-{index}", "expect": "valid", "message": {"type": "request"}} for index in range(4)]
            cases.append({
                "name": "wrong-reason",
                "expect": "invalid",
                "violation": "connect_version must equal agent-team-connect/v0.1",
                "message": message,
            })
            (root / "conformance" / "connect" / "cases.json").write_text(json.dumps({"cases": cases}), encoding="utf-8")
            checker = Checker(root)
            checker.check_connect_conformance()
            joined = "\n".join(checker.failures)
            self.assertIn("connect conformance case wrong-reason fails for its declared violation", joined)

    def test_v02_wrong_version_case_names_its_own_contract(self) -> None:
        root = Path(__file__).resolve().parents[1]
        suite = json.loads((root / "conformance/connect-v0.2/cases.json").read_text(encoding="utf-8"))
        case = next(item for item in suite["cases"] if item["name"] == "wrong-connect-version")
        self.assertIn("agent-team-connect/v0.2", case["violation"])
        self.assertNotIn("agent-team-connect/v0.1", case["violation"])

    def test_connect_examples_are_valid_messages(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "schemas").mkdir()
            schema = {
                "required": ["connect_version", "type", "message_id", "correlation_id", "from", "to", "payload"],
                "properties": {
                    "connect_version": {"const": "agent-team-connect/v0.1"},
                    "type": {"enum": ["request", "response", "handoff", "status", "result"]},
                },
                "$defs": {
                    "request": {"required": ["objective", "completion_test"]},
                    "handoff": {
                        "properties": {
                            "role_brief": {
                                "required": ["role", "access_scope", "task", "evidence", "output_contract", "stop_condition"]
                            }
                        }
                    },
                },
            }
            (root / "schemas" / "connect.schema.json").write_text(json.dumps(schema), encoding="utf-8")

            def msg(payload):
                base = {
                    "connect_version": "agent-team-connect/v0.1",
                    "message_id": "m1",
                    "correlation_id": "c1",
                    "from": "a",
                    "to": "b",
                }
                base.update(payload)
                return base

            valid = msg({"type": "request", "payload": {"objective": "o", "completion_test": "t"}})
            (root / "connect.md").write_text("```json\n" + json.dumps(valid) + "\n```\n", encoding="utf-8")
            checker = Checker(root)
            checker.check_connect_examples()
            self.assertEqual(checker.failures, [])

            broken = msg({"type": "request", "payload": {"objective": "o"}})
            (root / "connect.md").write_text("```json\n" + json.dumps(broken) + "\n```\n", encoding="utf-8")
            checker = Checker(root)
            checker.check_connect_examples()
            self.assertIn(
                "connect example 1 payload missing required field completion_test",
                checker.failures,
            )

    def test_connect_examples_reject_duplicate_keys(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "schemas").mkdir()
            schema = {
                "required": ["connect_version", "type", "message_id", "correlation_id", "from", "to", "payload"],
                "properties": {"connect_version": {"const": "agent-team-connect/v0.1"},
                               "type": {"enum": ["request"]}},
                "$defs": {"request": {"required": ["objective", "completion_test"]}},
            }
            (root / "schemas" / "connect.schema.json").write_text(json.dumps(schema), encoding="utf-8")
            # The second objective is valid, so keeping the last key would hide the first.
            (root / "connect.md").write_text(
                '```json\n{"connect_version":"agent-team-connect/v0.1","type":"request",'
                '"message_id":"m1","correlation_id":"c1","from":"a","to":"b",'
                '"payload":{"objective":"hidden","objective":"shown","completion_test":"t"}}\n```\n',
                encoding="utf-8",
            )
            checker = Checker(root)
            checker.check_connect_examples()
            self.assertTrue(any("duplicate JSON object key" in item for item in checker.failures), checker.failures)

    def test_connect_schema_requires_envelope_and_role_brief(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "schemas").mkdir()
            good = {
                "required": ["connect_version", "type", "message_id", "correlation_id", "from", "to", "payload"],
                "properties": {"type": {"enum": ["request", "response", "handoff", "status", "result"]}},
                "$defs": {
                    "handoff": {
                        "properties": {
                            "role_brief": {
                                "required": ["role", "access_scope", "task", "evidence", "output_contract", "stop_condition"]
                            }
                        }
                    }
                },
            }
            (root / "schemas" / "connect.schema.json").write_text(json.dumps(good), encoding="utf-8")
            checker = Checker(root)
            checker.check_connect()
            self.assertEqual(checker.failures, [])

            bad = json.loads(json.dumps(good))
            bad["required"].remove("payload")
            bad["$defs"]["handoff"]["properties"]["role_brief"]["required"] = ["role"]
            (root / "schemas" / "connect.schema.json").write_text(json.dumps(bad), encoding="utf-8")
            checker = Checker(root)
            checker.check_connect()
            joined = "\n".join(checker.failures)
            self.assertIn("connect schema requires the message envelope", joined)
            self.assertIn("connect handoff requires the six role brief fields", joined)

    def completeness_root(self, root: Path, version: str = "1.2.3") -> list[str]:
        shipped = ["CHANGELOG.md", "CONTRIBUTING.md", "LICENSE", "PROVENANCE.md", "README.md", "SECURITY.md",
                   "VERSION", "connect.md", "package-manifest.json", "docs/guide.md",
                   f"docs/release-notes-{version}.md", "scripts/tool.py"]
        for relative in shipped:
            (root / relative).parent.mkdir(parents=True, exist_ok=True)
            (root / relative).write_text("x\n", encoding="utf-8")
        (root / f"docs/release-notes-{version}.md").write_text(f"# Agent Team {version}\n\nNotes.\n", encoding="utf-8")
        (root / "package-manifest.json").write_text(json.dumps(shipped), encoding="utf-8")
        return shipped

    def test_manifest_must_ship_every_distributable_file(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shipped = self.completeness_root(root)
            checker = Checker(root)
            checker.check_manifest_completeness("1.2.3")
            self.assertEqual(checker.failures, [])
            self.assertIn("manifest ships docs/guide.md", checker.checks)
            (root / "docs" / "extra.md").write_text("new\n", encoding="utf-8")
            cache = root / "scripts" / "__pycache__"
            cache.mkdir()
            (cache / "tool.cpython-312.pyc").write_bytes(b"\x00")
            (root / "scripts" / "stale.pyc").write_bytes(b"\x00")
            (root / "tests").mkdir()
            (root / "tests" / "test_tool.py").write_text("pass\n", encoding="utf-8")
            (root / "package-manifest.json").write_text(
                json.dumps([entry for entry in shipped if entry != "SECURITY.md"]), encoding="utf-8")
            checker = Checker(root)
            checker.check_manifest_completeness("1.2.3")
            self.assertEqual(sorted(checker.failures), ["manifest ships SECURITY.md", "manifest ships docs/extra.md"])

    def test_current_release_notes_must_exist_ship_and_carry_the_title(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shipped = self.completeness_root(root)
            notes = root / "docs/release-notes-1.2.3.md"
            notes.write_text("# Release notes for 1.2.3\n", encoding="utf-8")
            checker = Checker(root)
            checker.check_manifest_completeness("1.2.3")
            self.assertEqual(checker.failures, ["current release notes are titled Agent Team 1.2.3"])
            checker = Checker(root)
            checker.check_manifest_completeness("1.2.4")
            self.assertEqual(checker.failures, ["current release notes exist: docs/release-notes-1.2.4.md"])
            notes.write_text("# Agent Team 1.2.3\n", encoding="utf-8")
            (root / "package-manifest.json").write_text(
                json.dumps([entry for entry in shipped if not entry.startswith("docs/release-notes")]),
                encoding="utf-8")
            checker = Checker(root)
            checker.check_manifest_completeness("1.2.3")
            self.assertEqual(checker.failures, ["manifest ships docs/release-notes-1.2.3.md",
                                                "current release notes ship in the package: "
                                                "docs/release-notes-1.2.3.md"])

    def test_skill_references_must_exist_and_ship(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            skill = root / "skill" / "agent-team-os"
            (skill / "agents").mkdir(parents=True)
            (root / "schemas").mkdir()
            (root / "schemas" / "present.json").write_text("{}", encoding="utf-8")
            (root / "schemas" / "unshipped.json").write_text("{}", encoding="utf-8")
            (root / "package-manifest.json").write_text(
                json.dumps(["schemas/present.json", "skill/agent-team-os/SKILL.md"]), encoding="utf-8")
            (skill / "SKILL.md").write_text(
                "Cites `schemas/present.json`, `schemas/missing.json` and `schemas/unshipped.json`.\n"
                "Ignores `agent-team-<version>/`, `dist/out.zip` and `--json`, and resolves `SKILL.md`.\n"
                "```text\n`schemas/in-code-block.json`\n```\n",
                encoding="utf-8",
            )
            (skill / "agents" / "openai.yaml").write_text(
                'interface:\n  short_description: "Route work across agents"\n'
                '  default_prompt: "Coordinate a task."\n',
                encoding="utf-8",
            )
            checker = Checker(root)
            checker.check_skill_references()
            self.assertEqual(sorted(checker.failures), sorted([
                "SKILL.md reference exists: schemas/missing.json",
                "SKILL.md reference ships in the package: schemas/unshipped.json",
                "skill metadata default prompt names $agent-team-os",
                "skill metadata does not advertise coordination",
            ]))
            self.assertIn("SKILL.md reference ships in the package: SKILL.md", checker.checks)

    def test_shipped_skill_references_and_metadata_pass(self) -> None:
        checker = Checker(Path(__file__).resolve().parents[1])
        checker.check_skill_references()
        self.assertEqual(checker.failures, [])
        self.assertIn("SKILL.md reference exists: docs/board.html", checker.checks)
        self.assertIn("skill metadata does not advertise coordination", checker.checks)

    def test_installed_skill_must_hold_what_it_names_and_be_current(self) -> None:
        source = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for relative in BUNDLED:
                (root / relative).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source / relative, root / relative)
            sync(root)
            skill = root / "skill/agent-team-os"
            (skill / "references").mkdir()
            (skill / "SKILL.md").write_text("Run `scripts/team.py`. Read [more](references/more.md).\n", encoding="utf-8")
            (skill / "references/more.md").write_text("Run `python3 scripts/check.py`.\n", encoding="utf-8")
            checker = Checker(root)
            checker.check_generated_copies()
            self.assertEqual(checker.failures, [])
            (skill / "references/more.md").write_text("Run `python3 scripts/planner.py`.\n", encoding="utf-8")
            (skill / "VERSION").write_text("0.0.0\n", encoding="utf-8")
            checker = Checker(root)
            checker.check_generated_copies()
            self.assertEqual(checker.failures, [
                "run scripts/sync_skill.py; stale: skill/agent-team-os/VERSION",
                "installed skill holds what it names: skill/agent-team-os/references/more.md -> scripts/planner.py",
            ])

    def negotiation_root(self, root: Path) -> None:
        source = Path(__file__).resolve().parents[1]
        for relative in ("connect.md", "schemas/connect.schema.json", "schemas/connect-v0.2.schema.json",
                         "conformance/negotiation/cases.json"):
            (root / relative).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source / relative, root / relative)

    def test_negotiation_suite_and_connect_examples_pass_as_shipped(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.negotiation_root(root)
            checker = Checker(root)
            checker.check_negotiation_conformance()
            self.assertEqual(checker.failures, [])
            self.assertIn("connect example msg-0002 follows the negotiation rules", checker.checks)
            self.assertIn("connect example msg-0006 follows the negotiation rules", checker.checks)
            self.assertIn("connect.md capability vocabulary matches the reference negotiator", checker.checks)

    def test_negotiation_case_with_a_wrong_expectation_fails(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.negotiation_root(root)
            path = root / "conformance/negotiation/cases.json"
            suite = json.loads(path.read_text(encoding="utf-8"))
            suite["cases"][0]["expect"]["negotiated_capabilities"].reverse()
            suite["cases"][1]["name"] = suite["cases"][0]["name"]
            path.write_text(json.dumps(suite), encoding="utf-8")
            checker = Checker(root)
            checker.check_negotiation_conformance()
            self.assertIn(f"negotiation conformance case {suite['cases'][0]['name']} matches", checker.failures)
            self.assertIn("negotiation conformance case names are unique", checker.failures)

    def test_connect_examples_that_drift_from_the_rules_fail(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.negotiation_root(root)
            spec = root / "connect.md"
            text = spec.read_text(encoding="utf-8")
            unsorted = text.replace('["bounded-scope", "evidence-trace"]', '["evidence-trace", "bounded-scope"]', 1)
            self.assertNotEqual(unsorted, text)
            spec.write_text(unsorted, encoding="utf-8")
            checker = Checker(root)
            checker.check_negotiation_conformance()
            self.assertEqual(checker.failures, ["connect example msg-0002 follows the negotiation rules"])
            vocabulary = text.replace("- `audit` - runs", "- `auditing` - runs", 1)
            self.assertNotEqual(vocabulary, text)
            spec.write_text(vocabulary, encoding="utf-8")
            checker = Checker(root)
            checker.check_negotiation_conformance()
            self.assertIn("connect.md capability vocabulary matches the reference negotiator", checker.failures)

    def connection_root(self, root: Path) -> None:
        self.negotiation_root(root)
        source = Path(__file__).resolve().parents[1]
        relative = "conformance/connection/cases.json"
        (root / relative).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source / relative, root / relative)

    def test_connection_suite_and_connect_examples_pass_as_shipped(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.connection_root(root)
            checker = Checker(root)
            checker.check_connection_conformance()
            self.assertEqual(checker.failures, [])
            self.assertIn("connect.md acceptance examples form a conforming connection", checker.checks)
            self.assertIn("connect.md refusal examples form a conforming connection", checker.checks)
            suite = json.loads((root / "conformance/connection/cases.json").read_text(encoding="utf-8"))
            for case in suite["cases"]:
                self.assertIn(f"connection conformance case {case['name']} matches its expectation", checker.checks)

    def test_connection_case_that_flips_its_outcome_fails(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.connection_root(root)
            path = root / "conformance/connection/cases.json"
            suite = json.loads(path.read_text(encoding="utf-8"))
            valid = next(case for case in suite["cases"] if case["name"] == "accepted-exchange-closed")
            valid["messages"].reverse()
            invalid = next(case for case in suite["cases"] if case["name"] == "second-correlation")
            invalid["violation"] = "only redeliveries may follow a refusal"
            unknown = next(case for case in suite["cases"] if case["name"] == "open-exchange")
            unknown["expect"] = "conforms"
            path.write_text(json.dumps(suite), encoding="utf-8")
            checker = Checker(root)
            checker.check_connection_conformance()
            self.assertEqual(sorted(checker.failures), sorted([
                "connection conformance case accepted-exchange-closed matches its expectation",
                "connection conformance case second-correlation fails for its declared violation",
                "connection conformance case open-exchange declares valid or invalid",
            ]))

    def test_connect_result_example_without_the_negotiated_set_fails(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.connection_root(root)
            spec = root / "connect.md"
            text = spec.read_text(encoding="utf-8")
            legacy = text.replace('  "capabilities": ["bounded-scope", "evidence-trace"],\n', "", 1)
            self.assertNotEqual(legacy, text)
            spec.write_text(legacy, encoding="utf-8")
            checker = Checker(root)
            checker.check_connection_conformance()
            self.assertEqual(checker.failures, ["connect.md acceptance examples form a conforming connection"])

    def test_connect_field_names_must_match_the_shipped_schemas(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.negotiation_root(root)
            checker = Checker(root)
            checker.check_connect_field_names()
            self.assertEqual(checker.failures, [])
            self.assertIn("connect.md envelope table matches the connect schema", checker.checks)
            self.assertIn("connect.md result table matches the connect schema", checker.checks)

            # A rule that names a field the message rejects sends a conforming
            # sender to a message the checker refuses.
            spec = root / "connect.md"
            text = spec.read_text(encoding="utf-8")
            broken = text.replace(
                "- Record the negotiated capability set in the final `result` message so a",
                "- Record `negotiated_capabilities` in the final `result` message so a",
                1,
            )
            self.assertNotEqual(broken, text)
            spec.write_text(broken, encoding="utf-8")
            checker = Checker(root)
            checker.check_connect_field_names()
            self.assertIn(
                "connect.md field is accepted by the result message: negotiated_capabilities",
                checker.failures,
            )

            # A schema field the specification does not document leaves the two
            # surfaces describing different messages.
            spec.write_text(text, encoding="utf-8")
            schema_path = root / "schemas/connect.schema.json"
            schema = json.loads(schema_path.read_text(encoding="utf-8"))
            schema["$defs"]["result"]["properties"]["negotiated_capabilities"] = {
                "type": "array", "items": {"type": "string"}}
            schema_path.write_text(json.dumps(schema), encoding="utf-8")
            checker = Checker(root)
            checker.check_connect_field_names()
            self.assertIn("connect.md result table matches the connect schema", checker.failures)

    def test_changelog_top_entry_must_match_version(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "CHANGELOG.md").write_text(
                "# Changelog\n\n## 0.1.1\n\n- old\n",
                encoding="utf-8",
            )
            checker = Checker(root)
            checker.check_changelog_version("0.1.2")
            self.assertIn("CHANGELOG top entry matches VERSION", checker.failures)

            (root / "CHANGELOG.md").write_text(
                "# Changelog\n\n## 0.1.2\n\n- new\n\n## 0.1.1\n\n- old\n",
                encoding="utf-8",
            )
            checker = Checker(root)
            checker.check_changelog_version("0.1.2")
            self.assertNotIn("CHANGELOG top entry matches VERSION", checker.failures)
            self.assertIn("CHANGELOG top entry matches VERSION", checker.checks)

            (root / "CHANGELOG.md").write_text("# Changelog\n\nNo version yet.\n",
                                                encoding="utf-8")
            checker = Checker(root)
            checker.check_changelog_version("0.1.2")
            self.assertIn("CHANGELOG top entry matches VERSION", checker.failures)

    def test_changelog_keep_a_changelog_headings_are_ordered_and_dated(self) -> None:
        def check(document: str, version: str = "0.2.0") -> Checker:
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                (root / "CHANGELOG.md").write_text(document, encoding="utf-8")
                checker = Checker(root)
                checker.check_changelog_version(version)
                return checker

        dated = ("# Changelog\n\n## [Unreleased]\n\n### Added\n\n- next\n\n"
                 "## [0.2.0] - 2026-09-09\n\n- new\n\n## 0.1.1\n\n- legacy heading\n\n"
                 "## [0.1.0] - 2026-08-03\n\n- old\n\n"
                 "[Unreleased]: https://example.invalid/compare\n")
        self.assertEqual(check(dated).failures, [])
        self.assertIn("CHANGELOG dates do not increase down the file", check(dated).checks)
        self.assertIn("CHANGELOG top entry matches VERSION", check(dated, "0.3.0").failures)
        self.assertIn("CHANGELOG date is valid: 0.2.0 - 2026-13-01",
                      check(dated.replace("2026-09-09", "2026-13-01")).failures)
        self.assertIn("CHANGELOG versions are unique and descending",
                      check(dated.replace("## [0.1.0]", "## [0.3.0]"), "0.2.0").failures)
        self.assertIn("CHANGELOG versions are unique and descending",
                      check(dated.replace("## 0.1.1", "## 0.2.0")).failures)
        self.assertIn("CHANGELOG dates do not increase down the file",
                      check(dated.replace("2026-08-03", "2026-10-01")).failures)

    def test_checksum_write_supports_legacy_pathlib(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            with patch("sys.argv", ["package.py", "--output", directory]), patch.object(
                Path,
                "write_text",
                side_effect=TypeError("newline is unsupported"),
            ):
                self.assertEqual(package_main(), 0)

            archive = next(Path(directory).glob("*.zip"))
            checksum = archive.with_suffix(archive.suffix + ".sha256").read_bytes()
            self.assertTrue(checksum.endswith(f"  {archive.name}\n".encode("ascii")))

    def test_repository_json_rejects_duplicate_object_keys(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "schemas").mkdir()
            (root / "schemas" / "sample.schema.json").write_text(
                '{"$id": "https://example.invalid/one", "$id": "https://example.invalid/two"}',
                encoding="utf-8",
            )
            checker = Checker(root)
            value = checker.json_file("schemas/sample.schema.json")
            joined = "\n".join(checker.failures)
            self.assertIsNone(value)
            self.assertIn("duplicate JSON object key", joined)
            self.assertIn("schemas/sample.schema.json", joined)

    def test_malformed_evaluation_entries_are_reported(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            evals = root / "evals"
            evals.mkdir()
            (evals / "tasks.json").write_text(
                json.dumps({"tasks": ["bad", {}, {}, {}, {}]}),
                encoding="utf-8",
            )
            (evals / "results.v0.1.json").write_text(
                json.dumps({"status": "calibration_fixture", "arms": [{"id": []}], "claims": []}),
                encoding="utf-8",
            )
            checker = Checker(root)
            checker.run()
            self.assertIn("evaluation task IDs are unique", checker.failures)
            self.assertIn("evaluation includes strong solo and current arms", checker.failures)

    def test_malformed_manifest_entry_is_reported(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = root / "package-manifest.json"
            for value, failure in (
                (None, "package-manifest.json is a non-empty string array"),
                ("bad\0path", "manifest entry is a valid repo path"),
                ("bad\ud800path", "manifest entry is a valid repo path"),
            ):
                with self.subTest(value=repr(value)):
                    manifest.write_text(json.dumps([value]), encoding="utf-8")
                    checker = Checker(root)
                    checker.check_manifest()
                    self.assertTrue(any(failure in item for item in checker.failures))
                    with self.assertRaises(ValueError):
                        files_for(root)

    def test_manifest_surrogate_diagnostic_is_utf8_safe(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            entry = "bad\ud800path"
            (root / "package-manifest.json").write_text(
                json.dumps([entry]), encoding="utf-8",
            )
            checker = Checker(root)
            checker.check_manifest()

            self.assertIn(
                f"manifest entry is a valid repo path: {entry!r}",
                checker.failures,
            )
            for failure in checker.failures:
                failure.encode("utf-8")

            output = io.StringIO()
            with patch(
                "sys.argv",
                ["validate.py", "--repo-root", str(root)],
            ), contextlib.redirect_stdout(output):
                self.assertEqual(validate_main(), 1)
            output.getvalue().encode("utf-8")

    def test_manifest_accepts_valid_supplementary_unicode(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            entry = "paired-\U0001f600.txt"
            (root / entry).write_text("valid\n", encoding="utf-8")
            (root / "package-manifest.json").write_text(
                json.dumps([entry]), encoding="utf-8",
            )
            checker = Checker(root)
            checker.check_manifest()

            self.assertIn(f"manifest entry is a repo file: {entry}", checker.checks)
            self.assertEqual(files_for(root), [root / entry])

    def test_path_display_escapes_only_invalid_unicode_scalars(self) -> None:
        root = Path("repo")
        self.assertEqual(
            _display_path(root / "bad\ud800.txt", root),
            r"bad\ud800.txt",
        )
        self.assertEqual(
            _display_path(root / "paired-\U0001f600.txt", root),
            "paired-\U0001f600.txt",
        )

    def test_encoded_parent_escape_is_checked_after_url_decoding(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            parent = Path(directory)
            root = parent / "repo"
            decoy = root / "%2e%2e"
            decoy.mkdir(parents=True)
            (decoy / "outside.md").write_text("decoy\n", encoding="utf-8")
            (parent / "outside.md").write_text("outside\n", encoding="utf-8")
            (root / "README.md").write_text(
                "[outside](%2e%2e/outside.md)\n",
                encoding="utf-8",
            )

            checker = Checker(root)
            checker.check_links()

            self.assertIn(
                "link stays inside repo: README.md -> %2e%2e/outside.md",
                checker.failures,
            )

    def test_unapproved_link_schemes_and_authorities_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "README.md").write_text(
                "[script](javascript:README.md)\n[data](data:README.md)\n[network](//server/share)\n[file](file://server/share)",
                encoding="utf-8",
            )

            checker = Checker(root)
            checker.check_links()

            self.assertEqual(len(checker.failures), 4)
            self.assertTrue(any("javascript:README.md" in item for item in checker.failures))
            self.assertTrue(any("data:README.md" in item for item in checker.failures))
            self.assertTrue(any("//server/share" in item for item in checker.failures))
            self.assertTrue(any("file://server/share" in item for item in checker.failures))

    def test_checker_output_handles_surrogate_filename_when_supported(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "bad\ud800.txt"
            try:
                path.write_text("valid\n", encoding="utf-8")
            except (OSError, UnicodeError):
                self.skipTest("filesystem does not support lone-surrogate filenames")

            output_bytes = io.BytesIO()
            output = io.TextIOWrapper(output_bytes, encoding="utf-8", errors="strict")
            with patch(
                "sys.argv",
                ["validate.py", "--repo-root", str(root)],
            ), contextlib.redirect_stdout(output):
                self.assertEqual(validate_main(), 1)
            output.flush()

            rendered = output_bytes.getvalue().decode("utf-8")
            self.assertIn(r"bad\ud800.txt", rendered)

    def test_unreadable_or_unresolvable_manifest_is_reported(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = root / "package-manifest.json"
            manifest.write_bytes(b'["\xff"]')
            checker = Checker(root)
            checker.check_manifest()
            self.assertTrue(any("invalid JSON" in item for item in checker.failures))

            loop = root / "loop"
            try:
                loop.symlink_to("loop")
            except (OSError, NotImplementedError):
                return  # symlink creation not permitted; JSON check above already ran
            manifest.write_text(json.dumps(["loop"]), encoding="utf-8")
            checker = Checker(root)
            checker.check_manifest()
            self.assertTrue(any("valid repo path" in item for item in checker.failures))
            with self.assertRaises(ValueError):
                files_for(root)

    def test_unresolvable_manifest_is_reported_without_symlink_privilege(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            (root / 'package-manifest.json').write_text('["loop"]', encoding='utf-8')
            original_resolve = Path.resolve

            def resolve(path, strict=False):
                if path == root / 'loop':
                    if strict:
                        raise OSError('symlink loop')
                    return path  # Python 3.13+ non-strict behavior.
                return original_resolve(path, strict=strict)

            checker = Checker(root)
            with patch.object(Path, 'resolve', resolve):
                checker.check_manifest()
            self.assertEqual(checker.failures, ["manifest entry is a valid repo path: 'loop'"])

    def test_unreadable_required_text_is_reported(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "README.md").write_bytes(b"\xff")

            checker = Checker(root)
            checker.run()
            self.assertIn("readable UTF-8 text: README.md", checker.failures)

    def test_unreadable_optional_packaged_text_is_reported(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            policy = root / "__pycache__" / "optional-policy.yaml"
            policy.parent.mkdir()
            policy.write_bytes(b"\xff")
            (root / "package-manifest.json").write_text(
                json.dumps([policy.relative_to(root).as_posix()]),
                encoding="utf-8",
            )
            self.assertEqual(files_for(root), [policy])

            checker = Checker(root)
            checker.run()
            self.assertIn(
                "readable UTF-8 text: __pycache__/optional-policy.yaml",
                checker.failures,
            )

    def test_generated_python_bytecode_is_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cache = root / "scripts" / "__pycache__"
            cache.mkdir(parents=True)
            (cache / "validate.pyc").write_bytes(b"\xff")

            checker = Checker(root)
            checker.run()
            self.assertFalse(
                any("__pycache__" in failure for failure in checker.failures),
            )

    @unittest.skipUnless(
        SYMLINKS_SUPPORTED,
        "symlink creation is not permitted on this platform",
    )
    def test_manifest_symlink_is_reported_before_packaging(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "target.txt").write_text("fixture\n", encoding="utf-8")
            (root / "link.txt").symlink_to("target.txt")
            (root / "package-manifest.json").write_text('["link.txt"]', encoding="utf-8")

            checker = Checker(root)
            checker.check_manifest()
            self.assertTrue(any("repo file" in item for item in checker.failures))
            with self.assertRaises(ValueError):
                files_for(root)


if __name__ == "__main__":
    unittest.main()
