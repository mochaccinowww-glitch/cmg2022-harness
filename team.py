"""Plan a research team or audit a coordinator's event log. Never launches agents or solvers."""
import argparse
from datetime import datetime
import json
from pathlib import Path
import sys

from harness import case_id, digest, evidence_hashes, evidence_path, read, record_path, verify


TIERS = {"solo": 1, "economy": 4, "standard": 8, "high": 12}
REVIEWS = ("recompute", "challenge")
SPECIALISTS = {
    "study": (
        "sources", "flow-mechanism", "production", "gas-oil-ratio", "controls",
        "material-balance", "sensitivity", "peer-review", "figure-data",
    ),
    "design": (
        "source-parameters", "geometry", "initial-state", "fluid", "rock-fluid",
        "controls", "paired-design", "resolution", "acceptance",
    ),
    "batch": (
        "lineage", "input-diff", "dependencies", "restart", "controls",
        "convergence", "material-balance", "response", "coverage",
    ),
    "report": (
        "sources", "claim-scope", "units", "statistics", "figure-data",
        "native-export", "captions", "cross-references", "delivery",
    ),
}
STUDY_GROUPS = (
    ("sources", "flow-mechanism"),
    ("production", "gas-oil-ratio"),
    ("controls", "material-balance"),
    ("sensitivity",),
    ("figure-data", "peer-review"),
)


def capacity(tier, total=None, children=None, active=0):
    if tier is not None and (not isinstance(tier, str) or tier not in TIERS):
        raise ValueError("Unknown tier")
    if total is not None and tier is not None:
        raise ValueError("Choose a named tier or an explicit total, not both")
    for name, value, minimum in (("total", total, 1), ("children", children, 0), ("active", active, 0)):
        if value is not None and (type(value) is not int or value < minimum):
            raise ValueError(f"Invalid {name}")
    label = "custom" if total is not None else tier or "standard"
    budget = total if total is not None else TIERS[label]
    effective = min(budget, 1 + children) if children is not None else budget
    return dict(tier=label, budget_including_lead=budget, runtime_child_limit=children,
                effective_ceiling=effective, active_children=active,
                room_for_new_children=max(0, effective - 1 - active))


def plan(task="study", tier=None, total=None, children=None, active=0, focus=None):
    if task == "simple":
        if total not in (None, 1) or tier not in (None, "solo"):
            raise ValueError("Use study, design, batch or report for multi-agent work")
        tier, total = "solo", None
    limits = capacity(tier, total, children, active)
    topics = list(focus or SPECIALISTS.get(task, ()))
    if len(topics) != len(set(topics)) or set(topics) & {"lead", *REVIEWS}:
        raise ValueError("Use distinct specialist duties, separate from lead and reviewers")
    slots = limits["effective_ceiling"] - 1
    groups = []
    if slots:
        groups = [[role] for role in REVIEWS]
        specialists = min(max(0, slots - 2), len(topics))
        if specialists == 5 and task == "study" and not focus:
            groups.extend([list(group) for group in STUDY_GROUPS])
        elif specialists:
            groups.extend([topics[i::specialists] for i in range(specialists)])
    # The coordinator performs any residual work, including when only reviewers fit.
    lead_work = topics if slots <= 2 else []
    return dict(mode="plan_only", task=task, **limits, lead_work=lead_work,
                allocation_scope="whole team; fill uncovered roles only within room_for_new_children",
                child_work=groups, independent_review="unavailable" if not slots else
                "separate_waves" if slots == 1 else "two_distinct_reviewers",
                execution_authorized=False)


def required_text(record, key):
    value = record.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Missing or invalid {key}")
    return value.strip()


def check_files(root, mapping):
    if not isinstance(mapping, dict) or not mapping:
        raise ValueError("Supply evidence as study-relative file paths mapped to SHA-256")
    for ref, expected in mapping.items():
        if digest(evidence_path(root, ref)) != expected:
            raise ValueError("Evidence changed: " + ref)


def event_capacity(record, current=None):
    keys = {"tier", "total", "children"} & record.keys()
    if current and not keys:
        raise ValueError("Specify the new tier, total or observed capacity")
    if any(record[key] is None for key in keys):
        raise ValueError("Explicit null cannot set a capacity")
    previous = current or {}
    children = record.get("children", previous.get("runtime_child_limit"))
    if current and keys == {"children"}:
        if current["tier"] == "custom":
            return capacity(None, current["budget_including_lead"], children)
        return capacity(current["tier"], children=children)
    return capacity(record.get("tier"), record.get("total"), children)


def pin(root, names, files):
    root = root.resolve(strict=True)
    if not names and not files:
        raise ValueError("Specify --case or --file")
    manifests = {}
    for name in names:
        path = record_path(root, name)
        pinned = digest(path)
        verify(root, name)
        if digest(path) != pinned:
            raise ValueError("Manifest changed during verification")
        manifests[name] = pinned
    return dict(cases=manifests, inputs=evidence_hashes(root, files))


