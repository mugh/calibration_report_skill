#!/usr/bin/env python3
"""Calibration report calculator.

Reads the run input JSON (instrument, standards with certificate points,
readings, user-supplied uncertainty components, environment, conformity)
and writes a result JSON. No third-party packages.

Usage:
    python compute.py input.json -o result.json
"""

import argparse
import copy
import hashlib
import importlib.util
import json
import math
import os
import re
import subprocess
import sys
from datetime import date

import terms
from engine import (
    FormulaError,
    find_standard,
    resolve_component,
    explicit_tolerance_bases,
    basis_reference,
    eval_tolerance_value,
)


# ---------------------------------------------------------------- numbers

def as_float(value, field="value"):
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{field}: expected a number, got {value!r}")


def decimals_from_resolution(res):
    if res is None:
        return None
    res = float(res)
    if res <= 0:
        return None
    text = f"{res:.12f}".rstrip("0").rstrip(".")
    if "." not in text:
        return 0
    return len(text.split(".", 1)[1])


def round_sig(value, sig=2):
    if value is None:
        return None
    if value == 0:
        return 0.0
    exponent = math.floor(math.log10(abs(value)))
    places = sig - 1 - exponent
    return round(value, places)


def fmt_num(value, decimals=None):
    if value is None:
        return "N/A"
    if decimals is None:
        return f"{value:g}"
    return f"{value:.{decimals}f}"


# ---------------------------------------------------------------- Student t

def _betacf(a, b, x, max_iter=200, eps=3e-14):
    qab = a + b
    qap = a + 1.0
    qam = a - 1.0
    c = 1.0
    d = 1.0 - qab * x / qap
    if abs(d) < 1e-300:
        d = 1e-300
    d = 1.0 / d
    h = d
    for m in range(1, max_iter + 1):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        if abs(d) < 1e-300:
            d = 1e-300
        c = 1.0 + aa / c
        if abs(c) < 1e-300:
            c = 1e-300
        d = 1.0 / d
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        if abs(d) < 1e-300:
            d = 1e-300
        c = 1.0 + aa / c
        if abs(c) < 1e-300:
            c = 1e-300
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < eps:
            return h
    return h


def _betai(a, b, x):
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    log_bt = (math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b)
              + a * math.log(x) + b * math.log1p(-x))
    bt = math.exp(log_bt)
    if x < (a + 1.0) / (a + b + 2.0):
        return bt * _betacf(a, b, x) / a
    return 1.0 - bt * _betacf(b, a, 1.0 - x) / b


def _t_cdf(t, nu):
    x = nu / (nu + t * t)
    tail = 0.5 * _betai(nu / 2.0, 0.5, x)
    return 1.0 - tail if t >= 0 else tail


def t_ppf_95(nu):
    """Two-sided 95% coverage factor for Student t with nu degrees of freedom."""
    if nu is None or math.isinf(nu) or nu > 1e7:
        return 2.0
    if nu <= 0:
        return 2.0
    lo, hi = 0.0, 20.0
    for _ in range(120):
        mid = (lo + hi) / 2.0
        if _t_cdf(mid, nu) < 0.975:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2.0


# ---------------------------------------------------------------- statistics

def mean(values):
    return sum(values) / len(values)


def percent_of(value, reference):
    """Return ``value`` as a percentage of ``reference``, or None at zero."""
    if value is None or reference is None or abs(reference) < 1e-15:
        return None
    return value / reference * 100.0


def sample_sd(values):
    if len(values) < 2:
        return None
    m = mean(values)
    ss = math.fsum((v - m) ** 2 for v in values)
    scale = max((abs(v) for v in values), default=0.0) or 1.0
    # Identical readings can leave ~1e-33 of float noise. Treat that as zero
    # repeatability instead of reporting a meaningless 1e-17 ui.
    if ss <= (1e-12 * scale) ** 2:
        return 0.0
    return math.sqrt(ss / (len(values) - 1))


# ---------------------------------------------------------------- interpolation

def _clean_correction_points(points):
    clean = []
    for item in points:
        sp = as_float(item.get("setpoint"), "corrections.setpoint")
        corr = as_float(item.get("correction"), "corrections.correction")
        if sp is None or corr is None:
            continue
        clean.append((sp, corr))
    clean.sort(key=lambda pair: pair[0])
    return clean


def interp_correction(points, x):
    """Linear interpolation over certificate correction points.

    Returns (correction, status, detail). Never extrapolates.
    """
    clean = _clean_correction_points(points)
    if not clean:
        return None, "NO_DATA", "no correction points"
    if x < clean[0][0] or x > clean[-1][0]:
        return None, "OUT_OF_RANGE", (
            f"reading {x:g} outside correction range "
            f"{clean[0][0]:g}..{clean[-1][0]:g}"
        )
    for sp, corr in clean:
        if abs(x - sp) < 1e-12:
            return corr, "EXACT", f"exact point {sp:g}"
    for (x0, y0), (x1, y1) in zip(clean, clean[1:]):
        if x0 < x < x1:
            corr = y0 + (x - x0) * (y1 - y0) / (x1 - x0)
            return corr, "INTERPOLATED", f"between {x0:g} and {x1:g}"
    return None, "NO_DATA", "interpolation failed"


def nearest_correction(points, x):
    """Use the correction at the nearest certificate point.

    Returns (correction, status, detail). Never extrapolates: a reading
    outside the certificate range is still OUT_OF_RANGE. Ties choose the lower
    setpoint.
    """
    clean = _clean_correction_points(points)
    if not clean:
        return None, "NO_DATA", "no correction points"
    if x < clean[0][0] or x > clean[-1][0]:
        return None, "OUT_OF_RANGE", (
            f"reading {x:g} outside correction range "
            f"{clean[0][0]:g}..{clean[-1][0]:g}"
        )
    for sp, corr in clean:
        if abs(x - sp) < 1e-12:
            return corr, "EXACT", f"exact point {sp:g}"
    sp, corr = min(clean, key=lambda pair: (abs(pair[0] - x), pair[0]))
    return corr, "NEAREST", f"nearest to {sp:g}"


CORRECTION_METHODS = {
    "linear": "linear",
    "interpolate": "linear",
    "interpolation": "linear",
    "nearest": "nearest",
    "nearest_neighbor": "nearest",
    "jarak_terdekat": "nearest",
}


def normalize_correction_method(value):
    key = str(value or "linear").strip().lower().replace("-", "_").replace(" ", "_")
    if key not in CORRECTION_METHODS:
        raise ValueError(
            f"correction_method must be 'linear' or 'nearest', got {value!r}."
        )
    return CORRECTION_METHODS[key]


def correction_lookup(points, x, method="linear"):
    method = normalize_correction_method(method)
    if method == "nearest":
        return nearest_correction(points, x)
    return interp_correction(points, x)


def normalize_coverage_factor_mode(value):
    if value is None or value == "":
        return "2"
    key = str(value).strip().lower().replace(" ", "_").replace("-", "_")
    if key in ("2", "fixed2", "fixed_2", "k2", "k_2", "k=2"):
        return "2"
    if key in ("dof", "welch_satterthwaite", "welch_satterthwaites", "ws"):
        return "dof"
    raise ValueError(
        "coverage_factor_mode must be '2' or 'dof' "
        f"(aliases: fixed2, welch_satterthwaite), got {value!r}."
    )


# ---------------------------------------------------------------- components

def combine(components, coverage_factor_mode="2"):
    mode = normalize_coverage_factor_mode(coverage_factor_mode)
    uc_sq = sum((item["c"] * item["ui"]) ** 2 for item in components)
    uc = math.sqrt(uc_sq)
    if uc == 0:
        return 0.0, None, 2.0
    denom = 0.0
    finite = False
    for item in components:
        dof = item["dof"]
        if dof is None or math.isinf(dof):
            continue
        finite = True
        if dof <= 0:
            continue
        denom += (item["c"] * item["ui"]) ** 4 / dof
    if not finite or denom == 0:
        nu_eff = None
    else:
        nu_eff = uc ** 4 / denom
    if mode == "dof":
        k = t_ppf_95(nu_eff)
    else:
        k = 2.0
    return uc, nu_eff, k


# ---------------------------------------------------------------- CMC

def pick_cmc(ranges, setpoint):
    hits = []
    for row in ranges or []:
        lo = as_float(row.get("lo"), "cmc.lo")
        hi = as_float(row.get("hi"), "cmc.hi")
        u = as_float(row.get("u"), "cmc.u")
        if lo is None or hi is None or u is None:
            continue
        if lo - 1e-12 <= setpoint <= hi + 1e-12:
            hits.append(u)
    if not hits:
        return None
    return max(hits)


