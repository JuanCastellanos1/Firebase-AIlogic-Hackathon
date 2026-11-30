#!/usr/bin/env python3
"""ShiftRelay evidence verifier (Phase 4-5, manual slice).

Usage:
  py -3 scripts/verificar.py
  py -3 scripts/verificar.py --list
  py -3 scripts/verificar.py --report .git/opencode/evidence.json
  py -3 scripts/verificar.py --annotate --report .git/opencode/evidence.json
  py -3 scripts/verificar.py --self-test

Adapted from the global workflow template. The check list is explicit and limited to what
this repository actually implements: typecheck, unit tests, Firestore Rules suites, tooling
tests, diagram checks, contract fixture, lint, production build, the build-output guard, the
emulator-backed Playwright suite, the pinned Gitleaks credential scan and the production
dependency audit.

`ok` means: no prerequisite blocker and every executed check exited 0. It is not a product,
accessibility, privacy or delivery claim; the unimplemented list names the remaining gaps.
`scope.included` names only the checks this invocation actually executed and `scope.complete` is
true only when that is the full declared list, so a partial run can be green without claiming the
full gate. `gate_c_eligible` additionally requires a real commit, a clean tree, an unchanged tree
after the checks, no unimplemented scope item and a complete check scope; an unborn HEAD is
reported as `commit: "unborn"`.

Q5 is measured mechanically here: `secret-scan` runs the pinned Gitleaks runner over the whole
working tree plus `dist/`, and `dependency-audit` runs `npm audit --omit=dev --audit-level=high`.
Both must pass for `ok`. Neither is a product or delivery claim, and reviewer sign-off on the
redacted report remains a scope item.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path

SCHEMA = 1
PHASE = 5
PY = ["py", "-3"] if os.name == "nt" and shutil.which("py") else [sys.executable]
NPM = ["npm"]

REQUIRED_FILES = [
    "package.json",
    "package-lock.json",
    "tsconfig.json",
    "vite.config.ts",
    "playwright.config.ts",
    "eslint.config.js",
    "index.html",
    "vitest.config.mts",
    "vitest.rules.config.mts",
    "firebase.json",
    "firestore.rules",
    "firestore.indexes.json",
    "src/domain.ts",
    "src/validation.ts",
    "src/tasks.ts",
    "src/firebase.ts",
    "src/session.ts",
    "src/main.tsx",
    "src/App.tsx",
    "src/PrivateDraft.tsx",
    "src/Handover.tsx",
    "src/localDraft.ts",
    "src/aiValidation.ts",
    "src/reconciliation.ts",
    "src/cloudReconcile.ts",
    "src/runtimeConfig.ts",
    "src/CloudReconciliation.tsx",
    "src/styles.css",
    "tests/fixtures/handover.ts",
    "tests/fixtures/contrato.json",
    "tests/validation.test.ts",
    "tests/transitions.test.ts",
    "tests/ai-output.test.ts",
    "tests/reconciliation.test.ts",
    "tests/runtime-config.test.ts",
    "tests/build-env.test.ts",
    "tests/rules/support.ts",
    "tests/rules/permissions.test.ts",
    "tests/rules/concurrency.test.ts",
    "tests/rules/publication.test.ts",
    "e2e/support.ts",
    "e2e/global-setup.ts",
    "e2e/handover.spec.ts",
    "e2e/conflicts.spec.ts",
    "e2e/offline.spec.ts",
    "e2e/accessibility.spec.ts",
    "e2e/privacy.spec.ts",
    "e2e/local-draft.spec.ts",
    "e2e/reconciliation.spec.ts",
    "e2e/runtime-modes.spec.ts",
    "tests/test_check_diagrams.py",
    "tests/test_verificar.py",
    "tests/test_scan_secrets.py",
    "tests/test_firebase_safe.py",
    "tests/test_dev_live_local.py",
    "tests/test_dist_guard.py",
    "tests/test_release_prep.py",
    "scripts/check_diagrams.py",
    "scripts/check_dist.py",
    "scripts/dev_live_local.py",
    "scripts/release_prep.py",
    "scripts/scan_secrets.py",
    "scripts/firebase_safe.py",
    "scripts/seed-emulator.mjs",
    "docs/ARCHITECTURE.md",
    "docs/INTERFACES.md",
    "docs/PLAN.md",
    "docs/spec.md",
    "docs/verification.md",
    "README.md",
    "LICENSE",
    "CONSTRAINTS.md",
]

FIXTURE_CHECK = (
    "import json,pathlib,sys;"
    "d=json.loads(pathlib.Path('tests/fixtures/contrato.json').read_text(encoding='utf-8'));"
    "keys=('schema','enums','limits','errors','transitions','idPattern','collections','localDraft','reconciliation','runtime');"
    "missing=[k for k in keys if k not in d];"
    "sys.exit(('missing: '+','.join(missing)) if missing else (0 if d['errors'] and d['transitions'] and d['localDraft']['errors'] and d['reconciliation']['errors'] and d['runtime']['errors'] else 3))"
)

CHECKS = [
    {"name": "typecheck", "command": [*NPM, "run", "typecheck"], "timeout": 300},
    {"name": "lint", "command": [*NPM, "run", "lint"], "timeout": 300},
    {"name": "build", "command": [*NPM, "run", "build"], "timeout": 300},
    # Refuses live values and test hooks in the build output the `build` check just produced.
    {"name": "dist-guard", "command": [*PY, "scripts/check_dist.py", "dist"], "timeout": 300},
    # Scans the working tree plus the dist/ output this run just produced.
    {"name": "secret-scan", "command": [*NPM, "run", "scan:secrets"], "timeout": 900},
    {
        "name": "dependency-audit",
        "command": [*NPM, "audit", "--omit=dev", "--audit-level=high"],
        "timeout": 300,
    },
    {"name": "unit", "command": [*NPM, "run", "test:unit"], "timeout": 300},
    {
        "name": "ai-output",
        "command": [*NPM, "run", "test:unit", "--", "tests/ai-output.test.ts"],
        "timeout": 300,
    },
    {
        "name": "reconciliation",
        "command": [*NPM, "run", "test:unit", "--", "tests/reconciliation.test.ts"],
        "timeout": 300,
    },
    {
        "name": "runtime-config",
        "command": [*NPM, "run", "test:unit", "--", "tests/runtime-config.test.ts"],
        "timeout": 300,
    },
    {"name": "rules-tests", "command": [*NPM, "run", "test:rules"], "timeout": 900},
    {"name": "e2e-tests", "command": [*NPM, "run", "test:e2e"], "timeout": 1800},
    {"name": "tools-tests", "command": [*NPM, "run", "test:tools"], "timeout": 600},
    {"name": "checker-self-test", "command": [*PY, "scripts/check_diagrams.py", "--self-test"], "timeout": 300},
    {"name": "diagrams", "command": [*PY, "scripts/check_diagrams.py", "docs"], "timeout": 600},
    {"name": "contract-fixture", "command": [*PY, "-c", FIXTURE_CHECK], "timeout": 120},
]

CHECK_NAMES = frozenset(check["name"] for check in CHECKS)
GENERIC_ANNOTATION = "::error title=verifier::verification did not pass (details in job log)"
# A subprocess return code is a POSIX signal or a Windows 32-bit exit status.
EXIT_MIN = -(2**31)
EXIT_MAX = 2**32 - 1
# The list reporter prints `  1) e2e/foo.spec.ts:LINE:COLUMN › title`. Only these files may
# become a location annotation; the title/error/stack are never read.
E2E_SPEC_FILES = frozenset(
    {
        "e2e/accessibility.spec.ts",
        "e2e/conflicts.spec.ts",
        "e2e/focus-regression.spec.ts",
        "e2e/handover.spec.ts",
        "e2e/local-draft.spec.ts",
        "e2e/offline.spec.ts",
        "e2e/privacy.spec.ts",
        "e2e/reconciliation.spec.ts",
        "e2e/runtime-modes.spec.ts",
    }
)
E2E_FAILURE_HEADER = re.compile(
    r"^  [1-9][0-9]{0,3}\) "
    r"(?P<file>e2e[\\/][A-Za-z0-9-]+\.spec\.ts):"
    r"(?P<line>[1-9][0-9]{0,4}):"
    r"[1-9][0-9]{0,4} \u203A "
)
E2E_FAILURE_START = re.compile(r"^  [1-9][0-9]{0,3}\) ")
# formatResultFailure indents the error message by four spaces; V8 stack lines already start with
# four, so a printed footer starts with eight. The raw stack path ends in the allowlisted spec.
E2E_STACK_LOCATION = re.compile(
    r"^        at (?P<prefix>.*)"
    r"(?P<file>e2e[\\/][A-Za-z0-9-]+\.spec\.ts):"
    r"(?P<line>[1-9][0-9]{0,4}):"
    r"[1-9][0-9]{0,4}\)?$"
)
E2E_FAILURE_TITLE = "verifier e2e failure"

SCOPE = {
    "phase": PHASE,
    "name": "phase5-runtime-modes-and-one-consented-live-cloud-request",
    "included": [check["name"] for check in CHECKS],
    # Residual-only: completed measurements are recorded in docs/verification.md and are not repeated
    # here as blocked work. The gate still fails closed on every item that remains.
    "unimplemented": [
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
    ],
}


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def scope_for(scope: dict, executed: list[str]) -> dict:
    """The reported scope names only the checks that ran; `complete` needs every planned name.

    A `--only` run stays honest: its evidence cannot claim the full gate or list checks that were
    never executed. The planned list is kept so a reader can see the coverage gap.
    """
    planned = list(scope.get("included") or [])
    return {
        **scope,
        "included": list(executed),
        "planned": planned,
        "complete": sorted(executed) == sorted(planned),
    }


def annotation_lines(data: object) -> list[str]:
    """GitHub error annotations for the failed checks in an evidence report.

    Only fixed CHECKS names and integer exit codes leave the report. Output, commands, paths,
    statuses, blockers and hashes stay out; any unknown or malformed record collapses to one
    generic line so a tampered report cannot publish its own text.
    """
    if not isinstance(data, dict) or not isinstance(data.get("checks"), list):
        return [GENERIC_ANNOTATION]
    lines: list[str] = []
    for record in data["checks"]:
        if not isinstance(record, dict):
            return [GENERIC_ANNOTATION]
        name, code = record.get("name"), record.get("exit")
        if not isinstance(name, str) or name not in CHECK_NAMES:
            return [GENERIC_ANNOTATION]
        # bool is an int subclass; a boolean exit is malformed, not exit 0/1.
        if type(code) is not int or not EXIT_MIN <= code <= EXIT_MAX:
            return [GENERIC_ANNOTATION]
        if code != 0:
            lines.append(f"::error title=verifier check failed::{name} (exit {code})")
    if lines or (data.get("ok") is True and data["checks"]):
        return lines
    # A missing report, blockers, a changed tree or an empty check list must never look green.
    return [GENERIC_ANNOTATION]


def e2e_failure_annotation(name: str, exit_code: int, output: str) -> str | None:
    """Project one failed CI E2E list-reporter header to a safe file+line annotation.

    The first header-shaped line is authoritative and its next line must be blank (the list
    reporter separates the header from error detail). Within that first failure section, the first
    pinned formatted stack footer for the same allowlisted spec provides the assertion line; if it
    is absent or not provably formatted, the declaration line remains the fallback.

    Nothing from the title, error, stack text or code frame is copied: only a fixed file and a
    positive bounded line number leave this function.
    """
    if (
        os.environ.get("GITHUB_ACTIONS") != "true"
        or name != "e2e-tests"
        or type(exit_code) is not int
        or exit_code == 0
        or not isinstance(output, str)
    ):
        return None
    lines = output.splitlines()
    for index, line in enumerate(lines):
        match = E2E_FAILURE_HEADER.match(line)
        if not match:
            continue
        if index + 1 >= len(lines) or lines[index + 1].strip():
            return None
        path = match.group("file").replace("\\", "/")
        if path not in E2E_SPEC_FILES:
            return None
        number = int(match.group("line"))
        end = len(lines)
        for boundary in range(index + 1, len(lines)):
            if E2E_FAILURE_START.match(lines[boundary]):
                end = boundary
                break
        for candidate in lines[index + 1:end]:
            stack = E2E_STACK_LOCATION.match(candidate)
            if not stack or ".." in stack.group("prefix"):
                continue
            if stack.group("file").replace("\\", "/") != path:
                continue
            number = int(stack.group("line"))
            break
        return (
            f"::error file={path},line={number},title={E2E_FAILURE_TITLE}::"
            f"e2e-tests failed at {path}:{number}"
        )
    return None


def run_command(command: list[str], cwd: Path, timeout: int) -> tuple[int, str, int]:
    started = time.monotonic()
    command_line = subprocess.list2cmdline(command) if os.name == "nt" else shlex.join(command)
    try:
        proc = subprocess.run(
            command_line,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            shell=True,
        )
        output = (proc.stdout or "") + (proc.stderr or "")
        return proc.returncode, output, int((time.monotonic() - started) * 1000)
    except subprocess.TimeoutExpired as exc:
        partial = exc.stdout if isinstance(exc.stdout, str) else ""
        return 124, partial + f"\nTIMEOUT after {timeout}s", int((time.monotonic() - started) * 1000)
    except FileNotFoundError as exc:
        return 127, str(exc), int((time.monotonic() - started) * 1000)
    except Exception as exc:  # every failure must reach the evidence
        return 1, repr(exc), int((time.monotonic() - started) * 1000)


def git(args: list[str], cwd: Path) -> tuple[int, str]:
    code, out, _ = run_command(["git", *args], cwd, 60)
    return code, out


def run_check(name: str, command: list[str], cwd: Path, timeout: int) -> tuple[dict, str]:
    code, output, duration = run_command(command, cwd, timeout)
    record = {
        "name": name,
        "command": " ".join(command),
        "exit": code,
        "duration_ms": duration,
        "stdout_sha256": hashlib.sha256(output.encode("utf-8", errors="replace")).hexdigest(),
    }
    return record, output


def git_state(cwd: Path) -> dict:
    """Commit plus tree state. A failed git command is a problem, never a clean tree."""
    status_code, status_out = git(["status", "--porcelain"], cwd)
    commit_code, commit_out = git(["rev-parse", "--verify", "--quiet", "HEAD"], cwd)
    problems: list[str] = []
    if status_code != 0:
        problems.append(f"git status --porcelain failed (exit {status_code})")
    # Exit 1 with no output means HEAD does not exist yet (unborn repository). Any other
    # non-zero exit is unavailable metadata and must fail closed.
    if commit_code != 0 and not (commit_code == 1 and not commit_out.strip()):
        problems.append(f"git rev-parse HEAD failed (exit {commit_code})")
    commit = commit_out.strip() if commit_code == 0 and commit_out.strip() else "unborn"
    status = [line for line in status_out.splitlines() if line.strip()] if status_code == 0 else []
    return {
        "commit": commit,
        "dirty": bool(status) or commit == "unborn",
        "status": status,
        "ok": not problems,
        "problems": problems,
    }


def prerequisites(cwd: Path) -> list[str]:
    """Fail closed: missing tool, artifact or git metadata is a blocker, never a pass."""
    blockers: list[str] = []
    for tool in ("git", "node", "npm", "java"):
        if shutil.which(tool) is None:
            blockers.append(f"missing tool: {tool}")
    for name in REQUIRED_FILES:
        if not (cwd / name).is_file():
            blockers.append(f"missing required file: {name}")
    for package in (
        "typescript",
        "vitest",
        "vite",
        "react",
        "react-dom",
        "eslint",
        "firebase",
        "firebase-tools",
        "@firebase/rules-unit-testing",
        "@playwright/test",
        "@axe-core/playwright",
    ):
        if not (cwd / "node_modules" / package).is_dir():
            blockers.append(f"node_modules/{package} missing; run npm install")
    code, _ = git(["rev-parse", "--git-dir"], cwd)
    if code != 0:
        blockers.append("not a git repository: git metadata unavailable")
    return blockers


def project_mode(cwd: Path) -> str:
    state = cwd / "docs" / "_project.md"
    if state.exists():
        match = re.search(
            r"^\s*[-*]?\s*MODE\s*[:=]\s*(lite|full)\s*$", state.read_text(encoding="utf-8"), re.MULTILINE
        )
        if match:
            return match.group(1)
    return "unknown"


def build_evidence(
    cwd: Path,
    checks: list[dict],
    timeout: int,
    mode: str,
    scope: dict,
    blockers: list[str] | None = None,
) -> dict:
    started = now()
    state = git_state(cwd)
    blockers = list(blockers or [])
    if not state["ok"]:
        blockers.extend(f"git metadata: {problem}" for problem in state["problems"])
    results: list[dict] = []
    if not blockers:
        for check in checks:
            record, output = run_check(
                check["name"], list(check["command"]), cwd, int(check.get("timeout", timeout))
            )
            print(f"--- {check['name']} (exit {record['exit']}) ---")
            print(output.rstrip())
            annotation = e2e_failure_annotation(check["name"], record["exit"], output)
            if annotation:
                print(annotation)
            print(f"CHECK {check['name']}: {'PASS' if record['exit'] == 0 else 'FAIL'}")
            results.append(record)
    else:
        for blocker in blockers:
            print(f"BLOCKER: {blocker}", file=sys.stderr)

    # A check may mutate the tree, so the pre-check state cannot be the reported one.
    # shortcut: compares commit and porcelain status only; a check that mutates and
    # restores byte-identically stays invisible. Upgrade with a full tree hash if checks
    # ever get repository write access.
    state_after = git_state(cwd) if state["ok"] else state
    tree_stable = (
        state["ok"]
        and state_after["ok"]
        and state["commit"] == state_after["commit"]
        and state["status"] == state_after["status"]
    )

    ok = not blockers and all(item["exit"] == 0 for item in results) and tree_stable
    scope = scope_for(scope, [record["name"] for record in results])
    gate_c_reasons: list[str] = []
    if not ok:
        gate_c_reasons.append("checks failed, blocked, or the tree changed during the run")
    if not scope["complete"]:
        gate_c_reasons.append(
            f"partial check scope ({len(scope['included'])} of {len(scope['planned'])} checks executed)"
        )
    if state_after["commit"] == "unborn":
        gate_c_reasons.append("unborn HEAD")
    if state_after["dirty"]:
        gate_c_reasons.append("dirty working tree")
    unimplemented = list(scope.get("unimplemented") or [])
    if unimplemented:
        gate_c_reasons.append(f"{len(unimplemented)} scope items unimplemented")
    return {
        "schema": SCHEMA,
        "project": cwd.name,
        "mode": mode,
        "phase": PHASE,
        "commit": state_after["commit"],
        "dirty": state_after["dirty"],
        "status": state_after["status"],
        "cwd": str(cwd),
        "started_at": started,
        "finished_at": now(),
        "scope": scope,
        "blockers": blockers,
        "checks": results,
        "state_after": state_after,
        "tree_stable": tree_stable,
        "gate_c_eligible": not gate_c_reasons,
        "gate_c_reasons": gate_c_reasons,
        "ok": ok,
    }


def self_test() -> int:
    with_tmp = Path.cwd()
    code, _, _ = run_command([sys.executable, "-c", "print('ok')"], with_tmp, 60)
    if code != 0:
        print("self-test FAIL: good command")
        return 1
    code, _, _ = run_command([sys.executable, "-c", "raise SystemExit(1)"], with_tmp, 60)
    if code == 0:
        print("self-test FAIL: bad command")
        return 1
    if project_mode(Path(__file__).resolve().parents[1]) not in ("lite", "full"):
        print("self-test FAIL: docs/_project.md MODE not readable")
        return 1
    for check in CHECKS:
        if not check["command"]:
            print(f"self-test FAIL: empty command for {check['name']}")
            return 1
    print("self-test OK")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--report", default=".git/opencode/evidence.json")
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--only", action="append", default=[])
    parser.add_argument("--timeout", type=int, default=300)
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--annotate", action="store_true")
    args = parser.parse_args(argv)

    if args.self_test:
        return self_test()

    if args.annotate:
        try:
            data = json.loads(Path(args.report).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = None
        for line in annotation_lines(data):
            print(line)
        return 0

    if args.list:
        for check in CHECKS:
            print(f"{check['name']}: {' '.join(check['command'])}")
        return 0

    checks = CHECKS
    if args.only:
        wanted = set(args.only)
        checks = [check for check in CHECKS if check["name"] in wanted]
        unknown = wanted - {check["name"] for check in checks}
        if unknown:
            print(f"unknown checks: {', '.join(sorted(unknown))}", file=sys.stderr)
            return 1

    cwd = Path.cwd()
    blockers = prerequisites(cwd)
    data = build_evidence(cwd, checks, args.timeout, project_mode(cwd), SCOPE, blockers)

    report = Path(args.report)
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    print(f"evidence: {report}")
    print(
        f"scope: phase {data['phase']} {data['scope']['name']} "
        f"({len(data['scope']['included'])} of {len(data['scope']['planned'])} checks executed; "
        "unimplemented work is listed)"
    )
    outcomes = {record["name"]: record["exit"] for record in data["checks"]}

    def outcome(name: str) -> str:
        if name not in outcomes:
            return "not run in this invocation"
        return "PASS" if outcomes[name] == 0 else "FAIL"

    print(
        f"Q5 credential scan: {outcome('secret-scan')} "
        "(pinned Gitleaks over the working tree + dist, values redacted)"
    )
    print(
        f"Q5 dependency audit: {outcome('dependency-audit')} "
        "(npm audit --omit=dev --audit-level=high)"
    )
    if data["gate_c_eligible"]:
        print("GATE_C: ELIGIBLE (all checks, real commit, clean stable tree, no unimplemented scope)")
    else:
        print(f"GATE_C: NOT ELIGIBLE ({'; '.join(data['gate_c_reasons'])})")
    print(f"ok={data['ok']} commit={data['commit']} dirty={data['dirty']}")
    return 0 if data["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
