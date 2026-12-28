"""Check mapped compositional simulation exports. Reads registered files only."""
import argparse
import csv
import hashlib
import io
import json
import math
from pathlib import Path
import sys

from harness import digest, evidence_path, read, record_path, verify


# Unit conversions for the small, explicit export contract. No fluid-dependent conversion.
FACTORS = {
    "day": {"d": 1.0, "h": 1 / 24},
    "pressure": {"kPa": 1.0, "MPa": 1000.0, "bar": 100.0},
    "rate": {"sm3/d": 1.0, "sm3/h": 24.0},
    "fraction": {"fraction": 1.0, "%": 0.01},
    "mass": {"kg": 1.0, "t": 1000.0},
}
DIMENSIONS = {
    "time": "day", "bhp": "pressure", "oil": "rate", "gas": "rate",
    "so": "fraction", "sg": "fraction", "sw": "fraction",
    "injected": "mass", "produced": "mass", "inventory": "mass",
}
SCOPE = ("component", "boundary", "well", "cell", "pressure_datum", "standard_conditions",
         "time_origin", "sampling")


def number(value, name):
    if isinstance(value, bool):
        raise ValueError(f"Invalid number for {name}")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"Non-finite value for {name}")
    return result


def load_export(root, name, contract):
    """Both mapping and source must be part of one verified case."""
    manifest = record_path(root, name)
    pinned = digest(manifest)
    verify(root, name)
    rec = read(root, name)
    folder = root / "cases" / name

    def content(ref):
        if not isinstance(ref, str) or ref not in rec["files"]:
            raise ValueError(f"Unregistered export or mapping: {ref}")
        raw = evidence_path(folder, ref).read_bytes()
        if hashlib.sha256(raw).hexdigest() != rec["files"][ref]:
            raise ValueError(f"Changed during read: {ref}")
        return raw.decode("utf-8-sig")

    config = json.loads(content(contract))
    if not isinstance(config, dict) or config.get("schema") != 1:
        raise ValueError("Expected export mapping schema 1")
    for key in (*SCOPE, "solver", "version", "tolerance_basis", "source"):
        if not isinstance(config.get(key), str) or not config[key].strip():
            raise ValueError(f"Missing export metadata: {key}")
    if config["accounting"] != "closed_nonreactive_all_phases":
        raise ValueError("Account for boundary fluxes and reactions in a dedicated balance first")
    columns = config["columns"]
    if not isinstance(columns, dict) or set(columns) != {*DIMENSIONS, "control"}:
        raise ValueError("Incomplete or unknown column mapping")
    factors = {}
    headers = {}
    for field, pair in columns.items():
        if not isinstance(pair, list) or len(pair) != 2 or not all(isinstance(x, str) and x.strip() for x in pair):
            raise ValueError("Supply a [header, unit] pair for " + field)
        header, unit = pair
        headers[field] = header
        if field == "control":
            if unit != "actual":
                raise ValueError("Expected the actual active control mode")
        else:
            units = FACTORS[DIMENSIONS[field]]
            if unit not in units:
                raise ValueError(f"Unsupported unit {unit} for {field}")
            factors[field] = units[unit]
    reader = csv.DictReader(io.StringIO(content(config["source"]), newline=""), strict=True)
    fields = reader.fieldnames or []
    if len(fields) != len(set(fields)) or len(set(headers.values())) != len(headers):
        raise ValueError("Duplicate columns or reused source fields")
    if not set(headers.values()).issubset(fields):
        raise ValueError("Source export is missing mapped headers")
    rows = []
    for line, raw in enumerate(reader, 2):
        if None in raw or None in raw.values():
            raise ValueError(f"Malformed row {line}")
        mode = raw[headers["control"]].strip().upper()
        if mode not in {"BHP", "OIL", "LIQUID", "GAS", "SHUT", "UNKNOWN"}:
            raise ValueError(f"Unknown control on row {line}")
        row = {field: number(number(raw[headers[field]], field) * factor, field)
               for field, factor in factors.items()}
        rows.append(dict(row, control=mode))
    if digest(manifest) != pinned:
        raise ValueError("Manifest changed during import")
    return config, rows, dict(case=name, manifest_sha256=pinned, solver=config["solver"],
                              version=config["version"], contract=contract, source=config["source"],
                              source_sha256=rec["files"][config["source"]], contract_sha256=rec["files"][contract])