# ---------------------------------------------------------------- conformity

def conformity_status(deviation, tolerance, mode, guard, U):
    if tolerance is None:
        return "NOT_EVALUATED"
    if mode == "simple":
        return "PASS" if abs(deviation) <= tolerance + 1e-12 else "FAIL"
    w = guard if guard is not None else 0.0
    if abs(deviation) <= tolerance - w + 1e-12:
        return "PASS"
    if abs(deviation) > tolerance + w + 1e-12:
        return "FAIL"
    return "INDETERMINATE"


# ---------------------------------------------------------------- env

MISSING_MARKERS = ("-", "N/A")


def env_is_missing(raw):
    """True when environment readings are an explicit N/A / - marker."""
    return (
        isinstance(raw, dict)
        and isinstance(raw.get("readings"), str)
        and raw["readings"].strip().upper() in MISSING_MARKERS
    )


def env_block(raw, label):
    if not raw or env_is_missing(raw):
        return None
    readings = [as_float(x, f"environment.{label}") for x in raw.get("readings", [])]
    readings = [x for x in readings if x is not None]
    if not readings:
        return None
    res = as_float(raw.get("resolution"), f"environment.{label}.resolution")
    cert_u = as_float(raw.get("cert_u"), f"environment.{label}.cert_u")
    cert_k = as_float(raw.get("cert_k"), f"environment.{label}.cert_k") or 2.0
    m = mean(readings)
    components = []
    if len(readings) >= 2:
        sd = sample_sd(readings)
        components.append({
            "name": f"{label} repeatability",
            "type": "A",
            "ui": sd / math.sqrt(len(readings)),
            "c": 1.0,
            "dof": len(readings) - 1,
            "note": f"s/sqrt(n), n={len(readings)}",
        })
    else:
        components.append({
            "name": f"{label} repeatability",
            "type": "A",
            "ui": 0.0,
            "c": 1.0,
            "dof": None,
            "note": "single reading",
        })
    if cert_u is not None:
        components.append({
            "name": f"{label} certificate",
            "type": "B",
            "ui": cert_u / cert_k,
            "c": 1.0,
            "dof": None,
            "note": f"U/k, k={cert_k:g}",
        })
    if res is not None:
        components.append({
            "name": f"{label} resolution",
            "type": "B",
            "ui": (res / 2.0) / math.sqrt(3.0),
            "c": 1.0,
            "dof": None,
            "note": "q/2 rectangular",
        })
    uc, nu_eff, k = combine(components)
    U = k * uc
    return {
        "label": label,
        "unit": raw.get("unit", ""),
        "n": len(readings),
        "readings": readings,
        "mean": m,
        "sd": sample_sd(readings),
        "resolution": res,
        "decimals": decimals_from_resolution(res),
        "components": components,
        "uc": uc,
        "nu_eff": nu_eff,
        "k": k,
        "U": U,
        "U_report": round_sig(U, 2),
    }


# ---------------------------------------------------------------- main

SECTION_FIELDS = (
    "unit",
    "quantity",
    "std_unit",
    "conversion",
    "correction_method",
    "result_mode",
    "input_type",
    "points",
    "components",
    "cmc",
    "conformity",
    "resolution",
    "range",
    "standards",
    "footnote",
    "procedure",
    "profile",
    "profile_txt",
    "presentation",
    "coverage_factor_mode",
)


def _slug(text):
    text = re.sub(r"[^a-z0-9]+", "-", str(text or "").lower()).strip("-")
    return text or "section"


def normalize_sections(data):
    """Return (common, sections).

    A legacy flat input is wrapped as one section with id ``general``. Every
    section inherits a missing field from the top level, so a shared instrument,
    standard list, environment, or component list only needs to be written once.
    """
    common = dict(data)
    raw_sections = data.get("sections")

    if raw_sections in (None, []):
        section = {
            "id": "general",
            "label": data.get("quantity") or "General",
        }
        for key in SECTION_FIELDS:
            if key in data:
                section[key] = data[key]
        return common, [section]

    if not isinstance(raw_sections, list):
        raise ValueError("sections must be a list.")

    sections = []
    used = set()
    for index, raw in enumerate(raw_sections, start=1):
        if not isinstance(raw, dict):
            raise ValueError(f"Section {index} must be an object.")
        section = dict(raw)
        label = section.get("label") or section.get("quantity") or f"Section {index}"
        section["label"] = str(label)
        base_id = _slug(section.get("id") or label)
        section_id = base_id
        suffix = 2
        while section_id in used:
            section_id = f"{base_id}-{suffix}"
            suffix += 1
        used.add(section_id)
        section["id"] = section_id
        for key in SECTION_FIELDS:
            if key not in section:
                section[key] = data.get(key)
        if section.get("points") is None:
            section["points"] = []
        sections.append(section)

    return common, sections


def section_view(common, section):
    """Build the flat data dict the single-section engine expects."""
    view = {key: value for key, value in common.items() if key != "sections"}
    for key in SECTION_FIELDS:
        view[key] = section.get(key)
    view["uut"] = dict(common.get("uut", {}) or {})
    if section.get("resolution") is not None:
        view["uut"]["resolution"] = section["resolution"]
    if section.get("range") is not None:
        view["uut"]["range"] = section["range"]
    view["quantity"] = section.get("quantity") or common.get("quantity")
    view["label"] = section.get("label")
    view["section_id"] = section.get("id")
    view["standards"] = (
        section.get("standards")
        if section.get("standards") is not None
        else common.get("standards", [])
    )
    lab = dict(common.get("lab") or {})
    if section.get("procedure") is not None:
        lab["procedure"] = section.get("procedure")
    view["lab"] = lab
    if section.get("profile") is not None:
        view["profile"] = section.get("profile")
    return view


def standard_gate_blockers(data):
    """Core certificate gates shared by every profile."""
    blockers = []
    warnings = []
    uut = data.get("uut") or {}
    cal_raw = uut.get("calibration_date")
    cal_date = None
    if not cal_raw:
        blockers.append(
            "Calibration date is missing; supply uut.calibration_date (YYYY-MM-DD)."
        )
    else:
        try:
            cal_date = date.fromisoformat(str(cal_raw))
        except ValueError:
            blockers.append(
                f"Calibration date {cal_raw!r} is not a valid ISO date (YYYY-MM-DD)."
            )
    for std in data.get("standards") or []:
        asset = std.get("asset_id")
        due_raw = std.get("due_date")
        if not due_raw:
            blockers.append(f"Standard {asset}: due date missing.")
            continue
        try:
            due = date.fromisoformat(str(due_raw))
        except ValueError:
            blockers.append(
                f"Standard {asset}: due date {due_raw!r} is not a valid ISO date (YYYY-MM-DD)."
            )
            continue
        if cal_date is not None and due < cal_date:
            blockers.append(
                f"Standard {asset} certificate expired ({due_raw}) before "
                f"calibration date ({cal_raw})."
            )
    return blockers, warnings


def uut_summary(uut, resolution, decimals, unit):
    uut = uut or {}
    return {
        "asset_id": uut.get("asset_id"),
        "instrument_name": uut.get("instrument_name"),
        "manufacturer": uut.get("manufacturer"),
        "model": uut.get("model"),
        "serial_number": uut.get("serial_number"),
        "range": uut.get("range"),
        "resolution": resolution,
        "decimals": decimals,
        "unit": unit,
    }


def standards_summary(standards):
    out = []
    for std in standards or []:
        item = {
            "asset_id": std.get("asset_id"),
            "name": std.get("name"),
            "role": std.get("role"),
        }
        if std.get("function") is not None:
            item["function"] = std.get("function")
        out.append(item)
    return out


