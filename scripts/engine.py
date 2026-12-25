#!/usr/bin/env python3
"""Safe expression evaluation, uncertainty components, and tolerance helpers."""

import math
import re

import terms


class FormulaError(ValueError):
    pass


def _mean(values):
    return sum(values) / len(values)


def _sample_sd(values):
    if len(values) < 2:
        return None
    m = _mean(values)
    ss = math.fsum((v - m) ** 2 for v in values)
    scale = max((abs(v) for v in values), default=0.0) or 1.0
    if ss <= (1e-12 * scale) ** 2:
        return 0.0
    return math.sqrt(ss / (len(values) - 1))


def _readings_from(value):
    if isinstance(value, dict) and "readings" in value:
        return list(value["readings"] or [])
    if isinstance(value, (list, tuple)):
        return list(value)
    raise FormulaError(f"expected readings list, got {type(value).__name__}")


def _call_function(name, args):
    if name == "sqrt":
        if len(args) != 1:
            raise FormulaError("sqrt() takes one argument")
        if args[0] is None or args[0] < 0:
            raise FormulaError("sqrt() argument must be non-negative")
        return math.sqrt(args[0])
    if name == "abs":
        if len(args) != 1:
            raise FormulaError("abs() takes one argument")
        return abs(args[0])
    if name in ("stdev", "mean", "n"):
        if len(args) != 1:
            raise FormulaError(f"{name}() takes one argument")
        values = _readings_from(args[0])
        if name == "n":
            return float(len(values))
        if not values:
            raise FormulaError(f"{name}() needs at least one reading")
        if name == "mean":
            return _mean([float(v) for v in values])
        if len(values) < 2:
            raise FormulaError("stdev() needs at least 2 readings")
        return _sample_sd([float(v) for v in values])
    raise FormulaError(f"unknown function {name!r}")


def eval_expression(expr, variables):
    """Evaluate a safe arithmetic expression against named values."""
    if isinstance(expr, bool):
        raise FormulaError("boolean is not a number")
    if isinstance(expr, (int, float)):
        return float(expr)
    if not isinstance(expr, str) or not expr.strip():
        raise FormulaError("empty formula")
    text = re.sub(r"\s+", "", expr)
    tokens = []
    i = 0
    while i < len(text):
        ch = text[i]
        if ch.isdigit() or ch == ".":
            match = re.match(r"(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?", text[i:])
            if not match:
                raise FormulaError(f"bad number at position {i}")
            tokens.append(("NUM", float(match.group(0))))
            i += len(match.group(0))
        elif ch.isalpha() or ch == "_":
            match = re.match(
                r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*", text[i:]
            )
            tokens.append(("ID", match.group(0)))
            i += len(match.group(0))
        elif ch == "*" and i + 1 < len(text) and text[i + 1] == "*":
            tokens.append(("OP", "^"))
            i += 2
        elif ch in "+-*/^()%,":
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

    def resolve_name(name):
        parts = name.split(".")
        if parts[0] not in variables:
            raise FormulaError(f"unknown name {name!r}")
        value = variables[parts[0]]
        for part in parts[1:]:
            if not isinstance(value, dict) or part not in value:
                raise FormulaError(f"unknown name {name!r}")
            value = value[part]
        if value is None:
            raise FormulaError(f"value for {name!r} is missing")
        return value

    def starts_primary():
        kind, token = peek()
        return kind in ("NUM", "ID") or (kind == "OP" and token == "(")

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
            elif starts_primary():
                value *= parse_unary()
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
            name = token
            next_kind, next_token = peek()
            if next_kind == "OP" and next_token == "(":
                take()
                args = []
                if peek() != ("OP", ")"):
                    while True:
                        args.append(parse_expr())
                        k2, t2 = peek()
                        if k2 == "OP" and t2 == ",":
                            take()
                            continue
                        break
                close_kind, close_token = take()
                if close_kind != "OP" or close_token != ")":
                    raise FormulaError("missing ')'")
                return _call_function(name, args)
            value = resolve_name(name)
            if isinstance(value, (list, tuple, dict)):
                raise FormulaError(f"{name!r} is a readings list, not a number")
            return float(value)
        if kind == "OP" and token == "(":
            value = parse_expr()
            close_kind, close_token = take()
            if close_kind != "OP" or close_token != ")":
                raise FormulaError("missing ')'")
            return value
        raise FormulaError("unexpected token")

    try:
        value = parse_expr()
    except FormulaError:
        raise
    except (OverflowError, ZeroDivisionError) as exc:
        raise FormulaError(f"arithmetic error: {exc}")
    if isinstance(value, complex):
        raise FormulaError("result is not a real number")
    if pos != len(tokens):
        raise FormulaError("unexpected trailing token")
    if not math.isfinite(value):
        raise FormulaError("result is not finite")
    return float(value)


