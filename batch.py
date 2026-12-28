"""Preview or run a reviewed, sequential GEM batch from registered input bundles."""
import argparse
import hashlib
import json
import os
import shutil
from pathlib import Path
import subprocess
import sys
from datetime import datetime, timezone

from harness import case_id, directory, read, verify, digest, publish, record_path


def input_jobs(root, spec):
    if not isinstance(spec, dict) or set(spec) != {"cases"}:
        raise ValueError("Expected only the cases list. Confirm GEM settings in the reviewed inputs.")
    names = spec["cases"]
    if not isinstance(names, list) or not names or not all(isinstance(n, str) for n in names):
        raise ValueError("cases must be a nonempty ordered list of registered input IDs")
    if len(set(names)) != len(names):
        raise ValueError("Duplicate case IDs")
    jobs = []
    for name in names:
        manifest = record_path(root, case_id(name))
        fingerprint = digest(manifest)
        verify(root, name)
        rec = read(root, name)
        if digest(manifest) != fingerprint:
            raise ValueError("Manifest changed during input verification: " + name)
        rec["manifest_sha256"] = fingerprint
        entry = Path(rec["entry"])
        if entry.suffix.lower() != ".dat" or entry.parent != Path("."):
            raise ValueError("Register a top-level GEM input DAT for batch execution")
        if any(Path(n).suffix.lower() in {".out", ".sr3", ".log", ".irf", ".mrf"}
               for n in rec["files"]):
            raise ValueError("Use an input-only case with no previous outputs")
        if {"launch.json", "result.json"} & {n.lower() for n in rec["files"]}:
            raise ValueError("Input bundle uses a reserved run-record filename")
        jobs.append(rec)
    return jobs


def retry_owners(runs, attempt):
    """A failed case can have only one immediate retry. Subsequent retries follow its child."""
    owners = {}
    for path in runs.glob("*/batch.json"):
        header = json.loads(directory(runs, path.relative_to(runs)).read_text(encoding="utf8"))
        if header.get("retry_from") == attempt:
            for name in header["cases"]:
                if name in owners:
                    raise ValueError("Multiple retries already recorded for " + name)
                owners[name] = path.parent.name
    return owners


def inspect_attempt(root, attempt):
    """Report durable receipts without treating an interrupted launch as a failed run."""
    runs = directory(root, "runs")
    dest = directory(runs, case_id(attempt))
    header = json.loads(directory(dest, "batch.json").read_text(encoding="utf8"))
    if (header["attempt"] != attempt or not isinstance(header["cases"], list) or
            not header["cases"] or len(set(header["cases"])) != len(header["cases"])):
        raise ValueError("Attempt identity mismatch")
    states = {}
    for name in header["cases"]:
        job = directory(dest, case_id(name))
        launch = directory(job, "launch.json")
        result = directory(job, "result.json")
        if not result.exists():
            traces = any(p.suffix.lower() in {".log", ".out", ".sr3", ".irf", ".mrf"} for p in job.glob("*"))
            states[name] = "unknown_after_launch" if launch.exists() or traces else "not_started"
            continue
        if not launch.is_file():
            raise ValueError("Result without launch receipt: " + name)
        launched = json.loads(launch.read_text(encoding="utf8"))
        receipt = json.loads(result.read_text(encoding="utf8"))
        if receipt.get("launch_sha256") and receipt["launch_sha256"] != digest(launch):
            raise ValueError("Launch record changed: " + name)
        if (not isinstance(launched["argv"], list) or len(launched["argv"]) != 3 or
                launched["argv"][:2] != [header["solver"], "-f"] or
                not isinstance(launched["argv"][-1], str) or type(receipt["exit_code"]) is not int):
            raise ValueError("Invalid launch or exit information: " + name)
        sizes = receipt["output_bytes"]
        expected_names = {Path(launched["argv"][-1]).stem + suffix for suffix in (".out", ".sr3")}
        if (not isinstance(sizes, dict) or not set(sizes) <= expected_names or
                any(type(size) is not int or size < 0 for size in sizes.values())):
            raise ValueError("Unexpected output names: " + name)
        successful = receipt["exit_code"] == 0 and len(sizes) == 2 and all(sizes.values())
        expected_status = "awaiting_native_review" if successful else "failed"
        if receipt["status"] != expected_status:
            raise ValueError("Unexpected result state: " + name)
        hashes = receipt.get("output_sha256")
        if hashes is None:
            states[name] = "legacy_review_required"
            continue
        if not receipt.get("launch_sha256"):
            raise ValueError("Missing launch fingerprint: " + name)
        present = {ref: (job / ref).stat().st_size for ref in expected_names if directory(job, ref).is_file()}
        if not isinstance(hashes, dict) or set(hashes) != set(sizes) or present != sizes:
            raise ValueError("Incomplete output receipt: " + name)
        for ref, expected in hashes.items():
            file = directory(job, ref)
            if not file.is_file() or digest(file) != expected:
                raise ValueError("Missing or changed output: " + ref)
        states[name] = expected_status
    return dict(attempt=attempt, states=states, manifests=header.get("manifests", {}),
                retried_by=retry_owners(runs, attempt),
                active_or_stale_lock=directory(runs, ".active.json").exists())


def check_retry(root, retry_from, manifests):
    previous = inspect_attempt(root, retry_from)
    if "unknown_after_launch" in previous["states"].values():
        raise ValueError("Unresolved solver launch: inspect processes and native files before recovery")
    for name, fingerprint in manifests.items():
        if name in previous["retried_by"]:
            raise ValueError("Already retried; inspect " + previous["retried_by"][name])
        if previous["states"].get(name) not in {"failed", "not_started"}:
            raise ValueError("Retry requires a failed or unstarted case: " + name)
        if previous["manifests"].get(name) != fingerprint:
            raise ValueError("Retry input differs or has no pinned manifest: " + name)