def audit(root, record, final=False):
    """Replay start/finish events in report order. Counts describe the supplied record only."""
    root = root.resolve(strict=True)
    if not isinstance(record, dict) or record.get("schema") != 1:
        raise ValueError("Expected team record schema 1")
    lead = required_text(record, "lead")
    question = required_text(record, "question")
    cases = record.get("cases", {})
    if not isinstance(cases, dict):
        raise ValueError("cases must map case IDs to manifest SHA-256")
    if cases and pin(root, cases, [])["cases"] != cases:
        raise ValueError("Review refers to a different manifest")
    inputs = record.get("inputs", {})
    if not isinstance(inputs, dict) or (not inputs and not cases):
        raise ValueError("Supply input evidence or registered cases")
    if inputs:
        check_files(root, inputs)
    shared = set(cases.values()) | set(inputs.values())
    for name in cases:
        shared.update(read(root, name)["files"].values())
    events = record.get("events")
    if not isinstance(events, list):
        raise ValueError("events must be a list")
    limits = event_capacity(record)
    active, identities, reviews = {}, {}, {}
    assignments, changes = [], []
    peak = 1
    previous = None
    failures = []
    for event in events:
        if not isinstance(event, dict):
            raise ValueError("Invalid event")
        when = datetime.fromisoformat(required_text(event, "at").replace("Z", "+00:00"))
        if when.utcoffset() is None or (previous and when < previous):
            raise ValueError("Use chronological timestamps with a time zone")
        previous = when
        action = required_text(event, "action")
        if action == "switch":
            limits = event_capacity(event, limits)
            changes.append(dict(at=event["at"], reason=required_text(event, "reason"),
                                ceiling=limits["effective_ceiling"], retained_children=len(active)))
            continue
        agent = required_text(event, "agent")
        if action == "start":
            role = case_id(required_text(event, "role"))
            if agent == lead or agent in active or role == "lead":
                raise ValueError("Invalid lead or concurrently repeated agent")
            if len(active) + 1 >= limits["effective_ceiling"]:
                raise ValueError("No free child slot at this event")
            group = role if role in REVIEWS else "specialist"
            if identities.setdefault(agent, group) != group:
                raise ValueError("Reviewers must be distinct from each other and from analysts")
            if role in REVIEWS:
                if any(work["role"] == role for work in active.values()):
                    raise ValueError("Review duty already in progress")
                reviews.pop(role, None)
            entry = dict(agent=agent, role=role, start=event["at"], status="running",
                         requested_model=event.get("requested_model"), requested_effort=event.get("requested_effort"),
                         observed_model=event.get("observed_model"), observed_effort=event.get("observed_effort"))
            for key in ("requested_model", "requested_effort", "observed_model", "observed_effort"):
                if entry[key] is not None:
                    entry[key] = required_text(entry, key)
            if entry["observed_model"] or entry["observed_effort"]:
                entry["metadata_source"] = required_text(event, "metadata_source")
            active[agent] = entry
            assignments.append(entry)
            peak = max(peak, 1 + len(active))
        elif action == "finish":
            if agent not in active:
                raise ValueError("Finish event without an active assignment")
            entry = active.pop(agent)
            if "role" in event and event["role"] != entry["role"]:
                raise ValueError("Finish role does not match start")
            outcome = required_text(event, "status")
            if outcome not in {"completed", "failed", "cancelled"}:
                raise ValueError("Invalid finish status")
            entry.update(end=event["at"], status=outcome, result=required_text(event, "result"))
            if outcome != "completed":
                failures.append(entry["role"])
            elif entry["role"] in REVIEWS:
                entry["method"] = required_text(event, "method")
                check_files(root, event.get("evidence"))
                entry["evidence"] = event["evidence"]
                reviews[entry["role"]] = entry
        else:
            raise ValueError("Unknown event action")

    missing = sorted(set(REVIEWS) - reviews.keys())
    if not missing:
        first, second = (reviews[role]["evidence"] for role in REVIEWS)
        a = set(first.values()) - shared
        b = set(second.values()) - shared
        if not (a - b and b - a):
            raise ValueError("Reviewers need distinct review records")
    if final:
        if active or missing:
            raise ValueError("Final review requires closed assignments and both independent reports")
        required_text(record, "decision")
        required_text(record, "limitations")
        if failures:
            required_text(record, "failure_disposition")
    return dict(scope="declared events and file integrity", example=record.get("example", False),
                question=question, lead=lead,
                unique_children=len(identities), assignments=len(assignments), peak_including_lead=peak,
                active_including_lead=1 + len(active),
                remaining_slots=max(0, limits["effective_ceiling"] - 1 - len(active)),
                current_ceiling=limits["effective_ceiling"], changes=changes, work=assignments,
                missing_reviews=missing, unsuccessful_roles=failures, final_record_checked=final,
                decision=record.get("decision"), limitations=record.get("limitations"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    preview = sub.add_parser("plan", help="Print role allocation and available capacity")
    preview.add_argument("--task", choices=["simple", *SPECIALISTS], default="study")
    budget = preview.add_mutually_exclusive_group()
    budget.add_argument("--tier", choices=TIERS)
    budget.add_argument("--total", type=int, help="Explicit cap including the lead")
    preview.add_argument("--children", type=int, help="Observed runtime child ceiling excluding the lead")
    preview.add_argument("--active", type=int, default=0, help="Children already in flight")
    preview.add_argument("--focus", type=case_id, action="append", help="Repeat for independent specialist duties")
    fingerprints = sub.add_parser("pin", help="Print verified case and evidence fingerprints")
    fingerprints.add_argument("--project", type=Path, required=True)
    fingerprints.add_argument("--case", action="append", default=[])
    fingerprints.add_argument("--file", action="append", default=[])
    check = sub.add_parser("audit", help="Read an existing event log from a study")
    check.add_argument("--project", type=Path, required=True)
    check.add_argument("--log", required=True, help="Path relative to study")
    check.add_argument("--final", action="store_true")
    args = parser.parse_args()
    if args.command == "plan":
        result = plan(args.task, args.tier, args.total, args.children, args.active, args.focus)
    elif args.command == "pin":
        result = pin(args.project, args.case, args.file)
    else:
        root = args.project.resolve(strict=True)
        log = evidence_path(root, args.log)
        result = audit(root, json.loads(log.read_text(encoding="utf-8-sig")), args.final)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError) as error:
        sys.exit(str(error))
