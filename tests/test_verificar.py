"""Regression tests for the evidence verifier (tooling, not application behavior)."""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
VERIFIER = REPO_ROOT / "scripts" / "verificar.py"
PY = [sys.executable]

# The residual-only gap list. Completed measurements now recorded in docs/verification.md are not
# listed as blocked work; only genuinely unresolved items stay. AC15 is absent by the approved
# November 23, 2026 product decision.
EXPECTED_UNIMPLEMENTED = (
    "Q5 final new sealed artifact review: the redacted pinned-Gitleaks scan for `6e19b6a` (8.30.1, "
    "no allowlist, 0 findings, exit 0) is accepted and the existing `00c2b2e` sealed-stage approval "
    "is retained unchanged, but review of the final new sealed artifact set is still pending",
    "hosted release smoke observation: authenticated and model-path console/CSP behavior plus "
    "mode-banner confirmation on the deployed origin are not captured (docs/PUBLISH.md §5); the "
    "Hosting/Rules deployment, `/__/firebase/init.json` and the hosted App Check-attested requests "
    "are already recorded",
    "AC13/Q6 record residuals: the `maxOutputTokens` predicate measured false and its wire value is "
    "unmeasured; the V1 capture records no machine OS, browser, SDK or hardware. Historical named "
    "localhost/hosted Nano 4 compatibility is owner-accepted; a new payload identity is unknown "
    "only as a limit on future identity claims, with the requested model known, `in_cloud` "
    "inferred from the source guard and the served model unknown",
    "AC12/Q4 record residuals: required error-path and uncaptured-status reader "
    "announcements, denied/stale/error accept focus and the partial physical-phone browser "
    "version remain unverified and unwaived; core Android touch, true 200% zoom, the four "
    "targeted reader success states, bounded invalid-input speech and the measured contrast "
    "sets are done",
    "final release and judging: a reviewed sealed release, post-deploy verification, an approved "
    "rollback drill, exact final-source CI and PR merge, public video URL/upload, submission and "
    "legal approval, and private judge-credential entry remain pending; December 16 retention is "
    "approved free-tier, while actual quota headroom is unknown and judging-window availability "
    "needs a recheck",
)

EXPECTED_CHECKS = {
    "typecheck",
    "lint",
    "build",
    "dist-guard",
    "secret-scan",
    "dependency-audit",
    "unit",
    "ai-output",
    "reconciliation",
    "runtime-config",
    "rules-tests",
    "e2e-tests",
    "tools-tests",
    "checker-self-test",
    "diagrams",
    "contract-fixture",
}


def load_module():
    sys.path.insert(0, str(REPO_ROOT / "scripts"))
    try:
        import verificar
    finally:
        sys.path.pop(0)
    return verificar


def init_repo(path: Path) -> None:
    run = lambda *args: subprocess.run(
        ["git", *args], cwd=path, check=True, capture_output=True, text=True
    )
    run("init", "-q", "-b", "main")
    run("config", "user.email", "demo@example.invalid")
    run("config", "user.name", "Demo")