def parse_conformity(conformity_in, blockers):
    registry = terms.load_registry()
    default_basis = registry["expression"].get("percent_default_basis", "standard")
    enabled = bool(conformity_in.get("enabled"))
    mode = conformity_in.get("mode") or "simple"
    rule_text = conformity_in.get("rule_text", "")
    tol_raw = conformity_in.get("tolerance")
    guard_raw = conformity_in.get("guard")
    valid = True
    basis = default_basis
    if enabled:
        if mode not in ("simple", "guardband"):
            blockers.append("conformity.mode must be 'simple' or 'guardband'.")
            valid = False
        if tol_raw in (None, ""):
            blockers.append("Conformity enabled but conformity.tolerance is missing.")
            valid = False
        else:
            bases = explicit_tolerance_bases(tol_raw)
            if len(bases) > 1:
                blockers.append(
                    "conformity.tolerance must use only one percent basis "
                    "(standard, setpoint, or uut)."
                )
                valid = False
            elif bases:
                basis = next(iter(bases))
            if not isinstance(tol_raw, (int, float)) or isinstance(tol_raw, bool):
                try:
                    eval_tolerance_value(tol_raw, 1.0, 1.0, 1.0)
                except FormulaError as exc:
                    blockers.append(
                        f"conformity.tolerance {tol_raw!r} cannot be evaluated: {exc}"
                    )
                    valid = False
        if mode == "guardband" and guard_raw in (None, ""):
            blockers.append("Guard band mode requires conformity.guard.")
            valid = False
        if guard_raw not in (None, ""):
            if explicit_tolerance_bases(guard_raw) - {basis}:
                blockers.append(
                    "conformity.guard must use the same percent basis as tolerance."
                )
                valid = False
            if not isinstance(guard_raw, (int, float)) or isinstance(guard_raw, bool):
                try:
                    eval_tolerance_value(guard_raw, 1.0, 1.0, 1.0)
                except FormulaError as exc:
                    blockers.append(
                        f"conformity.guard {guard_raw!r} cannot be evaluated: {exc}"
                    )
                    valid = False
    return {
        "enabled": enabled,
        "mode": mode,
        "tolerance": tol_raw,
        "guard": guard_raw,
        "rule_text": rule_text,
        "basis": basis,
        "valid": valid,
    }


def _close_number(left, right):
    return abs(left - right) <= 1e-9 * max(1.0, abs(left), abs(right))


def parse_conversion(conversion_in, data_unit, blockers):
    """Parse explicit standard -> UUT conversion (factor and optional offset).

    The report/UUT unit is authoritative and must equal conversion.to.
    Same-dimension known units derive factor/offset from the unit registry;
    different-dimension or unknown units are treated as an explicit instrument
    transfer ratio and require conversion.factor.
    """
    if not conversion_in:
        unit = data_unit or "\u00b0C"
        return {
            "active": False, "from": None, "to": None,
            "factor": 1.0, "offset": 0.0,
            "uut_unit": unit, "std_unit": unit, "valid": True,
        }
    conv_from = conversion_in.get("from")
    conv_to = conversion_in.get("to")
    valid = True
    if not conv_from or not conv_to:
        blockers.append("conversion must define both 'from' and 'to' units.")
        valid = False
    derive = None
    if conv_from and conv_to:
        derive = terms.derive_affine(conv_from, conv_to)
    raw_factor = conversion_in.get("factor")
    raw_offset = conversion_in.get("offset")
    factor = None
    offset = None
    if raw_factor not in (None, ""):
        try:
            factor = as_float(raw_factor, "conversion.factor")
        except ValueError as exc:
            blockers.append(str(exc))
            valid = False
        if factor is not None and factor <= 0:
            blockers.append("conversion.factor must be a positive number.")
            valid = False
            factor = None
    if raw_offset not in (None, ""):
        try:
            offset = as_float(raw_offset, "conversion.offset")
        except ValueError as exc:
            blockers.append(str(exc))
            valid = False

    if derive is not None:
        derived_factor, derived_offset = derive
        if factor is None:
            factor = derived_factor
        elif not _close_number(factor, derived_factor):
            blockers.append(
                f"conversion.factor {factor:g} does not match unit conversion "
                f"{conv_from!r} -> {conv_to!r} (expected {derived_factor:g}); "
                "omit factor to use the unit derivation or correct it."
            )
            valid = False
        if offset is None:
            offset = derived_offset
        elif not _close_number(offset, derived_offset):
            blockers.append(
                f"conversion.offset {offset:g} does not match unit conversion "
                f"{conv_from!r} -> {conv_to!r} (expected {derived_offset:g})."
            )
            valid = False
    else:
        if factor is None and valid:
            blockers.append(
                f"conversion.factor is required for {conv_from!r} -> {conv_to!r}; "
                "unknown or different-dimension units are treated as an "
                "instrument transfer ratio."
            )
            valid = False
        if offset is None:
            offset = 0.0

    if factor is None:
        factor = 1.0
    if offset is None:
        offset = 0.0
    if data_unit and conv_to and not terms.units_same(conv_to, data_unit):
        blockers.append(
            f"Top-level unit {data_unit!r} does not match conversion.to "
            f"{conv_to!r}; conversion never changes the report/UUT unit."
        )
        valid = False
    uut_unit = data_unit or conv_to or "\u00b0C"
    std_unit = conv_from or uut_unit
    return {
        "active": True, "from": conv_from, "to": conv_to,
        "factor": factor, "offset": offset,
        "uut_unit": uut_unit, "std_unit": std_unit, "valid": valid,
    }


