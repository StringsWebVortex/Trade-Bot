"""Scaffold schema-valid quality-registry entries with branch-wide ID allocation."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
from pathlib import Path

import qe_registry_refs as refs

_REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(_REPO / "src"))
from quality.registry import (  # noqa: E402
    RegistryError,
    read_registry_document,
    validate_registry_document,
)

REGISTRY_PATH = _REPO / "config" / "quality_registry.json"
OVERLAY_DIR = REGISTRY_PATH.with_suffix(".d")

ID_RE = re.compile(r"^(?:INV-[0-9]{3}|REG-[0-9]{4,6}|SEC-[0-9]{4,6}|[A-Z]{3,5}-[0-9]{3})$")
PREFIX_RE = re.compile(r"^(?:INV-|REG-|SEC-|[A-Z]{3,5}-)$")


def taken_ids(registry: dict, local_only: bool = False) -> dict[str, str]:
    """Return every allocated ID in the working tree and all fetched branch refs."""
    taken: dict[str, str] = {}
    entries = registry.get("entries", []) if isinstance(registry, dict) else []
    if isinstance(entries, list):
        for entry in entries:
            if isinstance(entry, dict) and isinstance(entry.get("id"), str):
                taken[entry["id"]] = "the working tree"

    if local_only:
        return taken

    try:
        repo = str(_REPO)
        for ref in refs.list_refs(repo):
            try:
                ref_entries = refs.registry_entries_at_ref(repo, ref)
            except refs.GitUnavailable:
                # A branch predating the registry is not an allocation source.
                continue
            for entry in ref_entries:
                if isinstance(entry, dict) and isinstance(entry.get("id"), str):
                    taken.setdefault(entry["id"], ref)
    except refs.GitUnavailable:
        # Detached/offline worktrees retain the safe local-only behaviour.
        return taken

    return taken


def next_id(taken: dict[str, str], prefix: str) -> str:
    """Return the next schema-valid ID for a supported prefix."""
    if not PREFIX_RE.fullmatch(prefix):
        raise ValueError(f"invalid ID prefix {prefix!r}")
    width = 3 if prefix == "INV-" or prefix not in {"REG-", "SEC-"} else 4
    existing = {
        int(entry_id[len(prefix) :])
        for entry_id in taken
        if entry_id.startswith(prefix) and entry_id[len(prefix) :].isdigit()
    }
    number = max(existing, default=0) + 1
    if number >= 10**width:
        raise ValueError(f"{prefix} ID space is exhausted at {width} digits")
    return f"{prefix}{number:0{width}d}"


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="qe_new_requirement")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--id")
    group.add_argument("--prefix", help="ID prefix (e.g. REG-); auto-allocates the next ID")
    parser.add_argument("--title", required=True)
    parser.add_argument("--statement", required=True)
    parser.add_argument("--criticality", required=True)
    parser.add_argument("--subsystem", required=True)
    parser.add_argument("--source", required=True)
    parser.add_argument("--failure-mode", required=True)
    parser.add_argument("--status", default="planned")
    parser.add_argument("--planned-in")
    parser.add_argument("--test", action="append", default=[])
    parser.add_argument("--test-type")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--local-only", action="store_true")
    return parser


def _write_overlay(entry: dict) -> Path:
    if OVERLAY_DIR.is_symlink():
        raise RegistryError("quality registry overlay directory must not be a symlink")
    OVERLAY_DIR.mkdir(parents=True, exist_ok=True)
    output = OVERLAY_DIR / f"{entry['id']}.json"
    if output.exists() or output.is_symlink():
        raise RegistryError(
            f"registry overlay {output.name} already exists; refusing to overwrite it"
        )
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=OVERLAY_DIR, prefix=".qe-entry-", delete=False
    ) as handle:
        json.dump(entry, handle, indent=2)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
        temporary = Path(handle.name)
    try:
        temporary.chmod(0o644)
        # Hard-link creation is atomic and refuses to replace a concurrent entry.
        os.link(temporary, output)
    except FileExistsError as exc:
        raise RegistryError(f"registry overlay {output.name} was created concurrently") from exc
    finally:
        temporary.unlink(missing_ok=True)
    return output


def main(argv: list[str]) -> int:
    args = _build_parser().parse_args(argv)

    if args.test_type and not args.test:
        print("[error] --test-type requires at least one --test", file=sys.stderr)
        return 1
    if args.status == "accepted_gap":
        print(
            "[error] accepted_gap must be written by hand; a waiver is an explicit review decision",
            file=sys.stderr,
        )
        return 1

    try:
        registry = read_registry_document(REGISTRY_PATH)
        taken = taken_ids(registry, local_only=args.local_only)
        if args.prefix:
            entry_id = next_id(taken, args.prefix)
        else:
            entry_id = args.id
            if not ID_RE.fullmatch(entry_id or ""):
                raise RegistryError(f"invalid registry ID {entry_id!r}")
            if entry_id in taken:
                raise RegistryError(f"entry {entry_id!r} already exists on {taken[entry_id]}")

        if args.test and args.status == "planned":
            raise RegistryError(
                "planned status must not name a test; add verification when marking it verified"
            )
        if args.status == "verified" and not args.test:
            raise RegistryError(
                "verified status requires at least one --test; verified is a claim about evidence"
            )
        if args.status in {"planned", "partial"} and not args.planned_in:
            raise RegistryError(
                f"{args.status} status requires --planned-in naming its owning phase"
            )

        if entry_id.startswith("REG-"):
            kind = "regression"
        elif entry_id.startswith("INV-"):
            kind = "invariant"
        elif entry_id.startswith("SEC-"):
            kind = "security_regression"
        else:
            kind = "requirement"

        entry: dict = {
            "id": entry_id,
            "kind": kind,
            "title": args.title,
            "statement": args.statement,
            "criticality": args.criticality,
            "subsystem": args.subsystem,
            "status": args.status,
            "source": args.source,
            "failure_mode": args.failure_mode,
        }
        if args.planned_in:
            entry["planned_in"] = args.planned_in
        if args.test:
            entry["verification"] = [
                {"test": test, "test_type": args.test_type or "regression"} for test in args.test
            ]

        candidate = {**registry, "entries": [*registry.get("entries", []), entry]}
        validate_registry_document(candidate, root=_REPO)

        if args.dry_run:
            print(json.dumps(entry, indent=2))
            return 0

        output = _write_overlay(entry)
        print(f"[ok] added {entry_id} at {output.relative_to(_REPO)}")
        return 0
    except (OSError, ValueError, RegistryError, refs.GitUnavailable) as exc:
        print(f"[error] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