def eval_drift_formula(expr, reading, rng):
    return eval_expression(expr, {"reading": reading, "range": rng})


def find_standard(standards, asset_id=None):
    if asset_id is not None:
        for std in standards or []:
            if str(std.get("asset_id")) == str(asset_id):
                return std
        return None
    correction = [
        std for std in standards or []
        if std.get("role", "standard") == "standard"
    ]
    if len(correction) == 1:
        return correction[0]
    return None


def _standard_variables(std, point, std_unit=""):
    if std is None:
        return None
    asset = std.get("asset_id")
    rng = point.get("std_range")
    if std.get("range") not in (None, ""):
        rng = float(std.get("range"))
    reading = point.get("std_mean")
    drift_raw = std.get("drift")
    drift = None
    drift_note = ""
    if drift_raw not in (None, ""):
        try:
            drift = float(str(drift_raw).strip())
        except (TypeError, ValueError):
            try:
                drift = eval_drift_formula(drift_raw, reading, rng)
                unit_note = f" {std_unit}" if std_unit else ""
                drift_note = (
                    f"drift formula {drift_raw} = {drift:g}{unit_note} "
                    f"(reading={reading:g}, range={rng:g})"
                )
            except FormulaError as exc:
                raise ValueError(
                    f"standard drift formula {drift_raw!r} cannot be evaluated: {exc}"
                )
    std_readings = point.get("std_readings_raw") or []
    return {
        "readings": std_readings,
        "mean": reading,
        "stdev": _sample_sd(std_readings) if len(std_readings) >= 2 else None,
        "drift": drift,
        "cert_u": std.get("cert_u"),
        "cert_k": std.get("cert_k"),
        "resolution": std.get("resolution"),
        "uniformity": std.get("uniformity"),
        "stability": std.get("stability"),
        "_drift_note": drift_note,
    }