def _compute_one(data):
    blockers = []
    warnings = []
    uut = data.get("uut", {}) or {}
    standards = data.get("standards", []) or []
    points_in = data.get("points", []) or []
    components_in = data.get("components", []) or []
    conformity_in = data.get("conformity", {}) or {}
    conversion_in = data.get("conversion", {}) or {}
    result_mode = data.get("result_mode") or "deviation"
    options = data.get("options", {}) or {}
    skip_blocked = bool(options.get("skip_blocked_points"))
    try:
        coverage_factor_mode = normalize_coverage_factor_mode(
            data.get("coverage_factor_mode")
        )
    except ValueError as exc:
        blockers.append(str(exc))
        coverage_factor_mode = "2"

    if result_mode not in ("deviation", "correction"):
        raise ValueError("result_mode must be 'deviation' or 'correction'")
    if not points_in:
        blockers.append("No calibration points supplied.")
    if not components_in:
        blockers.append("No uncertainty components supplied.")
    if not standards:
        blockers.append("No standard supplied.")

    has_conversion = bool(conversion_in)
    conv_info = parse_conversion(conversion_in, data.get("unit"), blockers)
    conv_from = conv_info["from"]
    conv_to = conv_info["to"]
    factor = conv_info["factor"]
    offset = conv_info["offset"]
    uut_unit = conv_info["uut_unit"]
    std_unit = conv_info["std_unit"]

    gate_blockers, gate_warnings = standard_gate_blockers(data)
    blockers.extend(gate_blockers)
    warnings.extend(gate_warnings)
    for std in standards:
        asset = std.get("asset_id")
        std_unit_value = std.get("unit")
        if std_unit_value:
            if has_conversion and conv_from and not terms.units_same(std_unit_value, conv_from):
                blockers.append(
                    f"Standard {asset} unit {std_unit_value!r} does not "
                    f"match conversion.from {conv_from!r}."
                )
            elif not has_conversion and not terms.units_same(std_unit_value, uut_unit):
                blockers.append(
                    f"Standard {asset} reads in {std_unit_value!r} but "
                    f"UUT unit is {uut_unit!r}; define conversion (from, to, factor)."
                )

    raw_uut_res = uut.get("resolution")
    uut_res = None
    if raw_uut_res not in (None, ""):
        if isinstance(raw_uut_res, str) and "%" in raw_uut_res:
            blockers.append(
                f"uut.resolution {raw_uut_res!r} is a percentage, not a numeric "
                f"resolution in {uut_unit}; ask the user for the resolution."
            )
        else:
            try:
                uut_res = as_float(raw_uut_res, "uut.resolution")
            except ValueError as exc:
                blockers.append(
                    f"{exc}; ask the user for the numeric resolution in {uut_unit}."
                )
                uut_res = None
            if uut_res is not None and uut_res <= 0:
                blockers.append(f"uut.resolution must be positive, got {uut_res:g}.")
                uut_res = None
    uut_dec = decimals_from_resolution(uut_res)

    correction_standards = [
        std for std in standards
        if std.get("role", "standard") == "standard"
    ]
    try:
        base_correction_method = normalize_correction_method(
            data.get("correction_method")
        )
    except ValueError as exc:
        blockers.append(str(exc))
        base_correction_method = "linear"
    std_correction_methods = {}
    for std in correction_standards:
        raw_method = std.get("correction_method") or base_correction_method
        key = str(std.get("asset_id"))
        try:
            std_correction_methods[key] = normalize_correction_method(raw_method)
        except ValueError as exc:
            blockers.append(f"Standard {std.get('asset_id')}: {exc}")
            std_correction_methods[key] = base_correction_method
    std_decimals = []
    for std in correction_standards:
        raw_std_res = std.get("resolution")
        if raw_std_res in (None, ""):
            continue
        try:
            std_res = as_float(raw_std_res, "standard.resolution")
        except ValueError as exc:
            blockers.append(f"Standard {std.get('asset_id')}: {exc}")
            continue
        dec = decimals_from_resolution(std_res * factor)
        if dec is not None:
            std_decimals.append(dec)
    std_dec = max(std_decimals) if std_decimals else None
    if uut_dec is None and std_dec is None:
        result_dec = 2
    elif uut_dec is None:
        result_dec = std_dec
    elif std_dec is None:
        result_dec = uut_dec
    else:
        result_dec = max(uut_dec, std_dec)

    conformity_plan = parse_conformity(conformity_in, blockers)
    conformity_enabled = conformity_plan["enabled"]
    conformity_mode = conformity_plan["mode"]
    conformity_valid = conformity_plan["valid"]
    tolerance_basis = conformity_plan["basis"]

    if not correction_standards:
        blockers.append("No standard with role 'standard' supplied.")

    if has_conversion and data.get("cmc"):
        warnings.append(
            "CMC not applied: unit conversion is active, so the CMC scope "
            "defined in the original unit does not cover this calibration."
        )

    valid_setpoints = []
    for point in points_in:
        try:
            value = as_float(point.get("setpoint"), "point.setpoint")
        except ValueError:
            value = None
        if value is not None:
            valid_setpoints.append(value)
    std_range_default = ((max(valid_setpoints) - offset) / factor) if valid_setpoints else None

    results = []
    for idx, point in enumerate(points_in, start=1):
        try:
            sp = as_float(point.get("setpoint"), "point.setpoint")
            uut_readings = [as_float(x, "point.uut") for x in point.get("uut", [])]
            std_readings = [as_float(x, "point.std") for x in point.get("std", [])]
        except ValueError as exc:
            blockers.append(f"Point {idx}: {exc}")
            continue
        uut_readings = [x for x in uut_readings if x is not None]
        std_readings = [x for x in std_readings if x is not None]
        if sp is None:
            blockers.append(f"Point {idx}: setpoint missing.")
            continue
        if not uut_readings:
            blockers.append(f"Point {idx} ({sp:g}): UUT readings missing.")
            continue
        if not std_readings:
            blockers.append(f"Point {idx} ({sp:g}): standard readings missing.")
            continue

        std_mean_raw = mean(std_readings)
        corrections = []
        point_blocked = False
        for std in correction_standards:
            asset = std.get("asset_id")
            method = std_correction_methods.get(str(asset), base_correction_method)
            corr, status, detail = correction_lookup(
                std.get("corrections", []), std_mean_raw, method
            )
            if status == "OUT_OF_RANGE":
                msg = (
                    f"Point {idx} ({sp:g}): standard {asset} "
                    f"{detail}; extrapolation is not allowed."
                )
                if skip_blocked:
                    warnings.append(msg + " Point skipped.")
                    point_blocked = True
                    break
                blockers.append(msg)
                point_blocked = True
                break
            if status == "NO_DATA":
                blockers.append(
                    f"Point {idx}: standard {asset} has no correction data."
                )
                point_blocked = True
                break
            corrections.append({
                "asset_id": asset,
                "value": corr,
                "value_uut": corr * factor,
                "method": method,
                "status": status,
                "detail": detail,
            })
        if point_blocked:
            continue

        total_corr_raw = sum(item["value"] for item in corrections)
        corrected_std_raw = std_mean_raw + total_corr_raw
        std_readings_uut = [x * factor + offset for x in std_readings]
        std_mean = std_mean_raw * factor + offset
        total_corr = total_corr_raw * factor
        corrected_std = corrected_std_raw * factor + offset
        uut_mean = mean(uut_readings)
        deviation = uut_mean - corrected_std
        correction = -deviation
        result_value = deviation if result_mode == "deviation" else correction

        resolved = []
        try:
            for comp in components_in:
                item = resolve_component(comp, {
                    "setpoint": sp,
                    "uut_readings": uut_readings,
                    "std_readings_raw": std_readings,
                    "std_mean": std_mean_raw,
                    "std_range": std_range_default,
                    "uut_resolution": uut_res,
                }, standards, factor=factor, std_unit=std_unit,
                   conversion_active=has_conversion)
                resolved.append(item)
        except ValueError as exc:
            blockers.append(f"Point {idx} ({sp:g}): {exc}")
            continue

        point_tolerance = None
        point_tolerance_error = None
        tolerance_not_applicable = False
        tolerance_expr = None
        if point.get("tolerance") not in (None, ""):
            override = point.get("tolerance")
            tolerance_expr = override
            override_bases = explicit_tolerance_bases(override)
            if override_bases - {tolerance_basis}:
                point_tolerance_error = (
                    "point.tolerance must keep the section tolerance percent "
                    f"basis {tolerance_basis!r}"
                )
            else:
                try:
                    point_tolerance = eval_tolerance_value(
                        override, sp, corrected_std, uut_mean
                    )
                except FormulaError as exc:
                    point_tolerance_error = str(exc)
        elif conformity_enabled and conformity_valid:
            tolerance_expr = conformity_plan["tolerance"]
            try:
                point_tolerance = eval_tolerance_value(
                    conformity_plan["tolerance"], sp, corrected_std, uut_mean
                )
            except FormulaError as exc:
                blockers.append(
                    f"Point {idx} ({sp:g}): conformity.tolerance cannot be "
                    f"evaluated: {exc}"
                )
                continue
        if point_tolerance_error:
            blockers.append(f"Point {idx} ({sp:g}): {point_tolerance_error}")
            continue
        if point_tolerance is not None and point_tolerance < 0:
            blockers.append(f"Point {idx} ({sp:g}): tolerance must not be negative.")
            continue
        if point_tolerance is not None and explicit_tolerance_bases(tolerance_expr):
            tol_ref = basis_reference(tolerance_basis, sp, corrected_std, uut_mean)
            if tol_ref is None or abs(tol_ref) < 1e-15:
                point_tolerance = None
                tolerance_not_applicable = True

        guard = 0.0
        if conformity_mode == "guardband" and conformity_plan["guard"] not in (None, ""):
            try:
                guard = eval_tolerance_value(
                    conformity_plan["guard"], sp, corrected_std, uut_mean
                )
            except FormulaError as exc:
                blockers.append(
                    f"Point {idx} ({sp:g}): conformity.guard cannot be "
                    f"evaluated: {exc}"
                )
                continue
            if guard < 0:
                blockers.append(f"Point {idx} ({sp:g}): guard band must not be negative.")
                continue

        uc, nu_eff, k = combine(resolved, coverage_factor_mode)
        U_computed = k * uc
        cmc = None if has_conversion else pick_cmc(data.get("cmc", []), sp)
        U_report = U_computed
        cmc_applied = False
        if cmc is not None and U_computed < cmc:
            U_report = cmc
            cmc_applied = True

        status = "NOT_EVALUATED"
        if conformity_enabled and conformity_valid and point_tolerance is not None:
            status = conformity_status(
                deviation, point_tolerance, conformity_mode, guard, U_report
            )

        ref_val = abs(basis_reference(tolerance_basis, sp, corrected_std, uut_mean))
        error_percent = percent_of(abs(deviation), ref_val)

        results.append({
            "index": idx,
            "setpoint": sp,
            "uut_readings": uut_readings,
            "std_readings": std_readings_uut,
            "std_readings_raw": std_readings,
            "uut_mean": uut_mean,
            "std_mean": std_mean,
            "std_mean_raw": std_mean_raw,
            "corrections": corrections,
            "std_correction": total_corr,
            "std_correction_raw": total_corr_raw,
            "std_corrected": corrected_std,
            "std_corrected_raw": corrected_std_raw,
            "deviation": deviation,
            "correction": correction,
            "result_value": result_value,
            "error_percent": error_percent,
            "error_percent_basis": tolerance_basis,
            "components": resolved,
            "uc": uc,
            "nu_eff": nu_eff,
            "k": k,
            "U_computed": U_computed,
            "U_computed_2sf": round_sig(U_computed, 2),
            "cmc": cmc,
            "cmc_applied": cmc_applied,
            "in_scope": cmc is not None,
            "U_report": U_report,
            "U_report_2sf": round_sig(U_report, 2),
            "tolerance": point_tolerance,
            "tolerance_not_applicable": tolerance_not_applicable,
            "coverage_factor_mode": coverage_factor_mode,
            "status": status,
            "decimals": {
                "uut": uut_dec,
                "std": std_dec,
                "result": result_dec,
            },
        })

    if conformity_enabled and results:
        evaluated = [p for p in results if p.get("tolerance") is not None]
        statuses = [p["status"] for p in evaluated]
        if not statuses:
            overall = "NOT_EVALUATED"
        elif "FAIL" in statuses:
            overall = "FAIL"
        elif "INDETERMINATE" in statuses:
            overall = "INDETERMINATE"
        elif all(s == "PASS" for s in statuses):
            overall = "PASS"
        else:
            overall = "NOT_EVALUATED"
    else:
        overall = "NO_CONFORMITY"

    env_in = data.get("environment", {}) or {}
    for key, raw in env_in.items():
        if env_is_missing(raw):
            continue
        if raw and raw.get("readings"):
            if raw.get("resolution") in (None, ""):
                blockers.append(f"Environment {key}: resolution missing.")
            if raw.get("cert_u") in (None, ""):
                blockers.append(f"Environment {key}: certificate U missing.")
    env = {}
    for key in ("temperature", "humidity"):
        block = env_block(env_in.get(key), key)
        if block:
            env[key] = block

    return {
        "ok": not blockers,
        "blockers": blockers,
        "warnings": warnings,
        "uut": uut_summary(uut, uut_res, uut_dec, uut_unit),
        "standards": standards_summary(standards),
        "conversion": {
            "from": conv_from,
            "to": conv_to,
            "factor": factor,
            "offset": offset,
        } if has_conversion else None,
        "points": results,
        "overall": overall,
        "conformity": {
            "enabled": conformity_enabled,
            "mode": conformity_mode,
            "tolerance": conformity_plan["tolerance"],
            "guard": conformity_plan["guard"],
            "rule_text": conformity_plan["rule_text"],
            "basis": tolerance_basis,
        },
        "result_mode": result_mode,
        "coverage_factor_mode": coverage_factor_mode,
        "correction_method": base_correction_method,
        "std_unit": std_unit,
        "environment": env,
        "options": options,
    }


