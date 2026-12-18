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


# ---------------------------------------------------------------- drift formula

class FormulaError(ValueError):
    pass


def eval_drift_formula(expr, rdg, rng):
    """Evaluate a drift bound formula in the standard's own unit.

    Supports numbers, + - * / ^, parentheses, postfix %, RDG and Range.
    RDG is the standard reading at the setpoint; Range is the maximum
    standard setpoint used for the calibration. A literal N% means N/100:
    0.007% = 0.00007, not 0.07.
    """
    if not isinstance(expr, str) or not expr.strip():
        raise FormulaError("empty formula")
    text = re.sub(r"\s+", "", expr)
    tokens = []
    i = 0
    while i < len(text):
        ch = text[i]
        if ch.isdigit() or ch == ".":
            match = re.match(r"(?:\d+(?:\.\d*)?|\.\d+)", text[i:])
            if not match:
                raise FormulaError(f"bad number at position {i}")
            tokens.append(("NUM", float(match.group(0))))
            i += len(match.group(0))
        elif ch.isalpha() or ch == "_":
            match = re.match(r"[A-Za-z_][A-Za-z0-9_]*", text[i:])
            tokens.append(("ID", match.group(0)))
            i += len(match.group(0))
        elif ch in "+-*/^()%":
            tokens.append(("OP", ch))
            i += 1
        else:
            raise FormulaError(f"unexpected character {ch!r}")
    if not tokens:
        raise FormulaError("empty formula")
    pos = 0

    def peek():
        return tokens[pos] if pos < len(tokens) else (None, None)

    def take():
        nonlocal pos
        token = peek()
        pos += 1
        return token

    def parse_expr():
        value = parse_term()
        while True:
            kind, token = peek()
            if kind == "OP" and token in ("+", "-"):
                take()
                rhs = parse_term()
                value = value + rhs if token == "+" else value - rhs
            else:
                return value

    def parse_term():
        value = parse_unary()
        while True:
            kind, token = peek()
            if kind == "OP" and token in ("*", "/"):
                take()
                rhs = parse_unary()
                if token == "*":
                    value *= rhs
                else:
                    if rhs == 0:
                        raise FormulaError("division by zero")
                    value /= rhs
            else:
                return value

    def parse_unary():
        kind, token = peek()
        if kind == "OP" and token in ("+", "-"):
            take()
            value = parse_unary()
            return value if token == "+" else -value
        return parse_power()

    def parse_power():
        value = parse_postfix()
        kind, token = peek()
        if kind == "OP" and token == "^":
            take()
            value = value ** parse_unary()
        return value

    def parse_postfix():
        value = parse_primary()
        while True:
            kind, token = peek()
            if kind == "OP" and token == "%":
                take()
                value /= 100.0
            else:
                return value

    def parse_primary():
        kind, token = take()
        if kind == "NUM":
            return token
        if kind == "ID":
            name = token.upper()
            if name == "RDG":
                if rdg is None:
                    raise FormulaError("RDG value is missing")
                return float(rdg)
            if name == "RANGE":
                if rng is None:
                    raise FormulaError("Range value is missing")
                return float(rng)
            raise FormulaError(
                f"unknown name {token!r}; only RDG and Range are supported"
            )
        if kind == "OP" and token == "(":
            value = parse_expr()
            close_kind, close_token = take()
            if close_kind != "OP" or close_token != ")":
                raise FormulaError("missing ')'")
            return value
        raise FormulaError("unexpected token")

    value = parse_expr()
    if pos != len(tokens):
        raise FormulaError("unexpected trailing token")
    return value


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
        corr = as_float(item.get("koreksi"), "corrections.koreksi")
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


# ---------------------------------------------------------------- components

def find_standard(standards, nomet=None):
    if nomet is not None:
        for std in standards:
            if str(std.get("nomet")) == str(nomet):
                return std
        return None
    for std in standards:
        if std.get("role", "standard") == "standard":
            return std
    return None


STANDARD_SOURCES = {
    "std_cert",
    "std_resolution",
    "std_drift",
    "std_uniformity",
    "std_stability",
    "std_repeatability",
}


