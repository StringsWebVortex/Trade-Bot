"""Quality-registry gate: detects ID collisions across concurrent branches."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

try:
    import jsonschema
except ImportError:  # the project declares jsonschema; absence is a broken gate runtime
    jsonschema = None

import qe_evidence
import qe_registry_refs as refs

_REPO = Path(__file__).resolve().parents[4]
_SKILL = Path(__file__).resolve().parents[1]
_CONFIG_PATH = _SKILL / "qe.config.json"
_PLAN_SCHEMA_PATH = _SKILL / "schemas" / "change_plan.schema.json"


@dataclass
class GateResult:
    passed: bool
    blocking: bool = False
    findings: list[str] = field(default_factory=list)
    detail: str = ""


GateFn = Callable[[dict], GateResult]
_GATE_REGISTRY: dict[str, GateFn] = {}


def _register(gate_id: str):
    def decorator(fn: GateFn) -> GateFn:
        _GATE_REGISTRY[gate_id] = fn
        return fn

    return decorator


def _read_registry_entries(registry_path: str) -> list[dict]:
    """Read the merged base-plus-overlay registry from the working tree."""
    sys.path.insert(0, str(_REPO / "src"))
    from quality.registry import read_registry_document

    document = read_registry_document(Path(registry_path))
    entries = document.get("entries", [])
    if not isinstance(entries, list):
        raise ValueError("quality registry entries must be an array")
    return entries


@_register("gate-registry-evidence")
def gate_registry_evidence(config: dict) -> GateResult:
    """Validate registry structure and on-disk test/dependency references."""
    registry_cfg = config.get("registry", {})
    report = qe_evidence.audit(
        _REPO,
        registry_cfg.get("path", "config/quality_registry.json"),
        registry_cfg.get("schema", "config/quality_registry.schema.json"),
    )
    findings = [
        f"{item['code']}: {item.get('entry_id', '')} {item['message']}".strip()
        for item in report["findings"]
    ]
    return GateResult(
        passed=report["passed"],
        blocking=True,
        findings=findings,
        detail=f"{report['entry_count']} registry entries; {len(findings)} finding(s)",
    )


@_register("gate-registry-collision")
def gate_registry_id_collision(config: dict) -> GateResult:
    """Report same-ID/different-entry collisions across live branches."""
    registry_cfg = config.get("registry", {})
    registry_path = registry_cfg.get("path", "config/quality_registry.json")
    try:
        local_entries = {
            entry["id"]: entry
            for entry in _read_registry_entries(str(_REPO / registry_path))
            if isinstance(entry, dict) and isinstance(entry.get("id"), str)
        }
    except Exception as exc:
        return GateResult(
            passed=True,
            blocking=False,
            detail=f"local registry unavailable; evidence gate owns failure: {exc}",
        )

    if not local_entries:
        return GateResult(
            passed=True, blocking=False, detail="no registry ids allocated on this branch"
        )

    findings: list[str] = []
    try:
        repo = str(_REPO)
        ref_names = refs.list_refs(repo)
        base_ref = next(
            (ref for ref in ("refs/remotes/origin/main", "refs/heads/main") if ref in ref_names),
            None,
        )
        base_ids: set[str] = set()
        if base_ref:
            base_ids = {
                entry["id"]
                for entry in refs.registry_entries_at_ref(repo, base_ref)
                if isinstance(entry, dict) and isinstance(entry.get("id"), str)
            }

        new_entries = {
            entry_id: entry for entry_id, entry in local_entries.items() if entry_id not in base_ids
        }
        if not new_entries:
            return GateResult(
                passed=True, blocking=False, detail="no new ids on this branch vs main"
            )

        for ref in ref_names:
            if ref in {"refs/heads/main", "refs/remotes/origin/main", "refs/remotes/origin/HEAD"}:
                continue
            try:
                remote_entries = refs.registry_entries_at_ref(repo, ref)
            except refs.GitUnavailable:
                # A branch without a registry predates this governance surface.
                continue
            for remote_entry in remote_entries:
                if not isinstance(remote_entry, dict):
                    continue
                entry_id = remote_entry.get("id")
                if entry_id not in new_entries:
                    continue
                if remote_entry == new_entries[entry_id]:
                    continue
                findings.append(
                    f"ID {entry_id!r} exists on {ref} with a different body — one branch has a stale allocation"
                )
    except refs.GitUnavailable as exc:
        return GateResult(
            passed=True, blocking=False, detail=f"git ref scan unavailable; advisory skipped: {exc}"
        )

    if findings:
        return GateResult(
            passed=False,
            blocking=False,
            findings=sorted(set(findings)),
            detail=f"{len(set(findings))} advisory collision(s) found",
        )
    return GateResult(passed=True, blocking=False, detail="no id collisions detected")


def _load_config() -> dict:
    """Load and schema-validate the QE config; malformed policy is a hard error."""
    if jsonschema is None:
        raise RuntimeError("jsonschema is unavailable; refusing to run an unvalidated QE config")
    config = json.loads(_CONFIG_PATH.read_text(encoding="utf-8"))
    schema_path = _SKILL / "schemas" / "qe_config.schema.json"
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    jsonschema.Draft7Validator.check_schema(schema)
    errors = sorted(
        jsonschema.Draft7Validator(schema).iter_errors(config),
        key=lambda error: (list(error.path), error.message),
    )
    if errors:
        first = errors[0]
        location = "/".join(str(part) for part in first.path) or "<root>"
        raise ValueError(
            f"QE config schema violation at {location}: {first.message} ({len(errors)} error(s))"
        )
    return config


def _validate_plan(plan: dict) -> tuple[bool, str]:
    """Validate the complete plan contract before applying semantic policy."""
    if not isinstance(plan, dict):
        return False, "plan root must be a JSON object"
    if jsonschema is None:
        return False, "jsonschema is unavailable; refusing to accept an unvalidated plan"
    try:
        schema = json.loads(_PLAN_SCHEMA_PATH.read_text(encoding="utf-8"))
        jsonschema.Draft7Validator.check_schema(schema)
        errors = sorted(
            jsonschema.Draft7Validator(schema).iter_errors(plan),
            key=lambda error: (list(error.path), error.message),
        )
    except (OSError, json.JSONDecodeError, jsonschema.SchemaError) as exc:
        return False, f"cannot load a valid change-plan schema: {exc}"
    if errors:
        first = errors[0]
        location = "/".join(str(part) for part in first.path) or "<root>"
        return (
            False,
            f"plan schema violation at {location}: {first.message} ({len(errors)} error(s))",
        )

    sys.path.insert(0, str(_REPO / "src"))
    try:
        from quality.registry import load_registry

        registry = load_registry()
    except Exception as exc:
        return False, f"cannot validate plan against the quality registry: {exc}"
    declared_test_types = set(registry.test_types)
    for index, verification in enumerate(plan["verification"]):
        test_type = verification["test_type"]
        if test_type not in declared_test_types:
            return False, f"verification[{index}] uses undeclared test_type {test_type!r}"

    if plan["change_class"] == "defect_fix":
        has_new_regression = any(
            requirement["new"] and requirement["id"].startswith("REG-")
            for requirement in plan["requirements"]
        )
        if not has_new_regression:
            return False, (
                "defect_fix requires a new REG- registry entry so the fix is never silently reverted"
            )
    return True, ""


@_register("gate-change-plans")
def gate_change_plans(config: dict) -> GateResult:
    """Validate tracked plans and require a changed plan for material PR changes."""
    plan_dir = _REPO / "docs" / "quality" / "change-plans"
    if plan_dir.is_symlink():
        return GateResult(False, True, ["change-plan directory must not be a symlink"])
    plans = sorted(plan_dir.glob("*.json")) if plan_dir.is_dir() else []
    findings: list[str] = []

    for plan_path in plans:
        if plan_path.is_symlink():
            findings.append(f"{plan_path.relative_to(_REPO)} must not be a symlink")
            continue
        try:
            plan = json.loads(plan_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            findings.append(f"{plan_path.relative_to(_REPO)} cannot be read: {exc}")
            continue
        ok, detail = _validate_plan(plan)
        if not ok:
            findings.append(f"{plan_path.relative_to(_REPO)}: {detail}")

    base_ref = os.environ.get("GITHUB_BASE_REF", "").strip()
    if base_ref:
        try:
            diff = subprocess.run(
                ["git", "diff", "--name-only", f"origin/{base_ref}...HEAD"],
                cwd=_REPO,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            findings.append(f"cannot determine PR change scope for plan coverage: {exc}")
            diff = None
        if diff is None:
            pass
        elif diff.returncode != 0:
            findings.append(
                f"cannot determine PR change scope for plan coverage: {diff.stderr.strip()}"
            )
        else:
            changed = {line.strip() for line in diff.stdout.splitlines() if line.strip()}
            material_prefixes = (
                ".claude/",
                ".github/workflows/",
                "config/",
                "src/",
                "common/",
                "frontend/",
                "kg/",
                "orchestrator/",
                "rag_mongo/",
                "review/",
                "scripts/",
                "tests/",
                "tools/",
            )
            material_files = {
                "Dockerfile",
                "pyproject.toml",
                "requirements.txt",
                "requirements-dev.txt",
                "requirements-pyre.txt",
                ".python-version",
            }
            material = {
                path
                for path in changed
                if path in material_files or path.startswith(material_prefixes)
            }
            existing_plans = {str(path.relative_to(_REPO)) for path in plans}
            changed_plans = {
                path
                for path in changed & existing_plans
                if path.startswith("docs/quality/change-plans/") and path.endswith(".json")
            }
            if material and not changed_plans:
                findings.append(
                    f"{len(material)} material file(s) changed without a change plan in docs/quality/change-plans/"
                )

    if findings:
        return GateResult(
            False, True, sorted(findings), f"{len(findings)} change-plan violation(s)"
        )
    return GateResult(True, True, detail=f"{len(plans)} change plan(s) validated")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="qe_gate")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--list", action="store_true", help="List all gate IDs and exit 0")
    group.add_argument(
        "--json", dest="json_output", action="store_true", help="Run all gates; output JSON"
    )
    group.add_argument("--only", metavar="ID", help="Run one gate by ID; exit 2 if unknown")
    group.add_argument("--plan", metavar="PATH", help="Validate a change plan JSON file")
    args = parser.parse_args(argv)

    try:
        config = _load_config()
    except Exception as exc:
        message = f"QE configuration is unavailable or invalid: {exc}"
        if args.json_output:
            print(
                json.dumps(
                    {
                        "results": [
                            {
                                "id": "qe-config",
                                "blocking": True,
                                "passed": False,
                                "skipped": False,
                                "detail": message,
                                "findings": [message],
                            }
                        ]
                    }
                )
            )
        else:
            print(f"[error] {message}", file=sys.stderr)
        return 2

    if args.list:
        for gate in config.get("gates", []):
            print(gate["id"])
        return 0

    if args.plan:
        try:
            plan = json.loads(Path(args.plan).read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError) as exc:
            print(f"[error] cannot read plan: {exc}", file=sys.stderr)
            return 2
        ok, reason = _validate_plan(plan)
        if not ok:
            print(f"[refused] {reason}", file=sys.stderr)
            return 1
        print("[ok] plan passes")
        return 0

    if args.only:
        gate_id = args.only
        gate_def = next((g for g in config.get("gates", []) if g["id"] == gate_id), None)
        if gate_def is None:
            print(f"[error] unknown gate {gate_id!r}", file=sys.stderr)
            return 2
        fn = _GATE_REGISTRY.get(gate_id)
        if fn is None:
            if gate_def.get("blocking", False):
                print(
                    f"[error] blocking gate {gate_id!r} has no registered runner", file=sys.stderr
                )
                return 1
            print(f"[skip] non-blocking gate {gate_id!r} has no runner")
            return 0
        try:
            result = fn(config)
        except Exception as exc:
            result = GateResult(
                passed=False,
                blocking=bool(gate_def.get("blocking", False)),
                findings=[f"gate runner raised {type(exc).__name__}: {exc}"],
            )
        if not result.passed:
            for finding in result.findings:
                print(f"  {finding}")
            return 1 if result.blocking else 0
        return 0

    # Default: --json (run all gates)
    results = []
    for gate_def in config.get("gates", []):
        gid = gate_def["id"]
        fn = _GATE_REGISTRY.get(gid)
        blocking = gate_def.get("blocking", False)
        if fn is None:
            results.append(
                {
                    "id": gid,
                    "blocking": blocking,
                    "passed": not blocking,
                    "skipped": True,
                    "detail": "no runner registered",
                    "findings": [] if not blocking else [f"blocking gate {gid!r} has no runner"],
                }
            )
            continue
        try:
            gr = fn(config)
        except Exception as exc:
            gr = GateResult(
                passed=False,
                blocking=blocking,
                findings=[f"gate runner raised {type(exc).__name__}: {exc}"],
                detail="gate runner failed",
            )
        results.append(
            {
                "id": gid,
                "blocking": blocking,
                "passed": gr.passed,
                "skipped": False,
                "detail": gr.detail,
                "findings": gr.findings,
            }
        )

    payload = {"results": results}
    if args.json_output:
        print(json.dumps(payload, indent=2))
    return 1 if any(r["blocking"] and not r["passed"] for r in results) else 0


if __name__ == "__main__":
    sys.exit(main())