def _aggregate_overall(section_results):
    statuses = [
        result.get("overall")
        for result in section_results
        if (result.get("conformity") or {}).get("enabled")
    ]
    if not statuses:
        return "NO_CONFORMITY"
    if "FAIL" in statuses:
        return "FAIL"
    if "INDETERMINATE" in statuses:
        return "INDETERMINATE"
    if any(status == "PASS" for status in statuses) and all(
        status in ("PASS", "NOT_EVALUATED") for status in statuses
    ):
        return "PASS"
    if all(status == "PASS" for status in statuses):
        return "PASS"
    return "NOT_EVALUATED"


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROFILES_DIR = os.path.join(ROOT, "user", "profiles")
SUPPORTED_PROFILE_SCHEMA = 1
PROFILE_LOCK_FILE = "profile.lock.json"
RELEASE_LOCK_FILE = "release.lock.json"
CORE_RUNTIME_FILES = (
    "VERSION",
    "terms/core.json",
    "scripts/terms.py",
    "scripts/engine.py",
    "scripts/compute.py",
    "scripts/render.py",
    "scripts/calc.py",
    "scripts/preflight.py",
    "scripts/txt_input.py",
    "scripts/run.py",
    "scripts/template.py",
    "scripts/template_registry.py",
)


def software_version():
    """Return skill version and git commit when available."""
    version = "unknown"
    version_path = os.path.join(ROOT, "VERSION")
    if os.path.isfile(version_path):
        with open(version_path, encoding="utf-8") as handle:
            version = handle.read().strip() or "unknown"
    commit = None
    if os.path.isdir(os.path.join(ROOT, ".git")):
        try:
            result = subprocess.run(
                ["git", "-C", ROOT, "rev-parse", "--short", "HEAD"],
                capture_output=True, text=True, encoding="utf-8",
                errors="replace", timeout=5,
            )
            if result.returncode == 0:
                commit = result.stdout.strip() or None
                if commit:
                    status = subprocess.run(
                        ["git", "-C", ROOT, "status", "--porcelain"],
                        capture_output=True, text=True, encoding="utf-8",
                        errors="replace", timeout=5,
                    )
                    if status.returncode == 0 and status.stdout.strip():
                        commit += "-dirty"
        except (OSError, subprocess.SubprocessError):
            commit = None
    return {"name": "calibration-report-skill", "version": version, "commit": commit}


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def profile_runtime_files(folder):
    """Files whose change must invalidate a profile lock."""
    files = []
    for name in ("profile.json", "hooks.py", "components.json"):
        path = os.path.join(folder, name)
        if os.path.isfile(path):
            files.append(name)
    templates = os.path.join(folder, "templates")
    if os.path.isdir(templates):
        for current, dirs, names in os.walk(templates):
            dirs.sort()
            for name in sorted(names):
                full = os.path.join(current, name)
                rel = os.path.relpath(full, folder).replace("\\", "/")
                files.append(rel)
    return files


def verify_profile_lock(folder, manifest):
    """Return (locked, metadata_or_error)."""
    lock_path = os.path.join(folder, PROFILE_LOCK_FILE)
    if not os.path.isfile(lock_path):
        return False, "profile is not locked (missing profile.lock.json)"
    with open(lock_path, encoding="utf-8-sig") as handle:
        lock = json.load(handle)
    for field in ("name", "version", "result_schema_version"):
        if lock.get(field) != manifest.get(field):
            return False, f"lock {field} mismatch ({lock.get(field)!r} != {manifest.get(field)!r})"
    files = lock.get("files") or {}
    expected = set(profile_runtime_files(folder))
    if set(files) != expected:
        return False, (
            "lock file list does not match profile files; re-run profile_check "
            "and profile_lock after review"
        )
    for rel, digest in files.items():
        full = os.path.join(folder, rel)
        if not os.path.isfile(full) or sha256_file(full) != digest:
            return False, f"locked file changed: {rel}"
    return True, {
        "lock_sha256": sha256_file(lock_path),
        "approved_by": lock.get("approved_by"),
        "approved_at": lock.get("approved_at"),
        "version": lock.get("version"),
    }


def verify_release_lock():
    """Verify release.lock.json for the core software (general engine)."""
    lock_path = os.path.join(ROOT, RELEASE_LOCK_FILE)
    if os.environ.get("KALIBRASI_DEV") == "1":
        return True, {"dev": True, "locked": False}
    if not os.path.isfile(lock_path):
        return False, (
            "core software is not locked (missing release.lock.json). "
            "After tests and human review run "
            "`python scripts/release_lock.py --approver \"<name>\"`. "
            "For development only, set KALIBRASI_DEV=1."
        )
    with open(lock_path, encoding="utf-8-sig") as handle:
        lock = json.load(handle)
    version = "unknown"
    version_path = os.path.join(ROOT, "VERSION")
    if os.path.isfile(version_path):
        with open(version_path, encoding="utf-8") as handle:
            version = handle.read().strip() or "unknown"
    if lock.get("version") != version:
        return False, (
            f"release.lock.json version {lock.get('version')!r} does not match "
            f"VERSION {version!r}; re-run release_lock.py after review"
        )
    files = lock.get("files") or {}
    if set(files) != set(CORE_RUNTIME_FILES):
        return False, (
            "release.lock.json file list does not match core runtime files; "
            "re-run release_lock.py after review"
        )
    for rel, digest in files.items():
        full = os.path.join(ROOT, rel)
        if not os.path.isfile(full) or sha256_file(full) != digest:
            return False, f"core runtime file changed: {rel}"
    return True, {
        "locked": True,
        "version": lock.get("version"),
        "sha256": sha256_file(lock_path),
        "approved_by": lock.get("approved_by"),
        "approved_at": lock.get("approved_at"),
        "note": lock.get("note", ""),
    }


def require_release_lock():
    ok, info = verify_release_lock()
    if not ok:
        raise SystemExit(
            "Software release is not approved for production: " + str(info)
        )
    return info


def _merge_defaults(target, defaults):
    """Fill missing keys in ``target`` from ``defaults``; explicit input wins."""
    for key, value in defaults.items():
        if key not in target or target[key] is None:
            target[key] = copy.deepcopy(value)
        elif isinstance(value, dict) and isinstance(target.get(key), dict):
            _merge_defaults(target[key], value)