def run(project, plan, attempt, execute=False, retry_from=None, expect_plan=None, expect_inputs=None):
    root = project.resolve()
    raw = plan.read_bytes()
    plan_hash = hashlib.sha256(raw).hexdigest()
    if expect_plan is not None and plan_hash != expect_plan:
        raise ValueError("Plan changed since preview")
    jobs = input_jobs(root, json.loads(raw.decode("utf-8-sig")))
    names = [job["id"] for job in jobs]
    manifests = {job["id"]: job["manifest_sha256"] for job in jobs}
    inputs_hash = hashlib.sha256(json.dumps([plan_hash, manifests, retry_from], sort_keys=True).encode()).hexdigest()
    if expect_inputs is not None and expect_inputs != inputs_hash:
        raise ValueError("Plan, inputs or retry source changed since preview")
    if not execute:
        if retry_from:
            check_retry(root, retry_from, manifests)
        return dict(mode="preview", order=names, prepared=len(jobs), plan_sha256=plan_hash,
                    manifests=manifests, inputs_sha256=inputs_hash, retry_from=retry_from)
    exe = Path(os.environ.get("CMG_GEM_EXE", ""))
    if not exe.is_absolute() or not exe.is_file():
        raise ValueError("Set CMG_GEM_EXE to the absolute path of the locally verified GEM executable")
    runs = directory(root, "runs")
    dest = directory(runs, case_id(attempt))
    lock = directory(runs, ".active.json")
    meta = dict(attempt=attempt, started_utc=datetime.now(timezone.utc).isoformat(),
                dispatcher_pid=os.getpid(), plan_sha256=plan_hash, inputs_sha256=inputs_hash)
    try:
        publish(lock, meta)
    except FileExistsError as error:
        raise ValueError("Project batch lock exists. Inspect runs/.active.json before recovery.") from error
    created = False
    try:
        if retry_from:
            check_retry(root, retry_from, manifests)
        dest.mkdir(exist_ok=False)
        created = True
        publish(dest / "batch.json", dict(**meta, cases=names, solver=str(exe), solver_sha256=digest(exe),
                                         manifests=manifests, retry_from=retry_from))
        result = run_jobs(root, jobs, exe, dest)
    except BaseException:
        # A killed dispatcher can leave a live solver. Preserve the lock for manual reconciliation.
        if not created or not any((dest / name / "launch.json").exists() and
                                  not (dest / name / "result.json").exists() for name in names):
            lock.unlink()
        raise
    lock.unlink()
    return result


def run_jobs(root, jobs, exe, dest):
    finished = []
    for rec in jobs:
        name = rec["id"]
        if digest(record_path(root, name)) != rec["manifest_sha256"]:
            raise ValueError("Registered input manifest changed: " + name)
        source = directory(directory(root, "cases"), name)
        job = dest / name
        job.mkdir()
        for rel, expected in rec["files"].items():
            src = directory(source, rel)
            target = job / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, target)
            if digest(target) != expected:
                raise ValueError(f"Input changed during staging: {name}/{rel}")
        argv = [str(exe), "-f", rec["entry"]]
        publish(job / "launch.json", {"argv": argv, "input_files": rec["files"]})
        launch_hash = digest(job / "launch.json")
        with (job / "console.log").open("xb") as log:
            proc = subprocess.run(argv, cwd=job, stdout=log, stderr=subprocess.STDOUT,
                                  stdin=subprocess.DEVNULL, check=False)
        stem = job / Path(rec["entry"]).stem
        outputs = [job / (stem.name + suffix) for suffix in (".out", ".sr3")]
        present = {p.name: p.stat().st_size for p in outputs if directory(job, p.name).is_file()}
        ok = proc.returncode == 0 and len(present) == 2 and all(present.values())
        publish(job / "result.json", {"exit_code": proc.returncode, "output_bytes": present,
                                      "launch_sha256": launch_hash,
                                      "output_sha256": {p.name: digest(p) for p in outputs if p.name in present},
                                      "status": "awaiting_native_review" if ok else "failed"})
        if not ok:
            raise ValueError(f"Batch stopped at {name}; inspect {job}")
        finished.append(name)
    return {"mode": "executed", "awaiting_native_review": finished, "folder": str(dest)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--plan", type=Path)
    mode.add_argument("--inspect", help="Inspect a previous attempt without submitting work")
    parser.add_argument("--retry-from", help="Limit this plan to failed/remaining IDs from a previous attempt")
    parser.add_argument("--expect-plan", help="Require the SHA-256 returned by preview")
    parser.add_argument("--expect-inputs", help="Require the preview hash of plan, manifests and retry source")
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--attempt", help="Fresh attempt ID required with --execute")
    args = parser.parse_args()
    if args.inspect and (args.execute or args.attempt or args.retry_from or args.expect_plan or args.expect_inputs):
        parser.error("--inspect is read-only and takes only --project and the attempt ID")
    if args.execute and not args.attempt:
        parser.error("--execute requires --attempt")
    try:
        result = inspect_attempt(args.project.resolve(), args.inspect) if args.inspect else run(
            args.project, args.plan, args.attempt, args.execute, args.retry_from, args.expect_plan, args.expect_inputs)
        print(json.dumps(result, indent=2))
    except (OSError, KeyError, ValueError, TypeError) as exc:
        sys.exit(str(exc))