def resolve_component(comp, point, standards, factor=1.0, std_unit="", conversion_active=False):
    """Resolve one user-supplied uncertainty component."""
    registry = terms.load_registry()
    allowed = registry["component_fields"]
    if not isinstance(comp, dict):
        raise ValueError("component must be an object")
    label = comp.get("name") if isinstance(comp.get("name"), str) and comp.get("name") else "component"
    for field in comp:
        if field not in allowed:
            raise ValueError(f'Component "{label}": unknown field "{field}"')
    for field, spec in allowed.items():
        if spec.get("required") and (field not in comp or comp.get(field) in (None, "")):
            raise ValueError(f'Component "{label}": missing required field "{field}"')
    name = str(comp.get("name")).strip()
    ctype = str(comp.get("type")).strip().upper()
    if ctype not in ("A", "B"):
        raise ValueError(f'Component "{name}": type must be A or B, got {comp.get("type")!r}')

    std_asset = comp.get("standard")
    if std_asset not in (None, ""):
        std = find_standard(standards, std_asset)
        if std is None:
            raise ValueError(f"{name}: standard {std_asset!r} not found")
    else:
        correction = [
            item for item in standards or []
            if item.get("role", "standard") == "standard"
        ]
        std = correction[0] if len(correction) == 1 else None
    try:
        std_vars = _standard_variables(std, point, std_unit)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name}: {exc}")

    uut_readings = list(point.get("uut_readings") or [])
    uut_vars = {
        "resolution": point.get("uut_resolution"),
        "mean": _mean(uut_readings) if uut_readings else None,
        "readings": uut_readings,
        "stdev": _sample_sd(uut_readings) if len(uut_readings) >= 2 else None,
    }
    variables = {
        "setpoint": point.get("setpoint"),
        "reading": point.get("std_mean"),
        "range": point.get("std_range"),
        "uut": uut_vars,
        "std": std_vars if std_vars is not None else {},
        "n": len(uut_readings),
    }

    field_forms = {}
    field_values = {}
    for field in ("value", "divisor", "c"):
        expr = comp.get(field)
        field_forms[field] = expr
        try:
            number = (
                float(expr)
                if isinstance(expr, (int, float)) and not isinstance(expr, bool)
                else eval_expression(expr, variables)
            )
        except FormulaError as exc:
            hint = ""
            correction_count = len([
                item for item in standards or []
                if item.get("role", "standard") == "standard"
            ])
            if correction_count > 1 and "std" in str(expr):
                hint = " Several standards exist; set 'standard' to the standard asset_id."
            raise ValueError(
                f"{name}: {field} {expr!r} cannot be evaluated: {exc}.{hint}"
            )
        if not math.isfinite(number):
            raise ValueError(f"{name}: {field} must be finite")
        field_values[field] = number

    raw_dof = comp.get("dof")
    field_forms["dof"] = raw_dof
    if isinstance(raw_dof, str) and raw_dof.strip().lower() in ("inf", "infinite", "∞"):
        dof = None
    else:
        try:
            dof = (
                float(raw_dof)
                if isinstance(raw_dof, (int, float)) and not isinstance(raw_dof, bool)
                else eval_expression(raw_dof, variables)
            )
        except FormulaError as exc:
            raise ValueError(f"{name}: dof {raw_dof!r} cannot be evaluated: {exc}")
        if not math.isfinite(dof) or dof <= 0:
            raise ValueError(f"{name}: dof must be positive or inf")

    value = field_values["value"]
    divisor = field_values["divisor"]
    c_template = field_values["c"]
    if divisor <= 0:
        raise ValueError(f"{name}: divisor must be positive")

    raw_domain = comp.get("domain")
    conversion_on = bool(conversion_active) or factor != 1.0
    if raw_domain in (None, ""):
        if conversion_on:
            raise ValueError(
                f"{name}: field 'domain' ('uut' or 'std') is required when "
                "unit conversion is active"
            )
        domain = "uut"
    else:
        domain = str(raw_domain).strip().lower()
        if domain not in ("uut", "std"):
            raise ValueError(f"{name}: domain must be 'uut' or 'std'")

    if conversion_on:
        refs = set()
        for form in field_forms.values():
            if isinstance(form, str):
                refs.update(re.findall(r"(?<![A-Za-z0-9_])(std|uut)(?![A-Za-z0-9_])", form))
        if domain == "std" and "uut" in refs:
            raise ValueError(
                f"{name}: domain 'std' conflicts with an expression reference "
                "to 'uut'; use the UUT unit or domain 'uut', or remove uut.* from "
                "this standard-domain component"
            )
        if domain == "uut" and "std" in refs:
            raise ValueError(
                f"{name}: expression references 'std' but domain is 'uut'; set "
                "domain 'std' so the unit conversion factor is applied"
            )

    ui = abs(value / divisor)
    c = c_template
    note = "; ".join(
        f"{key}={field_forms[key]}" for key in ("value", "divisor", "c", "dof")
    )
    if std_vars and std_vars.get("_drift_note"):
        note += "; " + std_vars["_drift_note"]
    if domain == "std" and factor != 1.0:
        c = c_template * factor
        unit_note = f" {std_unit}->UUT" if std_unit else ""
        note += f"; sensitivity c = {c_template:g} x {factor:g} = {c:g}{unit_note}"

    return {
        "name": name,
        "type": ctype,
        "ui": ui,
        "c": c,
        "c_template": c_template,
        "domain": domain,
        "dof": dof,
        "note": note,
    }


_BASIS_RE = re.compile(r"(?<![A-Za-z0-9_.])(standard|setpoint|uut)(?![A-Za-z0-9_])")


def explicit_tolerance_bases(expr):
    if isinstance(expr, (int, float)) and not isinstance(expr, bool):
        return set()
    if not isinstance(expr, str):
        return set()
    return set(_BASIS_RE.findall(expr))


def basis_reference(basis, setpoint_value, corrected_std, uut_mean):
    if basis == "setpoint":
        return setpoint_value
    if basis == "uut":
        return uut_mean
    return corrected_std


def eval_tolerance_value(expr, setpoint_value, corrected_std, uut_mean):
    variables = {
        "standard": abs(corrected_std) if corrected_std is not None else None,
        "setpoint": abs(setpoint_value) if setpoint_value is not None else None,
        "uut": abs(uut_mean) if uut_mean is not None else None,
    }
    return eval_expression(expr, variables)