def load_profile(name):
    """Load user/profiles/<name>/profile.json and its optional hooks.py."""
    if not name or name == "general":
        return None, None, None
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", str(name)):
        raise SystemExit(f"Invalid profile name {name!r}.")
    folder = os.path.join(PROFILES_DIR, str(name))
    manifest_path = os.path.join(folder, "profile.json")
    if not os.path.isfile(manifest_path):
        raise SystemExit(
            f"Profile {name!r} not found. Expected {manifest_path}."
        )
    with open(manifest_path, encoding="utf-8-sig") as handle:
        manifest = json.load(handle)
    for field in ("name", "version", "result_schema_version"):
        if field not in manifest:
            raise SystemExit(
                f"Profile {name!r}: manifest missing required field {field!r}."
            )
    if manifest["name"] != str(name):
        raise SystemExit(
            f"Profile {name!r}: manifest name is {manifest['name']!r}."
        )
    if manifest["result_schema_version"] != SUPPORTED_PROFILE_SCHEMA:
        raise SystemExit(
            f"Profile {name!r}: result_schema_version "
            f"{manifest['result_schema_version']!r} is not supported "
            f"(core supports {SUPPORTED_PROFILE_SCHEMA})."
        )
    locked, lock_info = verify_profile_lock(folder, manifest)
    if not locked and os.environ.get("KALIBRASI_PROFILE_DEV") != "1":
        raise SystemExit(
            f"Profile {name!r} is not approved for production: {lock_info}. "
            "After profile_check passes and a human verifies it, run "
            "`python scripts/profile_lock.py "
            f"{name} --approver \"<name>\"`. For development only, set "
            "KALIBRASI_PROFILE_DEV=1."
        )
    manifest["_locked"] = locked
    manifest["_lock_info"] = (
        lock_info if locked else {"lock_error": lock_info}
    )
    hooks = None
    hooks_spec = manifest.get("hooks") or {}
    hook_file = hooks_spec.get("file") if isinstance(hooks_spec, dict) else None
    if hook_file:
        hook_path = os.path.join(folder, hook_file)
        if not os.path.isfile(hook_path):
            raise SystemExit(
                f"Profile {name!r}: hooks file not found: {hook_path}."
            )
        spec = importlib.util.spec_from_file_location(
            "kalibrasi_profile_" + str(name).replace("-", "_"), hook_path
        )
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        hooks = module
    return manifest, hooks, folder


def profile_api():
    """Pure helpers exposed to profile hooks. No I/O, no uncertainty engine."""
    return {
        "as_float": as_float,
        "round_sig": round_sig,
        "fmt_num": fmt_num,
        "mean": mean,
        "sample_sd": sample_sd,
        "percent_of": percent_of,
        "normalize_correction_method": normalize_correction_method,
        "correction_lookup": correction_lookup,
        "find_standard": find_standard,
        "decimals_from_resolution": decimals_from_resolution,
    }


def blocked_profile_result(name, blockers, data):
    return {
        "ok": False,
        "profile": name,
        "blockers": [str(item) for item in blockers],
        "warnings": [],
        "sections": [],
        "points": [],
        "overall": "NO_CONFORMITY",
        "options": data.get("options", {}) or {},
        "environment": {},
    }


def _profile_component_factor(data):
    conversion = data.get("conversion") or {}
    if conversion:
        factor = as_float(conversion.get("factor"), "conversion.factor")
        if factor is not None and factor > 0:
            return float(factor), conversion
    return 1.0, None


def _complete_profile_result(manifest, data, draft, pre_warnings):
    profile_txt = dict(data.get("profile_txt") or {})
    profile_keys = dict(profile_txt.get("keys") or {})
    for key in ((manifest.get("terms") or {}).get("keys") or {}):
        if key in data and key not in profile_keys:
            profile_keys[key] = data.get(key)
    if profile_keys:
        profile_txt["keys"] = profile_keys
    if isinstance(draft.get("sections"), list) and draft["sections"]:
        sections = [dict(item) for item in draft["sections"]]
        extra_top = {k: v for k, v in draft.items() if k != "sections"}
    else:
        sections = [dict(draft)]
        extra_top = {}

    factor, conversion_in = _profile_component_factor(data)
    uut = data.get("uut") or {}
    standards = data.get("standards") or []
    components_in = data.get("components") or []
    registry = terms.load_registry()
    default_basis = registry["expression"].get("percent_default_basis", "standard")
    conformity_in = data.get("conformity") or {}
    tolerance_basis = default_basis
    if conformity_in.get("enabled"):
        bases = explicit_tolerance_bases(conformity_in.get("tolerance"))
        if len(bases) == 1:
            tolerance_basis = next(iter(bases))

    env_in = data.get("environment") or {}
    env = {}
    for key in ("temperature", "humidity"):
        block = env_block(env_in.get(key), key)
        if block:
            env[key] = block

    for s_index, section in enumerate(sections, start=1):
        section_blockers = list(section.get("blockers") or [])
        section_warnings = list(section.get("warnings") or [])
        points = list(section.get("points") or [])
        valid_setpoints = []
        for candidate in points:
            try:
                value = as_float(candidate.get("setpoint"), "point.setpoint")
            except ValueError:
                value = None
            if value is not None:
                valid_setpoints.append(value)
        try:
            coverage_factor_mode = normalize_coverage_factor_mode(
                section.get("coverage_factor_mode", data.get("coverage_factor_mode"))
            )
        except ValueError as exc:
            section_blockers.append(str(exc))
            coverage_factor_mode = "2"
        section["coverage_factor_mode"] = coverage_factor_mode
        for idx, point in enumerate(points, start=1):
            sp = point.get("setpoint")
            point.setdefault("index", idx)
            try:
                sp_num = as_float(sp, "point.setpoint")
            except ValueError:
                sp_num = None
            context = {
                "setpoint": sp_num if sp_num is not None else sp,
                "uut_readings": point.get("uut_readings") or [],
                "std_readings_raw": point.get("std_readings_raw") or point.get("std_readings") or [],
                "std_mean": point.get("std_mean_raw", point.get("std_mean")),
                "std_range": point.get("std_range"),
                "uut_resolution": point.get("uut_resolution", uut.get("resolution")),
            }
            if context.get("std_range") is None and valid_setpoints:
                context["std_range"] = max(valid_setpoints) / factor
            raw_components = point.get("components") if "components" in point else components_in
            if not raw_components:
                section_blockers.append(
                    f"Point {idx}: uncertainty components missing; supply components[] "
                    "from the user's document."
                )
                continue
            resolved = []
            failed = False
            for comp in raw_components:
                try:
                    resolved.append(resolve_component(
                        comp, context, standards, factor=factor, std_unit="",
                        conversion_active=bool(conversion_in)
                    ))
                except ValueError as exc:
                    section_blockers.append(
                        f"Point {idx} ({sp_num if sp_num is None else format(sp_num, 'g')}): {exc}"
                    )
                    failed = True
                    break
            if failed:
                continue
            uc, nu_eff, k = combine(resolved, coverage_factor_mode)
            U_computed = k * uc
            cmc = None
            if not conversion_in:
                cmc_ranges = (
                    section.get("cmc")
                    if section.get("cmc") is not None
                    else data.get("cmc", [])
                )
                cmc = pick_cmc(cmc_ranges, sp_num)
            U_report = U_computed
            cmc_applied = False
            if cmc is not None and U_computed < cmc:
                U_report = cmc
                cmc_applied = True
            deviation = point.get("deviation")
            std_corrected = point.get("std_corrected", point.get("std_corrected_raw"))
            uut_mean = point.get("uut_mean")
            ref_val = abs(basis_reference(tolerance_basis, sp_num, std_corrected, uut_mean))
            error_percent = (
                percent_of(abs(deviation), ref_val) if deviation is not None else None
            )
            point.update({
                "components": resolved,
                "uc": uc,
                "nu_eff": nu_eff,
                "k": k,
                "U_computed": U_computed,
                "U_computed_2sf": round_sig(U_computed, 2),
                "cmc": cmc,
                "cmc_applied": cmc_applied,
                "in_scope": cmc is not None,
                "U_report": U_report,
                "U_report_2sf": round_sig(U_report, 2),
                "error_percent": error_percent,
                "error_percent_basis": tolerance_basis,
                "tolerance": point.get("tolerance"),
                "coverage_factor_mode": coverage_factor_mode,
                "status": point.get("status", "NOT_EVALUATED"),
            })
        section["points"] = points
        section.setdefault("id", f"section-{s_index}")
        section.setdefault("label", data.get("quantity") or manifest.get("name"))
        section.setdefault("quantity", data.get("quantity") or manifest.get("name"))
        unit = section.get("unit") or data.get("unit") or ""
        section["unit"] = unit
        section.setdefault("std_unit", section.get("std_unit") or unit)
        uut_res = uut.get("resolution")
        uut_dec = decimals_from_resolution(uut_res)
        if not section.get("uut"):
            section["uut"] = uut_summary(uut, uut_res, uut_dec, unit)
        if not section.get("standards"):
            section["standards"] = standards_summary(standards)
        if section.get("conversion") is None:
            if conversion_in:
                section["conversion"] = {
                    "from": conversion_in.get("from"),
                    "to": conversion_in.get("to"),
                    "factor": factor,
                    "offset": as_float(conversion_in.get("offset"), "conversion.offset") or 0.0,
                }
            else:
                section["conversion"] = None
        section.setdefault("correction_method", data.get("correction_method"))
        section.setdefault("result_mode", data.get("result_mode") or "deviation")
        section["environment"] = section.get("environment") or env
        section.setdefault("overall", "NO_CONFORMITY")
        section.setdefault("conformity", {
            "enabled": False, "mode": "simple", "tolerance": None,
            "guard": None, "rule_text": "", "basis": tolerance_basis,
        })
        section["blockers"] = section_blockers
        section["warnings"] = section_warnings
        section["ok"] = not section_blockers

    all_points = [point for section in sections for point in section.get("points", [])]
    total_points = len(all_points)
    in_scope_points = sum(1 for point in all_points if point.get("in_scope"))
    scope_ratio = in_scope_points / total_points if total_points else 0.0
    accred = (data.get("lab") or {}).get("accreditation")
    if not isinstance(accred, dict):
        accred = {}
    logo_file = str(
        data.get("iso17025_logo_file")
        or accred.get("logo_file")
        or ""
    )
    accreditation = {
        "logo_file": logo_file,
        "total_points": total_points,
        "in_scope_points": in_scope_points,
        "out_of_scope_points": total_points - in_scope_points,
        "ratio": scope_ratio,
        "threshold": 0.5,
        "show_logo": total_points > 0 and scope_ratio > 0.5,
    }
    for section in sections:
        section["accreditation"] = accreditation

    multiple = len(sections) > 1

    def flatten(key):
        items = []
        for section in sections:
            prefix = f"[{section.get('label')}] " if multiple else ""
            items.extend(prefix + str(item) for item in section.get(key, []))
        return list(dict.fromkeys(items))

    blockers = flatten("blockers")
    warnings = list(pre_warnings) + flatten("warnings")
    ok = all(section.get("ok") for section in sections) and bool(sections)
    top = {
        "ok": ok,
        "profile": manifest["name"],
        "blockers": blockers,
        "warnings": warnings,
        "accreditation": accreditation,
        "sections": sections,
        "environment": sections[0].get("environment", {}) if sections else {},
        "options": data.get("options", {}) or {},
        "lab": data.get("lab") or {},
        "profile_txt": profile_txt,
        "presentation": data.get("presentation") or "default",
    }
    for key, value in extra_top.items():
        if key not in top:
            top[key] = value
    if not multiple and sections:
        first = sections[0]
        for key, value in first.items():
            if key not in ("blockers", "warnings"):
                top[key] = value
        top["ok"] = ok
        top["blockers"] = blockers
        top["warnings"] = warnings
        return top

    standards_map = {}
    for section in sections:
        for std in section.get("standards", []) or []:
            standards_map[str(std.get("asset_id"))] = std
    resolutions = {section.get("uut", {}).get("resolution") for section in sections}
    units = {section.get("uut", {}).get("unit") for section in sections}
    merged_uut = dict(uut)
    merged_uut.update({
        "resolution": resolutions.pop() if len(resolutions) == 1 else None,
        "decimals": None,
        "unit": units.pop() if len(units) == 1 else None,
    })
    top.update({
        "uut": merged_uut,
        "standards": list(standards_map.values()),
        "points": [],
        "overall": sections[0].get("overall") if sections else "NO_CONFORMITY",
        "conformity": sections[0].get("conformity") if sections else None,
        "result_mode": sections[0].get("result_mode") if sections else None,
        "conversion": None,
        "quantity": ", ".join(dict.fromkeys(
            section.get("quantity") or section.get("label") or ""
            for section in sections
        )),
    })
    return top