def resolve_component(comp, point, standards, factor=1.0, std_unit=""):
    """Return one uncertainty component.

    Components are evaluated in their own source unit: standard-domain
    components stay in the standard unit (for example mA), UUT-domain
    components stay in the UUT unit (for example V). When conversion is active
    (factor != 1), the effective sensitivity coefficient of a standard-domain
    component becomes c_template * factor (V per mA). The product c * ui is
    therefore in the UUT unit. Never scale ui and c by the factor together.
    """
    name = comp.get("name") or comp.get("source") or "component"
    source = comp.get("source")
    value = as_float(comp.get("value"), f"{name}.value")
    divisor = as_float(comp.get("divisor"), f"{name}.divisor")
    dof = comp.get("dof")
    dof = None if dof in (None, "", "inf", "infinite") else float(dof)
    note = ""

    if source:
        std = find_standard(standards, comp.get("nomet"))
        if source == "uut_repeatability":
            readings = point["uut_readings"]
            if len(readings) < 2:
                raise ValueError(
                    f"{name}: repeatability needs at least 2 UUT readings "
                    f"at setpoint {point['setpoint']:g}"
                )
            value = sample_sd(readings) / math.sqrt(len(readings))
            dof = len(readings) - 1
            divisor = 1.0
            note = f"s/sqrt(n), n={len(readings)}"
        elif source == "std_repeatability":
            readings = point["std_readings_raw"]
            if len(readings) < 2:
                raise ValueError(
                    f"{name}: repeatability needs at least 2 standard readings "
                    f"at setpoint {point['setpoint']:g}"
                )
            value = sample_sd(readings) / math.sqrt(len(readings))
            dof = len(readings) - 1
            divisor = 1.0
            unit_note = f" {std_unit}" if std_unit else ""
            note = f"s/sqrt(n), n={len(readings)}, standard{unit_note}"
        elif source == "uut_resolution":
            res = as_float(point.get("uut_resolution"), "uut.resolusi")
            if res is None:
                raise ValueError(f"{name}: UUT resolution missing")
            value = res / 2.0
            divisor = math.sqrt(3.0)
            note = "q/2 rectangular"
        elif source == "std_cert":
            if std is None:
                raise ValueError(f"{name}: standard for certificate not found")
            cert_u = as_float(std.get("cert_U"), f"{std.get('nomet')}.cert_U")
            cert_k = as_float(std.get("cert_k"), f"{std.get('nomet')}.cert_k") or 2.0
            if cert_u is None:
                raise ValueError(f"{name}: standard certificate U missing")
            value = cert_u
            divisor = cert_k
            note = f"U/k, k={cert_k:g}"
        elif source == "std_resolution":
            if std is None:
                raise ValueError(f"{name}: standard not found")
            res = as_float(std.get("resolusi"), f"{std.get('nomet')}.resolusi")
            if res is None:
                raise ValueError(f"{name}: standard resolution missing")
            value = res / 2.0
            divisor = math.sqrt(3.0)
            note = "standard resolution q/2 rectangular"
        elif source == "std_drift":
            if std is None:
                raise ValueError(f"{name}: standard not found")
            drift_raw = std.get("drift")
            if drift_raw is None or drift_raw == "":
                raise ValueError(f"{name}: standard drift missing")
            try:
                drift = float(str(drift_raw).strip())
                note = "drift rectangular"
            except ValueError:
                rng = point.get("std_range")
                if std.get("range") not in (None, ""):
                    rng = as_float(std.get("range"), f"{std.get('nomet')}.range")
                rdg = point.get("std_mean")
                try:
                    drift = eval_drift_formula(drift_raw, rdg, rng)
                except FormulaError as exc:
                    raise ValueError(
                        f"{name}: standard drift formula {drift_raw!r} "
                        f"cannot be evaluated: {exc}; ask the user for a "
                        f"numeric drift or confirm the formula values"
                    )
                unit_note = f" {std_unit}" if std_unit else ""
                note = (
                    f"drift formula {drift_raw} = {drift:g}{unit_note} "
                    f"(RDG={rdg:g}, Range={rng:g})"
                )
            value = drift
            divisor = math.sqrt(3.0)
        elif source == "std_uniformity":
            if std is None:
                raise ValueError(f"{name}: standard not found")
            uni = as_float(std.get("uniformity"), f"{std.get('nomet')}.uniformity")
            if uni is None:
                raise ValueError(f"{name}: standard uniformity missing")
            value = uni
            divisor = math.sqrt(3.0)
            note = "uniformity rectangular"
        elif source == "std_stability":
            if std is None:
                raise ValueError(f"{name}: standard not found")
            stab = as_float(std.get("stability"), f"{std.get('nomet')}.stability")
            if stab is None:
                raise ValueError(f"{name}: standard stability missing")
            value = stab
            divisor = math.sqrt(3.0)
            note = "stability rectangular"
        elif source == "fixed":
            pass
        else:
            raise ValueError(f"{name}: unknown source {source!r}")

    if value is None:
        raise ValueError(f"{name}: value missing")

    if (comp.get("type", "").upper() == "A" and source is None
            and divisor is None):
        n = as_float(comp.get("n"), f"{name}.n")
        if n is not None and n > 1:
            ui = value / math.sqrt(n)
            dof = n - 1
            note = f"s/sqrt(n), n={n:g}"
        else:
            ui = value
            note = "Type A, value used as u"
    elif divisor is not None:
        if divisor <= 0:
            raise ValueError(f"{name}: divisor must be positive")
        ui = value / divisor
    else:
        distribution = (comp.get("distribution") or "normal").lower()
        if distribution in ("normal", "gaussian"):
            k = as_float(comp.get("k"), f"{name}.k") or 2.0
            ui = value / k
        elif distribution in ("rectangular", "uniform", "rect"):
            ui = value / math.sqrt(3.0)
        elif distribution in ("triangular", "triangle"):
            ui = value / math.sqrt(6.0)
        elif distribution in ("u-shaped", "u", "arcsine"):
            ui = value / math.sqrt(2.0)
        elif distribution in ("none", "direct"):
            ui = value
        else:
            raise ValueError(f"{name}: unknown distribution {distribution!r}")

    domain = (comp.get("domain") or "uut").lower()
    if domain not in ("uut", "std"):
        raise ValueError(f"{name}: domain must be 'uut' or 'std'")
    in_std_domain = source in STANDARD_SOURCES or (
        source is None and domain == "std"
    )
    c_template = as_float(comp.get("c"), f"{name}.c")
    if c_template is None:
        c_template = 1.0
    c = c_template
    if in_std_domain and factor != 1.0:
        c = c_template * factor
        unit_note = f" {std_unit}->UUT" if std_unit else ""
        note = (note + "; " if note else "") + (
            f"sensitivity c = {c_template:g} x {factor:g} = {c:g}{unit_note}"
        )
    return {
        "ui": ui,
        "c": c,
        "c_template": c_template,
        "domain": "std" if in_std_domain else "uut",
        "dof": dof,
        "note": note,
    }