def check(config, rows):
    start = number(config["start_day"], "start_day")
    end = number(config["end_day"], "end_day")
    sat_tol = number(config["saturation_tol"], "saturation_tol")
    mb_tol = number(config["balance_tol_kg"], "balance_tol_kg")
    interval_tol = config.get("interval_tol_kg")
    if interval_tol is not None:
        interval_tol = number(interval_tol, "interval_tol_kg")
        if interval_tol < 0:
            raise ValueError("Negative interval tolerance")
    floor = number(config["min_oil_sm3_d"], "min_oil_sm3_d")
    if end <= start or not 0 <= sat_tol < 1 or min(mb_tol, floor) < 0:
        raise ValueError("Invalid window, tolerances or oil-rate threshold")
    if len(rows) < 2 or not math.isclose(rows[0]["time"], start, rel_tol=0, abs_tol=1e-8) or not math.isclose(
            rows[-1]["time"], end, rel_tol=0, abs_tol=1e-8):
        raise ValueError("Missing start or end of the declared window")
    initial = rows[0]
    previous = None
    maximum = 0.0
    interval_maximum = 0.0
    diagnostics = []
    for row in rows:
        day = row["time"]
        if previous and (day <= previous["time"] or any(
                row[k] < previous[k] for k in ("injected", "produced"))):
            raise ValueError(f"Time reversal, duplicate frame or cumulative reset at {day} d")
        if row["bhp"] <= 0 or min(row[k] for k in ("oil", "gas", "injected", "produced", "inventory")) < 0:
            raise ValueError(f"Expected absolute BHP and nonnegative rates/masses at {day} d")
        sats = [row[k] for k in ("so", "sg", "sw")]
        if min(sats) < -sat_tol or max(sats) > 1 + sat_tol or abs(sum(sats) - 1) > sat_tol:
            raise ValueError(f"Invalid saturation or closure at {day} d")
        residual = number((row["inventory"] - initial["inventory"]) -
                          (row["injected"] - initial["injected"]) +
                          (row["produced"] - initial["produced"]), "balance")
        maximum = max(maximum, abs(residual))
        if abs(residual) > mb_tol:
            raise ValueError(f"Component balance outside tolerance at {day} d: {residual:g} kg")
        interval = None
        if previous:
            interval = number(residual - diagnostics[-1]["residual_kg"], "interval balance")
            interval_maximum = max(interval_maximum, abs(interval))
            if interval_tol is not None and abs(interval) > interval_tol:
                raise ValueError(f"Interval balance outside tolerance at {day} d: {interval:g} kg")
        if row["control"] == "SHUT" and (row["oil"] or row["gas"]):
            raise ValueError("Shut producer with nonzero instantaneous production")
        pressure_role = {"BHP": "control", "UNKNOWN": "unknown", "SHUT": "shut"}.get(
            row["control"], "candidate_response")
        gor = number(row["gas"] / row["oil"], "GOR") if row["oil"] > floor else None
        diagnostics.append(dict(day=day, control=row["control"], bhp_role=pressure_role,
                                gor_sm3_sm3=gor, residual_kg=residual, interval_residual_kg=interval))
        previous = row
    return dict(max_abs_residual_kg=maximum, max_abs_interval_residual_kg=interval_maximum,
                interval_tol_kg=interval_tol, frames=len(rows), diagnostics=diagnostics)


def examine(root, name, mapping, other=None):
    root = root.resolve(strict=True)
    config, rows, origin = load_export(root, name, mapping)
    scope = {field: config[field] for field in SCOPE}
    report = dict(scope=scope, origin=origin, checks=check(config, rows),
                  bounds={k: config[k] for k in ("start_day", "end_day", "saturation_tol", "balance_tol_kg",
                                                 "min_oil_sm3_d", "tolerance_basis")},
                  interpretation="export consistency only")
    if other:
        alt, second, source = load_export(root, other, mapping)
        if any(alt[field] != config[field] for field in SCOPE):
            raise ValueError("Incompatible measurement scopes")
        report["other"] = dict(origin=source, checks=check(alt, second),
                               bounds={key: alt[key] for key in report["bounds"]})
        if len(rows) != len(second) or any(
            not math.isclose(a["time"], b["time"], rel_tol=0, abs_tol=1e-8) or a["control"] != b["control"]
            for a, b in zip(rows, second)
        ):
            raise ValueError("Align report times and active controls before comparison")
        report["max_abs_delta"] = {
            k: max(abs(a[k] - b[k]) for a, b in zip(rows, second)) for k in DIMENSIONS
        }
        report["units"] = {k: next(iter(FACTORS[v])) for k, v in DIMENSIONS.items()}
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True, type=Path)
    parser.add_argument("--case", required=True)
    parser.add_argument("--mapping", default="mapping.json")
    parser.add_argument("--compare", help="Another registered case using the same mapping filename")
    args = parser.parse_args()
    try:
        print(json.dumps(examine(args.project, args.case, args.mapping, args.compare), indent=2, allow_nan=False))
    except (OSError, KeyError, TypeError, ValueError, csv.Error, OverflowError) as error:
        sys.exit(str(error))