_PROFILE_SENSITIVE_SECTION_FIELDS = (
    "unit",
    "quantity",
    "std_unit",
    "conversion",
    "correction_method",
    "result_mode",
    "input_type",
    "components",
    "cmc",
    "conformity",
    "standards",
)


def _composed_section_view(data, common, section, raw_section, profile_name):
    view = section_view(common, section)
    report_profile = data.get("profile") or "general"
    if profile_name != report_profile:
        explicit = set((raw_section or {}).keys())
        for key in _PROFILE_SENSITIVE_SECTION_FIELDS:
            if key not in explicit:
                view.pop(key, None)
        view["uut"] = dict(common.get("uut", {}) or {})
        if section.get("resolution") is not None:
            view["uut"]["resolution"] = section["resolution"]
        if section.get("range") is not None:
            view["uut"]["range"] = section["range"]
    view["profile"] = profile_name
    if profile_name != "general":
        profile_txt = dict(section.get("profile_txt") or {})
        if not profile_txt and profile_name == report_profile:
            profile_txt = dict(common.get("profile_txt") or {})
        view["profile_txt"] = profile_txt
    return view


def compute_composed(data, common, sections):
    """Compute a report whose sections use different profile engines."""
    report_profile = data.get("profile") or "general"
    raw_sections = data.get("sections")
    if not isinstance(raw_sections, list):
        raw_sections = [data]
    profile_cache = {}
    section_results = []

    for index, section in enumerate(sections):
        raw_section = raw_sections[index] if index < len(raw_sections) else section
        profile_name = section.get("profile") or report_profile
        view = _composed_section_view(
            data, common, section, raw_section, profile_name
        )
        gate_blockers, gate_warnings = standard_gate_blockers(view)

        if profile_name == "general":
            result = _compute_one(view)
            if gate_blockers:
                result["blockers"] = list(gate_blockers) + list(result.get("blockers") or [])
                result["warnings"] = list(gate_warnings) + list(result.get("warnings") or [])
                result["ok"] = False
            result["id"] = section["id"]
            result["label"] = section["label"]
            result["quantity"] = view.get("quantity") or section["label"]
            result["unit"] = view.get("unit") or ""
            result["std_unit"] = result.get("std_unit") or ""
            result["profile"] = "general"
            result.setdefault("profile_tokens", {})
            result.setdefault("profile_row_groups", {})
            section_results.append(result)
            continue

        if profile_name not in profile_cache:
            profile_cache[profile_name] = load_profile(profile_name)
        manifest, hooks, _folder = profile_cache[profile_name]
        _merge_defaults(view, manifest.get("defaults") or {})
        pre_blockers = list(gate_blockers)
        pre_warnings = list(gate_warnings)
        if hooks is not None and hasattr(hooks, "validate"):
            pre_blockers.extend(hooks.validate(view, manifest) or [])
        if pre_blockers or hooks is None or not hasattr(hooks, "compute"):
            message = pre_blockers or [
                f"Profile {profile_name!r}: hooks.compute is required."
            ]
            result = {
                "ok": False,
                "blockers": list(message),
                "warnings": pre_warnings,
                "id": section["id"],
                "label": section.get("label") or profile_name,
                "quantity": view.get("quantity") or profile_name,
                "unit": view.get("unit") or "",
                "std_unit": view.get("unit") or "",
                "profile": profile_name,
                "points": [],
                "standards": standards_summary(view.get("standards") or []),
                "uut": uut_summary(
                    view.get("uut") or {},
                    (view.get("uut") or {}).get("resolution"),
                    None,
                    view.get("unit") or "",
                ),
                "conformity": section.get("conformity") or {"enabled": False},
                "result_mode": view.get("result_mode") or "deviation",
                "profile_tokens": {},
                "profile_row_groups": {},
            }
            section_results.append(result)
            continue

        draft = hooks.compute(view, profile_api(), manifest)
        completed = _complete_profile_result(
            manifest, view, draft, pre_warnings
        )
        if hasattr(hooks, "present"):
            extra = hooks.present(completed, manifest)
            if isinstance(extra, dict):
                for key in ("profile_tokens", "profile_row_groups", "presentation"):
                    if key in extra:
                        completed[key] = extra[key]
        nested = completed.get("sections") or [completed]
        result = dict(nested[0])
        result["profile"] = profile_name
        result["id"] = section["id"]
        result["label"] = result.get("label") or section.get("label") or profile_name
        result["quantity"] = result.get("quantity") or view.get("quantity") or profile_name
        result["unit"] = result.get("unit") or view.get("unit") or ""
        result["std_unit"] = result.get("std_unit") or result["unit"]
        result.setdefault("standards", standards_summary(view.get("standards") or []))
        result.setdefault("profile_tokens", {})
        result.setdefault("profile_row_groups", {})
        section_results.append(result)

    all_points = [
        point for section in section_results for point in section.get("points", [])
    ]
    total_points = len(all_points)
    in_scope_points = sum(1 for point in all_points if point.get("in_scope"))
    scope_ratio = in_scope_points / total_points if total_points else 0.0
    logo_file = str(data.get("iso17025_logo_file") or "")
    accreditation = {
        "logo_file": logo_file,
        "total_points": total_points,
        "in_scope_points": in_scope_points,
        "out_of_scope_points": total_points - in_scope_points,
        "ratio": scope_ratio,
        "threshold": 0.5,
        "show_logo": total_points > 0 and scope_ratio > 0.5,
    }
    for section in section_results:
        section["accreditation"] = accreditation

    multiple = len(section_results) > 1

    def flatten(key):
        items = []
        for section in section_results:
            prefix = f"[{section.get('label')}] " if multiple else ""
            items.extend(prefix + str(item) for item in section.get(key, []))
        return list(dict.fromkeys(items))

    blockers = flatten("blockers")
    warnings = flatten("warnings")
    ok = all(section.get("ok") for section in section_results) and bool(section_results)

    standards_map = {}
    for section in section_results:
        for std in section.get("standards", []) or []:
            standards_map[str(std.get("asset_id"))] = std
    common_uut = common.get("uut", {}) or {}
    resolutions = {section.get("uut", {}).get("resolution") for section in section_results}
    units = {section.get("uut", {}).get("unit") for section in section_results}
    merged_uut = dict(common_uut)
    merged_uut.update({
        "resolution": resolutions.pop() if len(resolutions) == 1 else None,
        "decimals": None,
        "unit": units.pop() if len(units) == 1 else None,
    })
    top = {
        "ok": ok,
        "profile": report_profile,
        "blockers": blockers,
        "warnings": warnings,
        "accreditation": accreditation,
        "sections": section_results,
        "environment": (
            section_results[0].get("environment", {}) if section_results else {}
        ),
        "options": data.get("options", {}) or {},
        "lab": data.get("lab") or {},
        "profile_txt": data.get("profile_txt") or {},
        "presentation": data.get("presentation") or "default",
        "uut": merged_uut,
        "standards": list(standards_map.values()),
        "points": [],
        "overall": _aggregate_overall(section_results),
        "conformity": section_results[0].get("conformity") if section_results else None,
        "result_mode": (
            section_results[0].get("result_mode") if section_results else None
        ),
        "conversion": None,
        "quantity": ", ".join(dict.fromkeys(
            section.get("quantity") or section.get("label") or ""
            for section in section_results
        )),
        "profile_tokens": {},
        "profile_row_groups": {},
    }
    return top