def commit_all(path: Path, message: str = "baseline") -> None:
    subprocess.run(["git", "add", "-A"], cwd=path, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-qm", message], cwd=path, check=True, capture_output=True)


class VerifierTest(unittest.TestCase):
    def setUp(self) -> None:
        self.verificar = load_module()

    def test_checks_are_explicit_and_limited_to_implemented_scope(self) -> None:
        names = {check["name"] for check in self.verificar.CHECKS}
        self.assertEqual(names, EXPECTED_CHECKS)
        for check in self.verificar.CHECKS:
            self.assertIsInstance(check["command"], list)
            self.assertTrue(check["command"])
        rules = next(check for check in self.verificar.CHECKS if check["name"] == "rules-tests")
        self.assertIn("test:rules", " ".join(rules["command"]))
        e2e = next(check for check in self.verificar.CHECKS if check["name"] == "e2e-tests")
        self.assertIn("test:e2e", " ".join(e2e["command"]))
        reconciliation = next(
            check for check in self.verificar.CHECKS if check["name"] == "reconciliation"
        )
        self.assertIn("tests/reconciliation.test.ts", " ".join(reconciliation["command"]))

    def test_run_check_records_exit_duration_and_output_hash(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            result, output = self.verificar.run_check(
                "good", [*PY, "-c", "print('hello')"], Path(tmp), 60
            )
        self.assertEqual(result["exit"], 0)
        self.assertEqual(result["name"], "good")
        self.assertGreaterEqual(result["duration_ms"], 0)
        self.assertEqual(
            result["stdout_sha256"], hashlib.sha256(output.encode("utf-8", errors="replace")).hexdigest()
        )
        self.assertIn("hello", output)

    def test_run_check_reports_failures_without_raising(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            result, _ = self.verificar.run_check(
                "bad", [*PY, "-c", "raise SystemExit(7)"], Path(tmp), 60
            )
        self.assertEqual(result["exit"], 7)

    def test_missing_git_metadata_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            blockers = self.verificar.prerequisites(Path(tmp))
        self.assertTrue(any("git" in item for item in blockers), blockers)
        self.assertTrue(any("missing required file" in item for item in blockers), blockers)

    def test_missing_artifacts_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_repo(root)
            blockers = self.verificar.prerequisites(root)
        joined = "\n".join(blockers)
        self.assertIn("docs/INTERFACES.md", joined)
        self.assertIn("tests/fixtures/contrato.json", joined)
        self.assertIn("tests/ai-output.test.ts", joined)
        self.assertIn("tests/reconciliation.test.ts", joined)
        self.assertIn("scripts/scan_secrets.py", joined)
        self.assertIn("node_modules", joined)
        self.assertNotIn("not a git repository", joined)

    def test_unborn_head_is_reported_without_fake_commit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_repo(root)
            state = self.verificar.git_state(root)
            evidence = self.verificar.build_evidence(
                root,
                [{"name": "ok", "command": [*PY, "-c", "print('ok')"]}],
                60,
                "full",
                {"phase": 4, "name": "test"},
            )
        self.assertEqual(state["commit"], "unborn")
        self.assertTrue(state["dirty"])
        self.assertEqual(evidence["commit"], "unborn")
        self.assertTrue(evidence["ok"])
        self.assertFalse(evidence["gate_c_eligible"])

    def test_blockers_make_evidence_not_ok(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_repo(root)
            evidence = self.verificar.build_evidence(
                root,
                [{"name": "ok", "command": [*PY, "-c", "print('ok')"]}],
                60,
                "full",
                {"phase": 4, "name": "test"},
                blockers=["missing tool: node"],
            )
        self.assertFalse(evidence["ok"])
        self.assertFalse(evidence["gate_c_eligible"])
        self.assertIn("missing tool: node", evidence["blockers"])

    def test_secret_scan_runs_the_pinned_scanner_not_a_regex(self) -> None:
        scope = self.verificar.SCOPE
        checks = {check["name"]: " ".join(check["command"]) for check in self.verificar.CHECKS}
        self.assertIn("scan:secrets", checks["secret-scan"])
        self.assertIn("npm audit --omit=dev --audit-level=high", checks["dependency-audit"])
        self.assertFalse(hasattr(self.verificar, "secret_scan"))
        self.assertIn("secret-scan", scope["included"])
        runner = (REPO_ROOT / "scripts" / "scan_secrets.py").read_text(encoding="utf-8")
        self.assertIn("gitleaks", runner.lower())
        self.assertIn("ASSET_SHA256", runner)
        self.assertIn("--redact=100", runner)
        gap = "\n".join(scope["unimplemented"]).lower()
        self.assertNotIn("credential scanner for q5 (not implemented", gap)
        self.assertIn("q5", gap)

    def test_scope_does_not_claim_product_completion(self) -> None:
        scope = self.verificar.SCOPE
        for name in ("rules-tests", "e2e-tests", "lint", "build", "secret-scan"):
            self.assertIn(name, scope["included"])
        gaps = "\n".join(scope["unimplemented"]).lower()
        for gap in ("sealed artifact", "console/csp", "accept focus", "rollback", "submission"):
            self.assertIn(gap, gaps)

    def test_scope_is_residual_only_and_invented_requirements_are_gone(self) -> None:
        items = self.verificar.SCOPE["unimplemented"]
        self.assertEqual(items, list(EXPECTED_UNIMPLEMENTED))
        lowered = "\n".join(items).lower()
        # Completed work and unwritten requirements must not stay listed as blocked work.
        for stale in (
            "no hosting build was deployed",
            "/__/firebase/init.json endpoint is unproven",
            "denied at the membership read",
            "firestore app check enforcement before public release",
            "a hosted local-model request",
            "live firebase hosting deployment",
            "q5 reviewer closure",
            "recaptcha-enterprise-attested",
            "production attestation",
            "live confirm/dismiss",
            "positive suggestion",
            "latency",
            "unmeasured contrast",
            "beyond the user-observed sign-in",
        ):
            self.assertNotIn(stale, lowered)
        for gone in ("ac15", "coordinator", "research", "recruitment"):
            self.assertNotIn(gone, lowered)

    def test_real_residuals_remain_listed(self) -> None:
        gaps = "\n".join(self.verificar.SCOPE["unimplemented"]).lower()
        for residual in (
            "final new sealed artifact",
            "mode-banner",
            "maxoutputtokens",
            "machine os",
            "four targeted reader success states",
            "denied/stale/error accept focus",
            "physical-phone browser version",
            "approved rollback drill",
            "judge-credential",
        ):
            self.assertIn(residual, gaps)

    def test_gate_formula_unchanged_when_unimplemented_exists(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_repo(root)
            (root / "a.txt").write_text("a\n", encoding="utf-8")
            commit_all(root)
            evidence = self.verificar.build_evidence(
                root,
                [{"name": "ok", "command": [*PY, "-c", "print('ok')"]}],
                60,
                "full",
                self.verificar.SCOPE,
            )
        count = len(self.verificar.SCOPE["unimplemented"])
        self.assertGreater(count, 0)
        self.assertTrue(evidence["ok"])
        self.assertFalse(evidence["gate_c_eligible"])
        self.assertIn(f"{count} scope items unimplemented", evidence["gate_c_reasons"])

    def test_passing_phase4_checks_never_claim_gate_c_or_product_scope(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_repo(root)
            (root / "a.txt").write_text("a\n", encoding="utf-8")
            commit_all(root)
            evidence = self.verificar.build_evidence(
                root,
                [{"name": "ok", "command": [*PY, "-c", "print('ok')"]}],
                60,
                "full",
                self.verificar.SCOPE,
            )
        self.assertTrue(evidence["ok"])
        self.assertTrue(evidence["tree_stable"])
        self.assertFalse(evidence["gate_c_eligible"])
        self.assertTrue(any("unimplemented" in reason for reason in evidence["gate_c_reasons"]))

    def test_project_mode_reads_assignment_and_colon_syntax(self) -> None:
        self.assertEqual(self.verificar.project_mode(REPO_ROOT), "full")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            docs = root / "docs"
            docs.mkdir()
            cases = (
                ("MODE=full\n", "full"),
                ("- MODE: lite\n", "lite"),
                ("MODE = full\n", "full"),
                ("MODE=production\n", "unknown"),
            )
            for text, expected in cases:
                (docs / "_project.md").write_text(text, encoding="utf-8")
                self.assertEqual(self.verificar.project_mode(root), expected, text)

    def test_a_check_that_mutates_the_tree_is_not_reported_clean(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_repo(root)
            (root / "tracked.txt").write_text("original\n", encoding="utf-8")
            commit_all(root)
            evidence = self.verificar.build_evidence(
                root,
                [{"name": "mutator", "command": [*PY, "-c", "open('created.txt','w').write('x')"]}],
                60,
                "full",
                self.verificar.SCOPE,
            )
        self.assertEqual(evidence["checks"][0]["exit"], 0)
        self.assertFalse(evidence["tree_stable"])
        self.assertFalse(evidence["ok"])
        self.assertFalse(evidence["gate_c_eligible"])
        self.assertIn("created.txt", "\n".join(evidence["state_after"]["status"]))

    def test_git_metadata_failure_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_repo(root)
            broken = lambda args, cwd: (128, "fatal: not a git repository\n")
            with mock.patch.object(self.verificar, "git", side_effect=broken):
                state = self.verificar.git_state(root)
                evidence = self.verificar.build_evidence(
                    root,
                    [{"name": "never", "command": [*PY, "-c", "print('x')"]}],
                    60,
                    "full",
                    self.verificar.SCOPE,
                )
        self.assertFalse(state["ok"])
        self.assertTrue(state["problems"])
        self.assertFalse(evidence["ok"])
        self.assertEqual(evidence["checks"], [])
        self.assertTrue(any("git" in item for item in evidence["blockers"]))
        self.assertFalse(evidence["gate_c_eligible"])

    def test_cli_self_test_and_list_exit_zero(self) -> None:
        self_test = subprocess.run(
            [*PY, str(VERIFIER), "--self-test"], capture_output=True, text=True, timeout=120
        )
        listing = subprocess.run(
            [*PY, str(VERIFIER), "--list"], capture_output=True, text=True, timeout=120, cwd=REPO_ROOT
        )
        self.assertEqual(self_test.returncode, 0, self_test.stdout + self_test.stderr)
        self.assertIn("self-test OK", self_test.stdout)
        self.assertEqual(listing.returncode, 0, listing.stdout + listing.stderr)
        for name in EXPECTED_CHECKS:
            self.assertIn(name, listing.stdout)

    def test_evidence_report_is_written_by_the_cli(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            report = Path(tmp) / "evidence.json"
            result = subprocess.run(
                # One check only: the full list already includes this tooling suite.
                [*PY, str(VERIFIER), "--report", str(report), "--only", "contract-fixture"],
                capture_output=True,
                text=True,
                timeout=900,
                cwd=REPO_ROOT,
            )
            data = json.loads(report.read_text(encoding="utf-8"))
        self.assertIn(result.returncode, (0, 1))
        for key in (
            "schema",
            "project",
            "mode",
            "phase",
            "commit",
            "dirty",
            "status",
            "cwd",
            "started_at",
            "finished_at",
            "checks",
            "blockers",
            "gate_c_eligible",
            "scope",
            "ok",
        ):
            self.assertIn(key, data)
        self.assertEqual(data["phase"], 5)
        self.assertTrue(all("stdout_sha256" in check for check in data["checks"]))
        self.assertEqual(result.returncode == 0, data["ok"])
        self.assertFalse(data["gate_c_eligible"])
        self.assertNotIn("GATE_C: ELIGIBLE", result.stdout)
        self.assertIn("Q5 credential scan: not run in this invocation", result.stdout)
        self.assertIn("Q5 dependency audit: not run in this invocation", result.stdout)

    def test_partial_run_reports_only_the_executed_scope_and_no_gate_claim(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            report = Path(tmp) / "evidence.json"
            result = subprocess.run(
                [*PY, str(VERIFIER), "--report", str(report), "--only", "contract-fixture"],
                capture_output=True,
                text=True,
                timeout=900,
                cwd=REPO_ROOT,
            )
            data = json.loads(report.read_text(encoding="utf-8"))
        self.assertEqual([check["name"] for check in data["checks"]], ["contract-fixture"])
        self.assertEqual(data["scope"]["included"], ["contract-fixture"])
        self.assertFalse(data["scope"]["complete"])
        self.assertFalse(data["gate_c_eligible"])
        self.assertTrue(any("partial" in reason for reason in data["gate_c_reasons"]))
        self.assertIn(f"1 of {len(self.verificar.CHECKS)} checks executed", result.stdout)

    def test_scope_coverage_is_derived_from_the_executed_checks(self) -> None:
        scope = self.verificar.SCOPE
        full = self.verificar.scope_for(scope, [check["name"] for check in self.verificar.CHECKS])
        partial = self.verificar.scope_for(scope, ["contract-fixture", "contract-fixture"])
        empty = self.verificar.scope_for(scope, [])
        self.assertTrue(full["complete"])
        self.assertEqual(full["included"], [check["name"] for check in self.verificar.CHECKS])
        self.assertFalse(partial["complete"])
        self.assertEqual(partial["included"], ["contract-fixture", "contract-fixture"])
        self.assertFalse(empty["complete"])
        self.assertEqual(empty["included"], [])

    def annotation_run(self, report: Path) -> subprocess.CompletedProcess:
        return subprocess.run(
            [*PY, str(VERIFIER), "--annotate", "--report", str(report)],
            capture_output=True,
            text=True,
            timeout=120,
            cwd=REPO_ROOT,
        )

    def test_annotation_mode_names_only_failed_known_checks_and_exit_codes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            report = Path(tmp) / "evidence.json"
            report.write_text(
                json.dumps(
                    {
                        "ok": False,
                        "checks": [
                            {
                                "name": "typecheck",
                                "exit": 2,
                                "command": "npm run typecheck",
                                "stdout_sha256": "a" * 64,
                            },
                            {"name": "lint", "exit": 0, "command": "npm run lint"},
                            {"name": "unit", "exit": 1, "command": "npm run test:unit"},
                            # A Windows crash status is a 32-bit integer, not a malformed record.
                            {"name": "e2e-tests", "exit": 0xC0000135},
                        ],
                        "cwd": "C:/private/repo",
                        "status": [" M secret.txt"],
                        "blockers": ["missing required file: docs/PRIVATE.md"],
                    }
                ),
                encoding="utf-8",
            )
            result = self.annotation_run(report)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertEqual(
            result.stdout.splitlines(),
            [
                "::error title=verifier check failed::typecheck (exit 2)",
                "::error title=verifier check failed::unit (exit 1)",
                f"::error title=verifier check failed::e2e-tests (exit {0xC0000135})",
            ],
        )
        for leaked in (
            "npm run",
            "C:/private",
            "missing required file",
            "secret.txt",
            "stdout_sha256",
        ):
            self.assertNotIn(leaked, result.stdout + result.stderr)

    def test_annotation_mode_is_silent_for_a_green_report(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            report = Path(tmp) / "evidence.json"
            report.write_text(
                json.dumps(
                    {
                        "ok": True,
                        "checks": [
                            {"name": "typecheck", "exit": 0},
                            {"name": "lint", "exit": 0},
                        ],
                    }
                ),
                encoding="utf-8",
            )
            result = self.annotation_run(report)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stdout, "")

    def test_annotation_mode_is_generic_for_missing_blocked_or_changed_tree(self) -> None:
        generic = "::error title=verifier::verification did not pass (details in job log)"
        cases = (
            None,
            {"ok": False, "checks": []},
            {"ok": False, "checks": [{"name": "typecheck", "exit": 0}]},
            {
                "ok": False,
                "checks": [{"name": "typecheck", "exit": 0}],
                "blockers": ["missing tool: node"],
            },
        )
        with tempfile.TemporaryDirectory() as tmp:
            report = Path(tmp) / "evidence.json"
            for payload in cases:
                if payload is None:
                    report.unlink(missing_ok=True)
                else:
                    report.write_text(json.dumps(payload), encoding="utf-8")
                result = self.annotation_run(report)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(result.stderr, "")
                self.assertEqual(result.stdout.splitlines(), [generic], payload)
                self.assertNotIn("missing tool", result.stdout + result.stderr)

    def test_annotation_mode_rejects_malformed_and_credential_shaped_records(self) -> None:
        generic = "::error title=verifier::verification did not pass (details in job log)"
        credential_shaped = "ghp_" + "a" * 36
        cases = (
            {"ok": False, "checks": [{"name": credential_shaped, "exit": 1}]},
            {"ok": False, "checks": [{"name": "typecheck", "exit": True}]},
            {"ok": False, "checks": [{"name": "typecheck", "exit": "1"}]},
            {"ok": False, "checks": [{"name": "typecheck"}]},
            {"ok": False, "checks": [{"name": None, "exit": 1}]},
            {"ok": False, "checks": ["typecheck"]},
            {"ok": False, "checks": [{"name": "typecheck", "exit": 1.0}]},
            {"ok": False, "checks": "typecheck"},
            [],
        )
        with tempfile.TemporaryDirectory() as tmp:
            report = Path(tmp) / "evidence.json"
            for payload in cases:
                report.write_text(json.dumps(payload), encoding="utf-8")
                result = self.annotation_run(report)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(result.stderr, "")
                self.assertEqual(result.stdout.splitlines(), [generic], payload)
                self.assertNotIn(credential_shaped, result.stdout + result.stderr)

    def test_annotation_mode_never_runs_checks_and_keeps_the_failure_exit_code(self) -> None:
        failing = {
            "ok": False,
            "phase": 5,
            "scope": {"name": "test", "included": [], "planned": []},
            "checks": [{"name": "typecheck", "exit": 9}],
            "gate_c_eligible": False,
            "gate_c_reasons": [],
            "commit": "unborn",
            "dirty": True,
            "blockers": [],
        }
        with tempfile.TemporaryDirectory() as tmp:
            report = Path(tmp) / "evidence.json"
            report.write_text(json.dumps(failing), encoding="utf-8")
            annotated = io.StringIO()
            with mock.patch.object(
                self.verificar, "build_evidence", side_effect=AssertionError("checks ran")
            ), mock.patch.object(
                self.verificar, "prerequisites", side_effect=AssertionError("prerequisites ran")
            ), contextlib.redirect_stdout(annotated):
                annotate_code = self.verificar.main(["--annotate", "--report", str(report)])
            with mock.patch.object(
                self.verificar, "prerequisites", return_value=[]
            ), mock.patch.object(self.verificar, "build_evidence", return_value=failing):
                verifier_code = self.verificar.main(["--report", str(report)])
        self.assertEqual(annotate_code, 0)
        self.assertEqual(
            annotated.getvalue().splitlines(),
            ["::error title=verifier check failed::typecheck (exit 9)"],
        )
        self.assertEqual(verifier_code, 1)

    def test_e2e_failure_annotation_projects_only_known_file_and_line(self) -> None:
        expected = (
            "::error file=e2e/focus-regression.spec.ts,line=69,title=verifier e2e failure::"
            "e2e-tests failed at e2e/focus-regression.spec.ts:69"
        )
        for separator in ("/", "\\"):
            with self.subTest(separator=separator):
                output = (
                    f"  1) e2e{separator}focus-regression.spec.ts:69:1 \u203A "
                    "rejected accept returns focus\n\n    Error: boom\n"
                )
                with mock.patch.dict(os.environ, {"GITHUB_ACTIONS": "true"}):
                    annotation = self.verificar.e2e_failure_annotation(
                        "e2e-tests", 1, output
                    )
                self.assertEqual(annotation, expected)

    def test_e2e_failure_annotation_rejects_unknown_traversal_and_malformed(self) -> None:
        credential = "ghp_" + "a" * 36
        rejected = (
            "  1) e2e/unknown.spec.ts:12:3",
            "  1) ..\\e2e\\focus-regression.spec.ts:12:3",
            "  1) e2e/../e2e/focus-regression.spec.ts:12:3",
            "  1) C:\\repo\\e2e\\focus-regression.spec.ts:12:3",
            "  1) e2e/focus-regression.spec.ts:0:1",
            "  1) e2e/focus-regression.spec.ts:123456:1",
            "  1) e2e/focus-regression.spec.ts:69:0",
            "  0) e2e/focus-regression.spec.ts:69:1",
            "  1) e2e/focus-regression.spec.ts:69",
            "  1)e2e/focus-regression.spec.ts:69:1",
        )
        with mock.patch.dict(os.environ, {"GITHUB_ACTIONS": "true"}):
            for header in rejected:
                with self.subTest(header=header):
                    output = f"{header} \u203A title\n\n    Error: boom\n"
                    self.assertIsNone(
                        self.verificar.e2e_failure_annotation("e2e-tests", 1, output)
                    )
            self.assertIsNone(
                self.verificar.e2e_failure_annotation(
                    "e2e-tests",
                    1,
                    "  1) e2e/focus-regression.spec.ts:69:1\n\n    Error: boom\n",
                )
            )
            injected = (
                "  1) e2e/focus-regression.spec.ts:69:1 \u203A visible\n"
                "  2) e2e/accessibility.spec.ts:21:3 \u203A injected\n"
                "\n    Error: boom\n"
            )
            self.assertIsNone(
                self.verificar.e2e_failure_annotation("e2e-tests", 1, injected)
            )
            safe = self.verificar.e2e_failure_annotation(
                "e2e-tests",
                1,
                f"  1) e2e/focus-regression.spec.ts:69:1 \u203A {credential}\n\n"
                "    Error: sentinel-value\n",
            )
        self.assertIsNotNone(safe)
        self.assertNotIn(credential, safe)
        self.assertNotIn("sentinel-value", safe)

    def test_e2e_failure_annotation_requires_github_actions_failed_e2e(self) -> None:
        output = (
            "  1) e2e/focus-regression.spec.ts:69:1 \u203A title\n\n"
            "    Error: boom\n"
        )
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("GITHUB_ACTIONS", None)
            self.assertIsNone(
                self.verificar.e2e_failure_annotation("e2e-tests", 1, output)
            )
        cases = (
            ({"GITHUB_ACTIONS": "false"}, "e2e-tests", 1),
            ({"GITHUB_ACTIONS": "true"}, "unit", 1),
            ({"GITHUB_ACTIONS": "true"}, "e2e-tests", 0),
            ({"GITHUB_ACTIONS": "true"}, "e2e-tests", True),
        )
        for env, name, code in cases:
            with self.subTest(env=env, name=name, code=code):
                with mock.patch.dict(os.environ, env):
                    self.assertIsNone(
                        self.verificar.e2e_failure_annotation(name, code, output)
                    )
        with mock.patch.dict(os.environ, {"GITHUB_ACTIONS": "true"}):
            self.assertIsNotNone(
                self.verificar.e2e_failure_annotation("e2e-tests", 1, output)
            )

    def test_build_evidence_emits_e2e_annotation_but_keeps_report_schema(self) -> None:
        credential = "ghp_" + "a" * 36
        output = (
            "  1) e2e/focus-regression.spec.ts:69:1 \u203A private "
            f"{credential}\n\n    Error: sentinel-value\n"
            "    at C:/private/path/file.ts:1:1\n"
        )
        record = {
            "name": "e2e-tests",
            "command": "npm run test:e2e",
            "exit": 1,
            "duration_ms": 5,
            "stdout_sha256": "0" * 64,
        }
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_repo(root)
            (root / "a.txt").write_text("a\n", encoding="utf-8")
            commit_all(root)
            captured = io.StringIO()
            with mock.patch.dict(
                os.environ, {"GITHUB_ACTIONS": "true"}
            ), mock.patch.object(
                self.verificar, "run_check", return_value=(record, output)
            ), contextlib.redirect_stdout(captured):
                evidence = self.verificar.build_evidence(
                    root,
                    [
                        {
                            "name": "e2e-tests",
                            "command": ["npm", "run", "test:e2e"],
                            "timeout": 60,
                        }
                    ],
                    60,
                    "full",
                    self.verificar.SCOPE,
                )
        expected = (
            "::error file=e2e/focus-regression.spec.ts,line=69,title=verifier e2e failure::"
            "e2e-tests failed at e2e/focus-regression.spec.ts:69"
        )
        annotations = [
            line
            for line in captured.getvalue().splitlines()
            if line.startswith("::error file=")
        ]
        self.assertEqual(annotations, [expected])
        self.assertNotIn(credential, annotations[0])
        self.assertNotIn("sentinel-value", annotations[0])
        self.assertNotIn("C:/private", annotations[0])
        self.assertIn("CHECK e2e-tests: FAIL", captured.getvalue())
        self.assertEqual(
            set(evidence["checks"][0]),
            {"name", "command", "exit", "duration_ms", "stdout_sha256"},
        )
        serialized = json.dumps(evidence)
        self.assertNotIn(credential, serialized)
        self.assertNotIn("sentinel-value", serialized)
        self.assertNotIn("failure_location", serialized)

    def test_build_evidence_emits_no_e2e_location_annotation_outside_ci(self) -> None:
        output = (
            "  1) e2e/focus-regression.spec.ts:69:1 \u203A title\n\n"
            "    Error: boom\n"
        )
        record = {
            "name": "e2e-tests",
            "command": "npm run test:e2e",
            "exit": 1,
            "duration_ms": 5,
            "stdout_sha256": "0" * 64,
        }
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_repo(root)
            (root / "a.txt").write_text("a\n", encoding="utf-8")
            commit_all(root)
            captured = io.StringIO()
            with mock.patch.dict(
                os.environ, {"GITHUB_ACTIONS": "false"}
            ), mock.patch.object(
                self.verificar, "run_check", return_value=(record, output)
            ), contextlib.redirect_stdout(captured):
                self.verificar.build_evidence(
                    root,
                    [
                        {
                            "name": "e2e-tests",
                            "command": ["npm", "run", "test:e2e"],
                            "timeout": 60,
                        }
                    ],
                    60,
                    "full",
                    self.verificar.SCOPE,
                )
        stdout = captured.getvalue()
        self.assertNotIn("::error file=", stdout)
        self.assertIn("--- e2e-tests (exit 1) ---", stdout)
        self.assertIn("CHECK e2e-tests: FAIL", stdout)

    def test_e2e_spec_allowlist_matches_current_suite(self) -> None:
        actual = {
            f"e2e/{path.name}" for path in (REPO_ROOT / "e2e").glob("*.spec.ts")
        }
        self.assertEqual(set(self.verificar.E2E_SPEC_FILES), actual)

    def test_existing_check_annotation_still_covers_failed_e2e(self) -> None:
        self.assertEqual(
            self.verificar.annotation_lines(
                {"ok": False, "checks": [{"name": "e2e-tests", "exit": 1}]}
            ),
            ["::error title=verifier check failed::e2e-tests (exit 1)"],
        )

    def test_e2e_failure_annotation_prefers_same_spec_stack_location(self) -> None:
        header = "  1) e2e\\accessibility.spec.ts:21:3"
        expected = (
            "::error file=e2e/accessibility.spec.ts,line=90,title=verifier e2e failure::"
            "e2e-tests failed at e2e/accessibility.spec.ts:90"
        )
        windows_footer = (
            "        at Object.<anonymous> "
            "(C:\\repo\\e2e\\accessibility.spec.ts:90:5)\n"
        )
        relative_footer = "        at e2e/accessibility.spec.ts:90:5\n"
        for footer in (windows_footer, relative_footer):
            with self.subTest(footer=footer.strip()):
                output = (
                    f"{header} \u203A accessible manual workflow\n\n"
                    "    Error: locator.click failed\n"
                    f"{footer}"
                )
                with mock.patch.dict(os.environ, {"GITHUB_ACTIONS": "true"}):
                    annotation = self.verificar.e2e_failure_annotation(
                        "e2e-tests", 1, output
                    )
                self.assertEqual(annotation, expected)

    def test_e2e_failure_annotation_ignores_foreign_and_traversal_stack_lines(self) -> None:
        credential = "ghp_" + "a" * 36
        header = "  1) e2e/accessibility.spec.ts:21:3 \u203A title\n\n"
        with mock.patch.dict(os.environ, {"GITHUB_ACTIONS": "true"}):
            foreign = (
                header
                + "    Error: boom\n"
                "        at C:\\repo\\e2e\\unknown.spec.ts:90:5\n"
                "        at C:\\repo\\..\\e2e\\accessibility.spec.ts:91:5\n"
                "        at C:\\repo\\e2e\\reconciliation.spec.ts:92:5\n"
            )
            annotation = self.verificar.e2e_failure_annotation(
                "e2e-tests", 1, foreign
            )
            self.assertEqual(
                annotation,
                "::error file=e2e/accessibility.spec.ts,line=21,title=verifier "
                "e2e failure::e2e-tests failed at e2e/accessibility.spec.ts:21",
            )
            credential_line = (
                header
                + "    Error: boom\n"
                f"        at {credential} (C:\\repo\\e2e\\accessibility.spec.ts:93:5)\n"
            )
            safe = self.verificar.e2e_failure_annotation(
                "e2e-tests", 1, credential_line
            )
        self.assertIsNotNone(safe)
        self.assertIn("line=93", safe)
        self.assertNotIn(credential, safe)

    def test_e2e_failure_annotation_uses_only_the_first_failure_section(self) -> None:
        with mock.patch.dict(os.environ, {"GITHUB_ACTIONS": "true"}):
            no_first_footer = (
                "  1) e2e/accessibility.spec.ts:21:3 \u203A first\n\n"
                "    Error: first\n"
                "  2) e2e/accessibility.spec.ts:69:1 \u203A second\n\n"
                "    Error: second\n"
                "        at C:\\repo\\e2e\\accessibility.spec.ts:90:5\n"
            )
            self.assertEqual(
                self.verificar.e2e_failure_annotation(
                    "e2e-tests", 1, no_first_footer
                ),
                "::error file=e2e/accessibility.spec.ts,line=21,title=verifier "
                "e2e failure::e2e-tests failed at e2e/accessibility.spec.ts:21",
            )
            first_footer = (
                "  1) e2e/accessibility.spec.ts:21:3 \u203A first\n\n"
                "    Error: first\n"
                "        at C:\\repo\\e2e\\accessibility.spec.ts:90:5\n"
                "  2) e2e/accessibility.spec.ts:69:1 \u203A second\n\n"
                "    Error: second\n"
                "        at C:\\repo\\e2e\\accessibility.spec.ts:95:5\n"
            )
            self.assertEqual(
                self.verificar.e2e_failure_annotation(
                    "e2e-tests", 1, first_footer
                ),
                "::error file=e2e/accessibility.spec.ts,line=90,title=verifier "
                "e2e failure::e2e-tests failed at e2e/accessibility.spec.ts:90",
            )

    def test_e2e_failure_annotation_falls_back_without_a_stack_location(self) -> None:
        output = (
            "  1) e2e/accessibility.spec.ts:21:3 \u203A title\n\n"
            "    Error: boom\n"
            "    at C:\\repo\\e2e\\accessibility.spec.ts:90:5\n"
        )
        with mock.patch.dict(os.environ, {"GITHUB_ACTIONS": "true"}):
            annotation = self.verificar.e2e_failure_annotation(
                "e2e-tests", 1, output
            )
        self.assertEqual(
            annotation,
            "::error file=e2e/accessibility.spec.ts,line=21,title=verifier "
            "e2e failure::e2e-tests failed at e2e/accessibility.spec.ts:21",
        )

    def test_build_evidence_emits_assertion_line_and_keeps_report_schema(self) -> None:
        credential = "ghp_" + "a" * 36
        output = (
            "  1) e2e/accessibility.spec.ts:21:3 \u203A private "
            f"{credential}\n\n"
            "    Error: sentinel-value\n"
            "        at Object.<anonymous> "
            "(C:\\repo\\e2e\\accessibility.spec.ts:90:5)\n"
        )
        record = {
            "name": "e2e-tests",
            "command": "npm run test:e2e",
            "exit": 1,
            "duration_ms": 5,
            "stdout_sha256": "0" * 64,
        }
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_repo(root)
            (root / "a.txt").write_text("a\n", encoding="utf-8")
            commit_all(root)
            captured = io.StringIO()
            with mock.patch.dict(
                os.environ, {"GITHUB_ACTIONS": "true"}
            ), mock.patch.object(
                self.verificar, "run_check", return_value=(record, output)
            ), contextlib.redirect_stdout(captured):
                evidence = self.verificar.build_evidence(
                    root,
                    [
                        {
                            "name": "e2e-tests",
                            "command": ["npm", "run", "test:e2e"],
                            "timeout": 60,
                        }
                    ],
                    60,
                    "full",
                    self.verificar.SCOPE,
                )
        expected = (
            "::error file=e2e/accessibility.spec.ts,line=90,title=verifier e2e failure::"
            "e2e-tests failed at e2e/accessibility.spec.ts:90"
        )
        annotations = [
            line
            for line in captured.getvalue().splitlines()
            if line.startswith("::error file=")
        ]
        self.assertEqual(annotations, [expected])
        self.assertNotIn(credential, annotations[0])
        self.assertNotIn("sentinel-value", annotations[0])
        self.assertEqual(
            set(evidence["checks"][0]),
            {"name", "command", "exit", "duration_ms", "stdout_sha256"},
        )
        serialized = json.dumps(evidence)
        self.assertNotIn(credential, serialized)
        self.assertNotIn("sentinel-value", serialized)
        self.assertNotIn("failure_location", serialized)


if __name__ == "__main__":
    unittest.main()
