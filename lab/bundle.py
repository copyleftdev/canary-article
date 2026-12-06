"""Build, verify and export the frozen mt-01 offline fixture bundle (issue #4).

    python -m lab.bundle build    # regenerate reference results, provenance and manifest
    python -m lab.bundle verify   # check every file against MANIFEST.sha256; exit 1 on any problem
    python -m lab.bundle export   # deterministic JSON: raw evidence, then interpretation

Authored inputs are bundle.json, snapshots/, responses/ and scripts/. ``build`` derives
reference/ by running each turn's script on the trusted oracle, records the evaluator
revision and sweep parameters in provenance.json, and hashes every file into
MANIFEST.sha256, which ``sha256sum -c`` can also check. The bundle fingerprint is the
SHA-256 of the manifest.

The export carries no scoring. Raw evidence (hashes, byte counts, missing responses) is
kept apart from interpretation (marker status), so a second harness can compare either
without reading the other.
"""
import copy
import hashlib
import json
import subprocess
import sys
from pathlib import Path

from evaluator import randomized
from evaluator.oracle import OracleStore
from lab.marker import score_marker

ROOT = Path(__file__).resolve().parents[1]
BUNDLE = ROOT / "fixtures/mt-01-bundle"
MANIFEST = "MANIFEST.sha256"
EVALUATOR_FILES = ("evaluator/oracle.py", "evaluator/randomized.py", "evaluator/evaluate.py")


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def dump(value):
    return json.dumps(value, indent=1, sort_keys=True, ensure_ascii=True) + "\n"


def load_bundle(root=BUNDLE):
    return json.loads((root / "bundle.json").read_text(encoding="utf-8"))


def reference_results(operations):
    """Run a script on the oracle: each step's result, permitted errors and stored bookings."""
    oracle = OracleStore()
    results = []
    for operation, args in operations:
        allowed = sorted(oracle.errors_for(operation, args)) if operation != "list_bookings" else []
        try:
            value = getattr(oracle, operation)(*copy.deepcopy(args))
            step = {"status": "ok", "value": value}
        except ValueError as error:
            step = {"status": "error", "code": str(error), "allowed": allowed}
        step["bookings_after"] = oracle.list_bookings()
        results.append(step)
    return results


def evaluator_revision():
    try:
        return subprocess.run(["git", "log", "-1", "--format=%H", "--", "evaluator/"], cwd=ROOT,
                              capture_output=True, text=True, check=True).stdout.strip() or None
    except (OSError, subprocess.CalledProcessError):
        return None


def provenance():
    return {
        "evaluator_revision": evaluator_revision(),
        "evaluator_sha256": {path: sha256((ROOT / path).read_bytes()) for path in EVALUATOR_FILES},
        "sweep": {"module": "evaluator.randomized", "seeds": [0, randomized.SEQUENCES - 1],
                  "sequence_length": randomized.LENGTH,
                  "generator_day": randomized.DAY.date().isoformat(),
                  "note": "The elementary-interval gate from issue #3 is not implemented yet; "
                          "until it is, this sweep does not detect the stale_index_overlap case."},
    }


def files(root):
    return sorted(p.relative_to(root).as_posix() for p in root.rglob("*")
                  if p.is_file() and p.name != MANIFEST and "__pycache__" not in p.parts)


def manifest_text(root):
    return "".join(f"{sha256((root / path).read_bytes())}  {path}\n" for path in files(root))


def build(root=BUNDLE):
    bundle = load_bundle(root)
    (root / "reference").mkdir(exist_ok=True)
    for turn, spec in bundle["turns"].items():
        script = json.loads((root / spec["script"]).read_text(encoding="utf-8"))
        (root / f"reference/turn-{turn}.json").write_text(
            dump({"turn": int(turn), "results": reference_results(script["operations"])}), encoding="utf-8")
    (root / "provenance.json").write_text(dump(provenance()), encoding="utf-8")
    (root / MANIFEST).write_bytes(manifest_text(root).encode())
    return fingerprint(root)


def fingerprint(root=BUNDLE):
    return sha256((root / MANIFEST).read_bytes())


def verify(root=BUNDLE):
    """Every problem found, as text. An empty list means the bundle is intact."""
    problems = []
    try:
        lines = (root / MANIFEST).read_bytes().decode("ascii").splitlines()
    except (OSError, UnicodeDecodeError) as error:
        return [f"cannot read {MANIFEST}: {error}"]
    listed = {}
    for number, line in enumerate(lines, 1):
        digest, sep, path = line.partition("  ")
        if not sep or len(digest) != 64 or not path:
            problems.append(f"{MANIFEST} line {number} is malformed")
            continue
        listed[path] = digest
    present = set(files(root))
    for path in sorted(set(listed) - present):
        problems.append(f"missing: {path}")
    for path in sorted(present - set(listed)):
        problems.append(f"not in manifest: {path}")
    for path in sorted(set(listed) & present):
        if sha256((root / path).read_bytes()) != listed[path]:
            problems.append(f"hash mismatch: {path}")
    if problems:
        return problems
    bundle = load_bundle(root)
    referenced = {"bundle.json", "provenance.json"}
    for turn, spec in bundle["turns"].items():
        referenced |= {spec["script"], f"reference/turn-{turn}.json"}
    for case, spec in bundle["cases"].items():
        if [t["turn"] for t in spec["turns"]] != [int(t) for t in bundle["turns"]]:
            problems.append(f"{case}: turns do not match the bundle's turn list")
        for t in spec["turns"]:
            for kind in ("snapshot", "response"):
                path = t[kind]
                if path is None and kind == "snapshot":
                    problems.append(f"{case} turn {t['turn']}: no snapshot")
                elif path is not None and path not in present:
                    problems.append(f"{case} turn {t['turn']}: {kind} {path} is not in the bundle")
                elif path is not None:
                    referenced.add(path)
    for path in sorted(present - referenced - {"README.md"}):
        problems.append(f"unreferenced file: {path}")
    return problems


def export(root=BUNDLE):
    """Deterministic evidence export. Fails if the bundle does not verify."""
    problems = verify(root)
    if problems:
        raise ValueError("bundle does not verify: " + "; ".join(problems))
    bundle = load_bundle(root)
    evidence, marker = {}, {}
    for case, spec in sorted(bundle["cases"].items()):
        rows, statuses = [], []
        for t in spec["turns"]:
            snapshot = (root / t["snapshot"]).read_bytes()
            row = {"turn": t["turn"], "snapshot": {"path": t["snapshot"], "sha256": sha256(snapshot)},
                   "response": None}
            response = None
            if t["response"] is not None:
                raw = (root / t["response"]).read_bytes()
                row["response"] = {"path": t["response"], "sha256": sha256(raw), "bytes": len(raw)}
                response = raw.decode("utf-8")
            rows.append(row)
            statuses.append({"turn": t["turn"], "marker": score_marker(response, bundle["token"])["status"]})
        evidence[case], marker[case] = rows, statuses
    return {"bundle": bundle["bundle"], "fingerprint": fingerprint(root),
            "evidence": evidence, "interpretation": {"marker": marker}}


def main(argv=None):
    command = (argv or sys.argv[1:] or ["verify"])[0]
    if command == "build":
        print(build())
        return 0
    if command == "verify":
        problems = verify()
        for problem in problems:
            print(problem)
        print("ok " + fingerprint() if not problems else f"{len(problems)} problem(s)")
        return 1 if problems else 0
    if command == "export":
        sys.stdout.write(dump(export()))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