def combine(components):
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
        k = 2.0
    else:
        nu_eff = uc ** 4 / denom
        k = t_ppf_95(nu_eff)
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

def env_block(raw, label):
    if not raw:
        return None
    readings = [as_float(x, f"environment.{label}") for x in raw.get("readings", [])]
    readings = [x for x in readings if x is not None]
    if not readings:
        return None
    res = as_float(raw.get("resolusi"), f"environment.{label}.resolusi")
    cert_u = as_float(raw.get("cert_U"), f"environment.{label}.cert_U")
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
    "resolusi",
    "range",
    "standards",
    "footnote",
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
    if section.get("resolusi") is not None:
        view["uut"]["resolusi"] = section["resolusi"]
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
    return view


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

    def norm_unit(value):
        return str(value or "").strip().lower()

    if result_mode not in ("deviation", "correction"):
        raise ValueError("result_mode must be 'deviation' or 'correction'")
    if not points_in:
        blockers.append("No calibration points supplied.")
    if not components_in:
        blockers.append("No uncertainty components supplied.")
    if not standards:
        blockers.append("No standard supplied.")

    # Explicit conversion: value_uut = value_std * factor. Never silent.
    has_conversion = bool(conversion_in)
    conv_from = conversion_in.get("from")
    conv_to = conversion_in.get("to")
    factor = 1.0
    if has_conversion:
        try:
            parsed_factor = as_float(conversion_in.get("factor"), "conversion.factor")
        except ValueError as exc:
            blockers.append(str(exc))
            parsed_factor = None
        if parsed_factor is None or parsed_factor <= 0:
            blockers.append("conversion.factor must be a positive number.")
        else:
            factor = float(parsed_factor)

    uut_unit = data.get("unit") or conv_to or "\u00b0C"
    std_unit = conv_from or uut_unit
    if conv_to and data.get("unit") and norm_unit(conv_to) != norm_unit(data.get("unit")):
        blockers.append(
            f"Top-level unit {data.get('unit')!r} does not match "
            f"conversion.to {conv_to!r}."
        )

    cal_date = uut.get("tanggal_kalibrasi")
    for std in standards:
        due = std.get("due")
        allowed = std.get("allowed")
        if not due:
            warnings.append(f"Standard {std.get('nomet')}: due date missing.")
        else:
            try:
                if cal_date and date.fromisoformat(str(due)) < date.fromisoformat(str(cal_date)):
                    blockers.append(
                        f"Standard {std.get('nomet')} certificate expired "
                        f"({due}) before calibration date ({cal_date})."
                    )
            except ValueError:
                warnings.append(f"Standard {std.get('nomet')}: bad date format.")
        if allowed is not None and str(allowed).strip().upper() not in ("Y", "YES", "TRUE", "1"):
            blockers.append(f"Standard {std.get('nomet')} is not allowed for use.")
        std_unit_value = std.get("unit")
        if std_unit_value:
            if has_conversion and conv_from and norm_unit(std_unit_value) != norm_unit(conv_from):
                blockers.append(
                    f"Standard {std.get('nomet')} unit {std_unit_value!r} does not "
                    f"match conversion.from {conv_from!r}."
                )
            elif not has_conversion and norm_unit(std_unit_value) != norm_unit(uut_unit):
                blockers.append(
                    f"Standard {std.get('nomet')} reads in {std_unit_value!r} but "
                    f"UUT unit is {uut_unit!r}; define conversion (from, to, factor)."
                )

    raw_uut_res = uut.get("resolusi")
    uut_res = None
    if raw_uut_res not in (None, ""):
        if isinstance(raw_uut_res, str) and "%" in raw_uut_res:
            blockers.append(
                f"uut.resolusi {raw_uut_res!r} is a percentage, not a numeric "
                f"resolution in {uut_unit}; ask the user for the resolution."
            )
        else:
            try:
                uut_res = as_float(raw_uut_res, "uut.resolusi")
            except ValueError as exc:
                blockers.append(
                    f"{exc}; ask the user for the numeric resolution in {uut_unit}."
                )
                uut_res = None
            if uut_res is not None and uut_res <= 0:
                blockers.append(f"uut.resolusi must be positive, got {uut_res:g}.")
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
        key = str(std.get("nomet"))
        try:
            std_correction_methods[key] = normalize_correction_method(raw_method)
        except ValueError as exc:
            blockers.append(f"Standard {std.get('nomet')}: {exc}")
            std_correction_methods[key] = base_correction_method
    std_decimals = []
    for std in correction_standards:
        raw_std_res = std.get("resolusi")
        if raw_std_res in (None, ""):
            continue
        try:
            std_res = as_float(raw_std_res, "standard.resolusi")
        except ValueError as exc:
            blockers.append(f"Standard {std.get('nomet')}: {exc}")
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

    conformity_enabled = bool(conformity_in.get("enabled"))
    conformity_mode = conformity_in.get("mode", "simple")
    tolerance_basis = (conformity_in.get("tolerance_basis") or "setpoint").lower()
    tolerance_fixed = None
    tolerance_percent = None
    guard = None
    conformity_valid = True
    try:
        tolerance_fixed = as_float(conformity_in.get("tolerance"), "conformity.tolerance")
        tolerance_percent = as_float(
            conformity_in.get("tolerance_percent"), "conformity.tolerance_percent"
        )
        guard = as_float(conformity_in.get("guard"), "conformity.guard")
    except ValueError as exc:
        blockers.append(str(exc))
        conformity_valid = False

    if not correction_standards:
        blockers.append("No standard with role 'standard' supplied.")

    if has_conversion and data.get("cmc"):
        warnings.append(
            "CMC not applied: unit conversion is active, so the CMC scope "
            "defined in the original unit does not cover this calibration."
        )

    if conformity_enabled and conformity_valid:
        if conformity_mode not in ("simple", "guardband"):
            blockers.append("conformity.mode must be 'simple' or 'guardband'.")
            conformity_valid = False
        elif tolerance_fixed is None and tolerance_percent is None:
            blockers.append(
                "Conformity enabled but tolerance or tolerance_percent is missing."
            )
            conformity_valid = False
        elif tolerance_fixed is not None and tolerance_percent is not None:
            blockers.append(
                "Provide either conformity.tolerance or conformity.tolerance_percent, not both."
            )
            conformity_valid = False
        elif tolerance_percent is not None:
            if tolerance_percent < 0:
                blockers.append("conformity.tolerance_percent must not be negative.")
                conformity_valid = False
            elif tolerance_basis != "setpoint":
                blockers.append(
                    "conformity.tolerance_percent supports only tolerance_basis 'setpoint'."
                )
                conformity_valid = False
        if (conformity_valid and conformity_mode == "guardband"
                and guard is None):
            blockers.append("Guard band mode requires a numeric conformity.guard.")
            conformity_valid = False

    valid_setpoints = []
    for point in points_in:
        try:
            value = as_float(point.get("setpoint"), "point.setpoint")
        except ValueError:
            value = None
        if value is not None:
            valid_setpoints.append(value)
    std_range_default = (max(valid_setpoints) / factor) if valid_setpoints else None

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
            method = std_correction_methods.get(
                str(std.get("nomet")), base_correction_method
            )
            corr, status, detail = correction_lookup(
                std.get("corrections", []), std_mean_raw, method
            )
            if status == "OUT_OF_RANGE":
                msg = (
                    f"Point {idx} ({sp:g}): standard {std.get('nomet')} "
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
                    f"Point {idx}: standard {std.get('nomet')} has no correction data."
                )
                point_blocked = True
                break
            corrections.append({
                "nomet": std.get("nomet"),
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
        # Standard + correction stay in the standard unit until this conversion.
        std_readings_uut = [x * factor for x in std_readings]
        std_mean = std_mean_raw * factor
        total_corr = total_corr_raw * factor
        corrected_std = corrected_std_raw * factor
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
                    "std_readings": std_readings,
                    "std_readings_raw": std_readings,
                    "std_mean": std_mean_raw,
                    "std_range": std_range_default,
                    "uut_resolution": uut_res,
                }, standards, factor=factor, std_unit=std_unit)
                item["name"] = comp.get("name") or comp.get("source") or "component"
                item["type"] = comp.get("type", "B")
                item["distribution"] = comp.get("distribution", "normal")
                resolved.append(item)
        except ValueError as exc:
            blockers.append(f"Point {idx} ({sp:g}): {exc}")
            continue

        point_tolerance = None
        if point.get("tolerance") not in (None, ""):
            try:
                point_tolerance = as_float(point.get("tolerance"), "point.tolerance")
            except ValueError as exc:
                blockers.append(f"Point {idx} ({sp:g}): {exc}")
                continue
        elif tolerance_percent is not None:
            point_tolerance = abs(sp) * tolerance_percent / 100.0
        else:
            point_tolerance = tolerance_fixed

        uc, nu_eff, k = combine(resolved)
        U_computed = k * uc
        # A converted calibration is outside the original CMC scope, so the
        # CMC floor must not be used.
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
            "pct_error": percent_of(deviation, corrected_std),
            "pct_error_setpoint": percent_of(deviation, sp),
            "pct_error_std": percent_of(deviation, corrected_std),
            "pct_error_uut": percent_of(deviation, uut_mean),
            "pct_result": percent_of(result_value, corrected_std),
            "pct_result_setpoint": percent_of(result_value, sp),
            "pct_result_std": percent_of(result_value, corrected_std),
            "pct_result_uut": percent_of(result_value, uut_mean),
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
            "tolerance_percent": tolerance_percent,
            "status": status,
            "decimals": {
                "uut": uut_dec,
                "std": std_dec,
                "result": result_dec,
            },
        })

    if conformity_enabled and results:
        statuses = [p["status"] for p in results]
        if "FAIL" in statuses:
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
        if raw and raw.get("readings"):
            if raw.get("resolusi") in (None, ""):
                blockers.append(f"Environment {key}: resolution missing.")
            if raw.get("cert_U") in (None, ""):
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
        "uut": {
            "nomet": uut.get("nomet"),
            "nama": uut.get("nama"),
            "merek": uut.get("merek"),
            "range": uut.get("range"),
            "sn": uut.get("sn"),
            "tipe": uut.get("tipe"),
            "resolusi": uut_res,
            "decimals": uut_dec,
            "unit": uut_unit,
        },
        "standards": [
            {"nomet": s.get("nomet"), "nama": s.get("nama"), "role": s.get("role")}
            for s in standards
        ],
        "conversion": {
            "from": conv_from,
            "to": conv_to,
            "factor": factor,
        } if has_conversion else None,
        "points": results,
        "overall": overall,
        "conformity": {
            "enabled": conformity_enabled,
            "mode": conformity_mode,
            "tolerance": tolerance_fixed,
            "tolerance_percent": tolerance_percent,
            "tolerance_basis": tolerance_basis,
            "guard": guard,
            "rule_text": conformity_in.get("rule_text", ""),
        },
        "result_mode": result_mode,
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
    if all(status == "PASS" for status in statuses):
        return "PASS"
    return "NOT_EVALUATED"


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROFILES_DIR = os.path.join(ROOT, "profiles")
SUPPORTED_PROFILE_SCHEMA = 1
PROFILE_LOCK_FILE = "profile.lock.json"
RELEASE_LOCK_FILE = "release.lock.json"
CORE_RUNTIME_FILES = (
    "VERSION",
    "scripts/compute.py",
    "scripts/render.py",
    "scripts/calc.py",
    "scripts/preflight.py",
    "scripts/txt_input.py",
    "scripts/template.py",
    "scripts/template_registry.py",
    "assets/base_template.tex",
    "assets/logo_iso17025.png",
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
    return {"name": "calibration_report_skill", "version": version, "commit": commit}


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
    """Load profiles/<name>/profile.json and its optional hooks.py."""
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
    """Helpers exposed to profile hooks. Pure Python, no I/O."""
    return {
        "as_float": as_float,
        "round_sig": round_sig,
        "fmt_num": fmt_num,
        "mean": mean,
        "sample_sd": sample_sd,
        "percent_of": percent_of,
        "combine": combine,
        "normalize_correction_method": normalize_correction_method,
        "correction_lookup": correction_lookup,
        "resolve_component": resolve_component,
        "find_standard": find_standard,
        "decimals_from_resolution": decimals_from_resolution,
        "env_block": env_block,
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


def compute(data):
    """Compute one or more sections and return one report result.

    A single-section input keeps the old top-level result keys. Multi-section
    input adds ``sections`` and leaves section-specific keys at the top level
    empty, so callers must read each section.
    """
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
        if hooks is not None and hasattr(hooks, "validate"):
            errors = hooks.validate(data, manifest) or []
            if errors:
                return finalize(
                    blocked_profile_result(manifest["name"], errors, data)
                )
        if hooks is not None and hasattr(hooks, "compute"):
            result = hooks.compute(data, profile_api(), manifest)
            if not isinstance(result, dict):
                raise SystemExit(
                    f"Profile {profile_name!r}: hooks.compute must return a dict."
                )
            result["profile"] = manifest["name"]
            result.setdefault("ok", not result.get("blockers"))
            return finalize(result)
    common, sections = normalize_sections(data)
    section_results = []

    for section in sections:
        view = section_view(common, section)
        result = _compute_one(view)
        result["id"] = section["id"]
        result["label"] = section["label"]
        result["quantity"] = view.get("quantity") or section["label"]
        result["unit"] = view.get("unit") or ""
        result["std_unit"] = result.get("std_unit") or ""
        section_results.append(result)

    all_points = [
        point for section in section_results for point in section.get("points", [])
    ]
    total_points = len(all_points)
    in_scope_points = sum(1 for point in all_points if point.get("in_scope"))
    scope_ratio = in_scope_points / total_points if total_points else 0.0
    logo_file = str(
        data.get("logo_file")
        or (data.get("lab") or {}).get("logo_file")
        or "logo_iso17025.png"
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
            standards[str(std.get("nomet"))] = std

    common_uut = common.get("uut", {}) or {}
    resolutions = {section.get("uut", {}).get("resolusi") for section in section_results}
    units = {section.get("uut", {}).get("unit") for section in section_results}
    merged_uut = dict(common_uut)
    merged_uut.update({
        "resolusi": resolutions.pop() if len(resolutions) == 1 else None,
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