def compute(data):
    """Compute one or more sections and return one report result."""
    profile_name = data.get("profile") or "general"
    software = software_version()
    release_info = require_release_lock()
    profile_version = "built-in"
    profile_locked = True
    profile_lock_info = None

    def finalize(top):
        top["software"] = software
        top["release_lock"] = release_info
        top["profile"] = profile_name
        top["profile_version"] = profile_version
        top["profile_locked"] = profile_locked
        top["profile_lock"] = profile_lock_info
        return top

    if profile_name != "general":
        manifest, hooks, folder = load_profile(profile_name)
        profile_version = manifest.get("version")
        profile_locked = bool(manifest.get("_locked"))
        lock_info = manifest.get("_lock_info") or {}
        profile_lock_info = {
            "locked": profile_locked,
            "sha256": lock_info.get("lock_sha256"),
            "approved_by": lock_info.get("approved_by"),
            "approved_at": lock_info.get("approved_at"),
        } if profile_locked else {"locked": False, "error": lock_info.get("lock_error")}
        data = copy.deepcopy(data)
        _merge_defaults(data, manifest.get("defaults") or {})
        data["profile"] = manifest["name"]
        pre_blockers = []
        pre_warnings = []
        if hooks is not None and hasattr(hooks, "validate"):
            pre_blockers.extend(hooks.validate(data, manifest) or [])
        gate_blockers, gate_warnings = standard_gate_blockers(data)
        pre_blockers.extend(gate_blockers)
        pre_warnings.extend(gate_warnings)
        if pre_blockers:
            return finalize(blocked_profile_result(manifest["name"], pre_blockers, data))
        if hooks is None or not hasattr(hooks, "compute"):
            raise SystemExit(f"Profile {profile_name!r}: hooks.compute is required.")
        draft = hooks.compute(data, profile_api(), manifest)
        if not isinstance(draft, dict):
            raise SystemExit(
                f"Profile {profile_name!r}: hooks.compute must return a dict."
            )
        result = _complete_profile_result(manifest, data, draft, pre_warnings)
        if hooks is not None and hasattr(hooks, "present"):
            extra = hooks.present(result, manifest) or {}
            if isinstance(extra, dict):
                for key in ("profile_tokens", "profile_row_groups", "presentation"):
                    if key in extra:
                        result[key] = extra[key]
                if isinstance(result.get("sections"), list):
                    for section in result["sections"]:
                        section["profile_tokens"] = result.get("profile_tokens") or {}
                        section["profile_row_groups"] = result.get("profile_row_groups") or {}
                        if "presentation" in result:
                            section["presentation"] = result["presentation"]
        if isinstance(result.get("sections"), list):
            for section in result["sections"]:
                section.setdefault("profile", manifest["name"])
        result["profile"] = manifest["name"]
        result.setdefault("ok", not result.get("blockers"))
        return finalize(result)

    common, sections = normalize_sections(data)
    report_profile = data.get("profile") or "general"
    if any(
        (section.get("profile") or report_profile) != report_profile
        for section in sections
    ):
        return finalize(compute_composed(data, common, sections))

    section_results = []

    for section in sections:
        view = section_view(common, section)
        result = _compute_one(view)
        result["id"] = section["id"]
        result["label"] = section["label"]
        result["quantity"] = view.get("quantity") or section["label"]
        result["unit"] = view.get("unit") or ""
        result["std_unit"] = result.get("std_unit") or ""
        result["profile"] = report_profile
        section_results.append(result)

    all_points = [
        point for section in section_results for point in section.get("points", [])
    ]
    total_points = len(all_points)
    in_scope_points = sum(1 for point in all_points if point.get("in_scope"))
    scope_ratio = in_scope_points / total_points if total_points else 0.0
    logo_file = str(data.get("iso17025_logo_file") or "")
    accreditation = {
        "logo_file": logo_file,
        "total_points": total_points,
        "in_scope_points": in_scope_points,
        "out_of_scope_points": total_points - in_scope_points,
        "ratio": scope_ratio,
        "threshold": 0.5,
        "show_logo": total_points > 0 and scope_ratio > 0.5,
    }
    for section in section_results:
        section["accreditation"] = accreditation

    multiple = len(section_results) > 1

    def flatten(key):
        items = []
        for section in section_results:
            prefix = f"[{section['label']}] " if multiple else ""
            items.extend(prefix + str(item) for item in section.get(key, []))
        return list(dict.fromkeys(items))

    blockers = flatten("blockers")
    warnings = flatten("warnings")
    ok = all(section.get("ok") for section in section_results)

    top = {
        "ok": ok,
        "profile": data.get("profile", "general"),
        "blockers": blockers,
        "warnings": warnings,
        "accreditation": accreditation,
        "sections": section_results,
        "environment": (
            section_results[0].get("environment", {}) if section_results else {}
        ),
        "options": data.get("options", {}) or {},
    }

    if not multiple and section_results:
        first = section_results[0]
        for key, value in first.items():
            if key not in ("blockers", "warnings"):
                top[key] = value
        top["ok"] = ok
        top["blockers"] = blockers
        top["warnings"] = warnings
        return finalize(top)

    standards = {}
    for section in section_results:
        for std in section.get("standards", []) or []:
            standards[str(std.get("asset_id"))] = std

    common_uut = common.get("uut", {}) or {}
    resolutions = {section.get("uut", {}).get("resolution") for section in section_results}
    units = {section.get("uut", {}).get("unit") for section in section_results}
    merged_uut = dict(common_uut)
    merged_uut.update({
        "resolution": resolutions.pop() if len(resolutions) == 1 else None,
        "decimals": None,
        "unit": units.pop() if len(units) == 1 else None,
    })
    top.update({
        "uut": merged_uut,
        "standards": list(standards.values()),
        "points": [],
        "overall": _aggregate_overall(section_results),
        "conformity": None,
        "result_mode": None,
        "conversion": None,
        "quantity": ", ".join(
            dict.fromkeys(section.get("quantity") or section["label"]
                          for section in section_results)
        ),
    })
    return finalize(top)


# ---------------------------------------------------------------- main


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("input")
    parser.add_argument("-o", "--output", default=None)
    parser.add_argument("--allow-blocked", action="store_true")
    args = parser.parse_args()

    with open(args.input, encoding="utf-8-sig") as handle:
        data = json.load(handle)

    result = compute(data)
    text = json.dumps(result, indent=2, ensure_ascii=False)
    if args.output:
        with open(args.output, "w", encoding="utf-8") as handle:
            handle.write(text + "\n")
    print(text)
    if not result["ok"] and not args.allow_blocked:
        sys.exit(2)


if __name__ == "__main__":
    main()
