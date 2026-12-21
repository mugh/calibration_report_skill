"""Time calibration profile hooks.

Contract:
  validate(data, manifest) -> list[str]
  compute(data, api, manifest) -> dict (same result schema as compute.py)

Raw readings per point:
  point = {
    "setpoint": nominal duration in seconds,
    "frequency": generator frequency setpoint in Hz,
    "uut": {"start": number, "end": number} or [same, ...],
    "std": {"start": number, "end": number} or [same, ...]
  }

Model:
  F_eff       = F + correction(counter_timer) + correction(frequency_generator)
  C_time      = 1 / F_eff - 1 / F            # correction in seconds
  D_std_corr  = D_std + C_time               # standard reading + correction
  delta_t     = D_uut - D_std_corr           # instrument - standard
  relative    = delta_t / setpoint(seconds)  # nominal duration
  abs_s_min   = relative * 60
  deviation(S seconds) = relative * S

No extrapolation: frequency corrections use the core correction lookup, so a
frequency outside the certificate range blocks the report.
"""

from datetime import date
import re

NUMBER_RE = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$")


def _parse_clock_value(value, label):
    """Parse seconds ('12.5'), MM:SS.s or H:MM:SS.ss into seconds."""
    if isinstance(value, bool):
        raise ValueError(f"{label}: invalid time value {value!r}.")
    if isinstance(value, (int, float)):
        if float(value) < 0:
            raise ValueError(f"{label}: time must not be negative.")
        return float(value)
    text = str(value).strip()
    if not text:
        raise ValueError(f"{label}: time value is empty.")
    if ":" not in text:
        if not NUMBER_RE.fullmatch(text):
            raise ValueError(
                f"{label}: invalid time value {value!r}; use seconds, "
                "MM:SS.s, or H:MM:SS.ss."
            )
        seconds = float(text)
        if seconds < 0:
            raise ValueError(f"{label}: time must not be negative.")
        return seconds
    parts = text.split(":")
    if len(parts) not in (2, 3) or any(
        not NUMBER_RE.fullmatch(part) for part in parts
    ):
        raise ValueError(
            f"{label}: invalid time value {value!r}; use seconds, "
            "MM:SS.s, or H:MM:SS.ss."
        )
    numbers = [float(part) for part in parts]
    if any(part < 0 for part in numbers):
        raise ValueError(f"{label}: time must not be negative.")
    if len(parts) == 2:
        minutes, seconds = numbers
        if seconds >= 60:
            raise ValueError(f"{label}: seconds must be below 60 in {value!r}.")
        return minutes * 60.0 + seconds
    hours, minutes, seconds = numbers
    if minutes >= 60 or seconds >= 60:
        raise ValueError(
            f"{label}: minutes and seconds must be below 60 in {value!r}."
        )
    return hours * 3600.0 + minutes * 60.0 + seconds


def _parse_plain_number(value, label):
    text = str(value).strip()
    if not NUMBER_RE.fullmatch(text):
        raise ValueError(f"{label}: must be a plain number, got {value!r}.")
    return float(text)


def _profile_txt_to_points(data):
    """Derive time points from profile_txt type table; (None, []) if absent."""
    profile_txt = data.get("profile_txt") or {}
    tables = profile_txt.get("tables") or []
    if not tables:
        return None, []
    errors = []
    if len(tables) != 1:
        return None, ["profile time expects exactly one data table."]
    table = tables[0]
    keys = profile_txt.get("keys") or {}
    freq_raw = keys.get("freq")
    if freq_raw is None:
        errors.append("profile time requires TXT key 'freq' (test frequency in Hz).")
        freq = None
    else:
        try:
            freq = float(freq_raw)
            if freq <= 0:
                raise ValueError
        except (TypeError, ValueError):
            errors.append("TXT key 'freq' must be a positive number in Hz.")
            freq = None
    label_column = table.get("label_column") or "type"
    columns = table.get("columns") or []
    starts = {}
    ends = {}
    for column in columns:
        match = re.fullmatch(r"(start|end)(\d+)", str(column))
        if not match:
            errors.append(f"Unknown profile table column {column!r}.")
            continue
        kind, number_text = match.groups()
        number = int(number_text)
        if number < 1 or number > 10:
            errors.append(f"Column {column!r}: repeat slot must be 1..10.")
            continue
        target = starts if kind == "start" else ends
        target[number] = column
    pairs = sorted(set(starts) | set(ends))
    if not pairs:
        errors.append(
            "profile table needs startN/endN columns (for example "
            "start1 end1 start2 end2)."
        )
    elif sorted(starts) != pairs or sorted(ends) != pairs:
        errors.append("profile table needs matching startN and endN columns.")
    elif pairs != list(range(1, len(pairs) + 1)):
        errors.append("profile table repeat columns must be numbered from 1.")
    rows_by_label = {}
    for row in table.get("rows") or []:
        label = str(row.get(label_column, "")).strip().lower()
        if label in rows_by_label:
            errors.append(f"Duplicated profile table row {label!r}.")
            continue
        rows_by_label[label] = row
    std_row = rows_by_label.get("std") or rows_by_label.get("standard")
    inst_row = (
        rows_by_label.get("inst")
        or rows_by_label.get("uut")
        or rows_by_label.get("instrument")
    )
    if std_row is None:
        errors.append("profile table needs a 'std' row.")
    if inst_row is None:
        errors.append("profile table needs an 'inst' row.")
    if errors:
        return None, errors
    std_durations = []
    inst_durations = []
    raw_pairs = []
    for number in pairs:
        std_start_raw = str(std_row.get(starts[number], "")).strip()
        std_end_raw = str(std_row.get(ends[number], "")).strip()
        inst_start_raw = str(inst_row.get(starts[number], "")).strip()
        inst_end_raw = str(inst_row.get(ends[number], "")).strip()
        try:
            start = _parse_plain_number(
                std_start_raw, f"std.start{number}"
            )
            end = _parse_plain_number(
                std_end_raw, f"std.end{number}"
            )
            if end < start:
                raise ValueError(f"std.end{number} must be >= std.start{number}.")
            std_durations.append((end - start) / freq)
        except ValueError as exc:
            errors.append(str(exc))
        try:
            start = _parse_clock_value(
                inst_start_raw, f"inst.start{number}"
            )
            end = _parse_clock_value(
                inst_end_raw, f"inst.end{number}"
            )
            inst_durations.append(abs(end - start))
        except ValueError as exc:
            errors.append(str(exc))
        raw_pairs.append({
            "std_start": std_start_raw,
            "std_end": std_end_raw,
            "uut_start": inst_start_raw,
            "uut_end": inst_end_raw,
        })
    if errors:
        return None, errors
    setpoint = sum(inst_durations) / len(inst_durations)
    if setpoint <= 0:
        return None, ["Mean UUT duration (setpoint) must be positive."]
    point = {
        "setpoint": setpoint,
        "frequency": freq,
        "uut": [{"start": 0.0, "end": value} for value in inst_durations],
        "std": [{"start": 0.0, "end": value} for value in std_durations],
        "raw_pairs": raw_pairs,
    }
    return [point], []


def _points_for_data(data):
    derived, errors = _profile_txt_to_points(data)
    if errors:
        return [], errors
    if derived is not None:
        return derived, []
    return data.get("points") or [], []


def _display_groups(data):
    keys = ((data.get("profile_txt") or {}).get("keys") or {})
    if any(key in keys for key in ("display_sec", "display_min", "display_hr")):
        return {
            "second": keys.get("display_sec") or [],
            "minute": keys.get("display_min") or [],
            "hour": keys.get("display_hr") or [],
        }
    return data.get("display_setpoints") or {
        "second": [1, 30, 60], "minute": [10, 30, 60],
    }


def _slug_label(text):
    slug = re.sub(r"[^a-z0-9]+", "-", str(text).lower()).strip("-")
    return slug or "section"


def _section_views(data):
    """Return (section_raw, merged_view) pairs; a flat input is one pair."""
    raw_sections = data.get("sections")
    if not isinstance(raw_sections, list) or not raw_sections:
        return [(None, data)]
    common = {key: value for key, value in data.items() if key != "sections"}
    common_pt = common.get("profile_txt") or {}
    views = []
    for index, raw in enumerate(raw_sections, start=1):
        if not isinstance(raw, dict):
            raw = {}
        view = dict(common)
        for key, value in raw.items():
            if key != "profile_txt":
                view[key] = value
        label = raw.get("label") or raw.get("id") or f"Section {index}"
        view["label"] = label
        view["id"] = raw.get("id") or _slug_label(label)
        uut = dict(common.get("uut") or {})
        for src_key, dst_key in (
            ("resolusi", "resolusi"), ("res", "resolusi"), ("range", "range")
        ):
            if raw.get(src_key) is not None:
                uut[dst_key] = raw[src_key]
        view["uut"] = uut
        sec_pt = raw.get("profile_txt") or {}
        tables = sec_pt.get("tables") or common_pt.get("tables") or []
        keys = dict(common_pt.get("keys") or {})
        keys.update(sec_pt.get("keys") or {})
        view["profile_txt"] = {"keys": keys, "tables": tables}
        views.append((raw, view))
    return views


def _apply_section_identity(result, view, index):
    label = view.get("label") or f"Section {index}"
    section_id = view.get("id") or _slug_label(label)
    result["label"] = label
    result["id"] = section_id
    for section in result.get("sections") or []:
        section["label"] = label
        section["id"] = section_id
        section["presentation"] = result.get("presentation") or "count_up"
        section["profile_tokens"] = result.get("profile_tokens") or {}
        section["profile_row_groups"] = result.get("profile_row_groups") or {}
    return result


def _as_float(api, value, label):
    try:
        return api["as_float"](value, label)
    except ValueError as exc:
        raise ValueError(str(exc))


def _measurement_pairs(value):
    if value is None:
        return []
    if isinstance(value, dict):
        return [value]
    if isinstance(value, list):
        out = []
        for item in value:
            if isinstance(item, dict):
                out.append(item)
            elif isinstance(item, (list, tuple)) and len(item) == 2:
                out.append({"start": item[0], "end": item[1]})
        return out
    return []


def _raw_text(value):
    if value is None:
        return "-"
    if isinstance(value, str):
        return value
    try:
        return f"{float(value):.10g}"
    except (TypeError, ValueError):
        return str(value)


def _raw_pairs_for_point(point):
    """Raw start/end pairs for the report table, aligned by repeat index."""
    std_pairs = _measurement_pairs(point.get("std"))
    uut_pairs = _measurement_pairs(point.get("uut"))
    pairs = []
    for index in range(max(len(std_pairs), len(uut_pairs))):
        std = std_pairs[index] if index < len(std_pairs) else {}
        uut = uut_pairs[index] if index < len(uut_pairs) else {}
        pairs.append({
            "std_start": _raw_text(std.get("start")),
            "std_end": _raw_text(std.get("end")),
            "uut_start": _raw_text(uut.get("start")),
            "uut_end": _raw_text(uut.get("end")),
        })
    return pairs


def _durations(api, value, label, allow_reverse=False):
    durations = []
    for index, pair in enumerate(_measurement_pairs(value), start=1):
        start = _as_float(api, pair.get("start"), f"{label}[{index}].start")
        end = _as_float(api, pair.get("end"), f"{label}[{index}].end")
        if start is None or end is None:
            raise ValueError(f"{label}[{index}]: start and end are required.")
        if end < start:
            if not allow_reverse:
                raise ValueError(f"{label}[{index}]: end must be >= start.")
            durations.append(start - end)
        else:
            durations.append(end - start)
    return durations


def _find_standard(standards, function):
    for std in standards or []:
        if std.get("role", "standard") != "standard":
            continue
        if std.get("function") == function:
            return std
    return None


def _is_expired(std, data):
    due = std.get("due")
    cal = (data.get("uut") or {}).get("tanggal_kalibrasi")
    if not due or not cal:
        return False
    try:
        return date.fromisoformat(str(due)) < date.fromisoformat(str(cal))
    except ValueError:
        return False


def validate(data, manifest):
    blockers = []
    views = _section_views(data)
    multiple = len(views) > 1
    for index, (section_raw, view) in enumerate(views, start=1):
        errors = _validate_view(view, manifest)
        if multiple:
            label = view.get("label") or f"Section {index}"
            errors = [f"[{label}] {error}" for error in errors]
        blockers.extend(errors)
    return blockers


def _validate_view(data, manifest):
    blockers = []
    standards = data.get("standards") or []
    for function in ("frequency_generator", "counter_timer"):
        std = _find_standard(standards, function)
        if std is None:
            blockers.append(
                f"Standard with function '{function}' is required for profile time."
            )
            continue
        if _is_expired(std, data):
            blockers.append(
                f"Standard {std.get('nomet')} certificate expired "
                f"({std.get('due')}) before calibration date "
                f"{(data.get('uut') or {}).get('tanggal_kalibrasi')}."
            )
        allowed = std.get("allowed")
        if allowed is not None and str(allowed).strip().upper() not in (
            "Y", "YES", "TRUE", "1",
        ):
            blockers.append(f"Standard {std.get('nomet')} is not allowed for use.")
        if not std.get("corrections"):
            blockers.append(
                f"Standard {std.get('nomet')} ({function}) has no correction data."
            )
    points, point_errors = _points_for_data(data)
    blockers.extend(point_errors)
    if not points and not point_errors:
        blockers.append("profile time needs at least one point.")
    for index, point in enumerate(points, start=1):
        if not isinstance(point, dict):
            blockers.append(f"Point {index}: must be an object.")
            continue
        try:
            freq = float(point.get("frequency"))
            setpoint = float(point.get("setpoint"))
        except (TypeError, ValueError):
            blockers.append(
                f"Point {index}: frequency and setpoint (nominal seconds) must be numbers."
            )
            continue
        if freq <= 0:
            blockers.append(f"Point {index}: frequency must be positive.")
        if setpoint <= 0:
            blockers.append(f"Point {index}: setpoint must be positive.")
        for side in ("uut", "std"):
            pairs = _measurement_pairs(point.get(side))
            if not pairs:
                blockers.append(f"Point {index}: {side} start/end data missing.")
                continue
            for pair_index, pair in enumerate(pairs, start=1):
                try:
                    start = float(pair.get("start"))
                    end = float(pair.get("end"))
                except (TypeError, ValueError):
                    blockers.append(
                        f"Point {index}: {side}[{pair_index}] start/end must be numbers."
                    )
                    continue
                if end < start and side == "std":
                    blockers.append(
                        f"Point {index}: {side}[{pair_index}] end must be >= start."
                    )
    presentation = data.get("presentation")
    variants = ((manifest or {}).get("presentation") or {}).get("variants") or {}
    if presentation and variants and presentation not in variants:
        blockers.append(
            f"Point presentation {presentation!r} is not defined in profile time "
            f"({', '.join(sorted(variants))})."
        )
    return blockers


def _format_number(value, digits=2):
    return f"{value:.{digits}f}"


def compute(data, api, manifest):
    views = _section_views(data)
    if len(views) == 1:
        section_raw, view = views[0]
        result = _compute_view(view, api, manifest)
        if section_raw is not None:
            _apply_section_identity(result, view, 1)
        return result
    section_results = []
    for index, (section_raw, view) in enumerate(views, start=1):
        result = _compute_view(view, api, manifest)
        _apply_section_identity(result, view, index)
        section_results.append(result)
    blockers = []
    warnings = []
    for result in section_results:
        label = result.get("label") or "section"
        blockers.extend(f"[{label}] {item}" for item in result.get("blockers", []))
        warnings.extend(f"[{label}] {item}" for item in result.get("warnings", []))
    first = section_results[0]
    top = {
        "ok": all(result.get("ok") for result in section_results),
        "profile": "time",
        "blockers": blockers,
        "warnings": warnings,
        "sections": [result["sections"][0] for result in section_results],
        "uut": first.get("uut") or {},
        "standards": first.get("standards") or [],
        "environment": first.get("environment") or {},
        "points": [],
        "overall": "NO_CONFORMITY",
        "conformity": {"enabled": False, "mode": "simple", "tolerance": None},
        "result_mode": "deviation",
        "conversion": None,
        "correction_method": first.get("correction_method"),
        "quantity": ", ".join(dict.fromkeys(
            result.get("quantity") or result.get("label") or "Time"
            for result in section_results
        )),
        "profile_tokens": {},
        "profile_row_groups": first.get("profile_row_groups") or {},
        "presentation": first.get("presentation") or "count_up",
        "options": data.get("options", {}) or {},
    }
    return top


def _compute_view(data, api, manifest):
    blockers = []
    warnings = []
    standards = data.get("standards") or []
    counter_std = _find_standard(standards, "counter_timer")
    generator_std = _find_standard(standards, "frequency_generator")
    method = api["normalize_correction_method"](
        data.get("correction_method") or "nearest"
    )
    uut = data.get("uut") or {}
    uut_res_raw = uut.get("resolusi")
    uut_res = None
    if uut_res_raw not in (None, ""):
        try:
            uut_res = float(uut_res_raw)
        except (TypeError, ValueError):
            blockers.append("uut.resolusi must be a number.")
    uut_dec = api["decimals_from_resolution"](uut_res)

    def lookup(std, frequency, label):
        own_method = api["normalize_correction_method"](
            std.get("correction_method") or method
        )
        value, status, detail = api["correction_lookup"](
            std.get("corrections", []), frequency, own_method
        )
        if status == "OUT_OF_RANGE":
            blockers.append(
                f"{label} {std.get('nomet')} {detail}; extrapolation is not allowed."
            )
            return None, None
        if status == "NO_DATA":
            blockers.append(f"{label} {std.get('nomet')} has no correction data.")
            return None, None
        return value, status

    points_out = []
    points_in, points_errors = _points_for_data(data)
    if points_errors:
        blockers.extend(points_errors)
        points_in = []
    for index, point in enumerate(points_in, start=1):
        try:
            frequency = float(point.get("frequency"))
            setpoint = float(point.get("setpoint"))
            uut_durations = _durations(
                api, point.get("uut"), "uut", allow_reverse=True
            )
            std_durations = _durations(api, point.get("std"), "std")
        except (TypeError, ValueError) as exc:
            blockers.append(f"Point {index}: {exc}")
            continue

        if counter_std is None or generator_std is None:
            continue
        corr_ct, _ = lookup(counter_std, frequency, "Standard")
        corr_fg, _ = lookup(generator_std, frequency, "Standard")
        if corr_ct is None or corr_fg is None:
            continue

        f_eff = frequency + corr_ct + corr_fg
        if f_eff <= 0:
            blockers.append(
                f"Point {index}: effective frequency {f_eff:g} Hz is not positive."
            )
            continue
        period_correction = 1.0 / f_eff - 1.0 / frequency
        d_uut = api["mean"](uut_durations)
        d_std = api["mean"](std_durations)
        correction_total = period_correction
        d_std_corrected = d_std + correction_total
        delta_t = d_uut - d_std_corrected
        relative = delta_t / setpoint
        absolute_min = relative * 60.0

        raw_components = (
            point.get("components")
            if "components" in point else data.get("components")
        )
        if not raw_components:
            blockers.append(
                f"Point {index}: uncertainty components missing; supply "
                f"components[] from the user like the general profile."
            )
            continue
        components = []
        component_context = {
            "setpoint": setpoint,
            "frequency": frequency,
            "uut_readings": uut_durations,
            "std_readings_raw": std_durations,
            "std_mean": d_std,
            "uut_resolution": uut_res,
        }
        for raw_comp in raw_components:
            try:
                item = api["resolve_component"](
                    raw_comp, component_context, standards,
                    factor=1.0, std_unit="s",
                )
            except ValueError as exc:
                blockers.append(f"Point {index}: {exc}")
                continue
            item["name"] = (
                raw_comp.get("name") or raw_comp.get("source") or "component"
            )
            item["type"] = raw_comp.get("type", "B")
            item["distribution"] = raw_comp.get("distribution", "normal")
            components.append(item)
        if len(components) != len(raw_components):
            continue
        uc, nu_eff, k = api["combine"](components)
        U_computed = k * uc
        U_report = U_computed
        U_report_2sf = api["round_sig"](U_report, 2)

        points_out.append({
            "index": index,
            "setpoint": setpoint,
            "frequency": frequency,
            "f_eff": f_eff,
            "time_correction_s": period_correction,
            "period_correction_s": period_correction,
            "uut_readings": uut_durations,
            "std_readings": std_durations,
            "std_readings_raw": std_durations,
            "uut_mean": d_uut,
            "std_mean": d_std,
            "std_mean_raw": d_std,
            "corrections": [
                {
                    "nomet": counter_std.get("nomet"),
                    "function": "counter_timer",
                    "value": corr_ct,
                    "value_uut": corr_ct,
                    "method": method,
                    "status": "CORRECTED",
                    "detail": "frequency correction at F",
                },
                {
                    "nomet": generator_std.get("nomet"),
                    "function": "frequency_generator",
                    "value": corr_fg,
                    "value_uut": corr_fg,
                    "method": method,
                    "status": "CORRECTED",
                    "detail": "frequency correction at F",
                },
            ],
            "std_correction": correction_total,
            "std_correction_raw": correction_total,
            "std_corrected": d_std_corrected,
            "std_corrected_raw": d_std_corrected,
            "deviation": delta_t,
            "correction": -delta_t,
            "result_value": delta_t,
            "relative_accuracy": relative,
            "absolute_accuracy_s_per_min": absolute_min,
            "components": components,
            "uc": uc,
            "nu_eff": nu_eff,
            "k": k,
            "U_computed": U_computed,
            "U_computed_2sf": api["round_sig"](U_computed, 2),
            "cmc": None,
            "cmc_applied": False,
            "U_report": U_report,
            "U_report_2sf": U_report_2sf,
            "tolerance": None,
            "tolerance_percent": None,
            "status": "NOT_EVALUATED",
            "decimals": {
                "uut": uut_dec,
                "std": uut_dec,
                "result": uut_dec,
            },
        })

    if not points_out and not blockers:
        blockers.append("No time point could be evaluated.")

    # Environment block (optional, same helper as the core).
    env = {}
    env_in = data.get("environment") or {}
    for key in ("temperature", "humidity"):
        block = api["env_block"](env_in.get(key), key)
        if block:
            env[key] = block

    section = {
        "ok": not blockers,
        "blockers": blockers,
        "warnings": warnings,
        "profile": "time",
        "id": "time",
        "label": "Time",
        "quantity": "Time",
        "unit": "s",
        "std_unit": "s",
        "uut": {
            "nomet": uut.get("nomet"),
            "nama": uut.get("nama"),
            "merek": uut.get("merek"),
            "range": uut.get("range"),
            "sn": uut.get("sn"),
            "tipe": uut.get("tipe"),
            "resolusi": uut_res,
            "decimals": uut_dec,
            "unit": "s",
        },
        "standards": [
            {"nomet": s.get("nomet"), "nama": s.get("nama"),
             "role": s.get("role"), "function": s.get("function")}
            for s in standards
        ],
        "conversion": None,
        "correction_method": method,
        "points": points_out,
        "overall": "NO_CONFORMITY",
        "conformity": {"enabled": False, "mode": "simple", "tolerance": None},
        "result_mode": "deviation",
        "environment": env,
    }

    profile_tokens = {}
    profile_row_groups = {}
    if points_out:
        anchor = next(
            (p for p in points_in if p.get("anchor")),
            points_in[0],
        )
        anchor_index = points_in.index(anchor) + 1
        point = next(
            (p for p in points_out if p["index"] == anchor_index), points_out[0]
        )
        relative = point["relative_accuracy"]
        absolute_min = point["absolute_accuracy_s_per_min"]
        u95 = point["U_report_2sf"]
        procedure = ((data.get("lab") or {}).get("procedure")
                     or data.get("prosedur") or "-")
        tolerance_in = data.get("tolerance")
        if isinstance(tolerance_in, dict):
            tol_value = tolerance_in.get("value")
            tol_unit = tolerance_in.get("unit") or "s/min"
        else:
            tol_value = tolerance_in
            if tol_value is None:
                tol_value = (data.get("conformity") or {}).get("tolerance")
            tol_unit = "s/min"
        tol_text = (
            f"Acceptable Tolerance : {float(tol_value):g} {tol_unit}"
            if tol_value is not None else "Acceptable Tolerance : -"
        )
        presentation = data.get("presentation") or "count_up"
        presentation_label = {
            "count_up": "Count Up",
            "count_down": "Count Down",
            "timing_accuracy": "Timing Accuracy",
        }.get(presentation, presentation)
        profile_tokens.update({
            "PRESENTATION_LABEL": presentation_label,
            "TIME_FREQUENCY": f"{point['frequency']:g}",
            "TIME_F_EFF": f"{point['f_eff']:g}",
            "TIME_CORRECTION": f"{point['time_correction_s']:.10g}",
            "TIME_PERIOD_CORRECTION": f"{point['time_correction_s']:.10g}",
            "TIME_DURATION": f"{point['setpoint']:g}",
            "RELATIVE_ACCURACY": f"{relative:.6f}",
            "RELATIVE_ACCURACY_PCT": _format_number(relative * 100.0, 2),
            "ABSOLUTE_ACCURACY_S_PER_MIN": _format_number(absolute_min, 2),
            "ABSOLUTE_ACCURACY": f"{absolute_min:.2f} s/min",
            "TIMING_ACCURACY": f"{absolute_min:.2f} s/min",
            "U95": f"{u95:g}",
            "UNCERTAINTY": f"\u00b1 {u95:g} s",
            "TOLERANSI": tol_text,
            "TOLERANCE_VALUE": (
                f"{float(tol_value):g} {tol_unit}"
                if tol_value is not None else "-"
            ),
            "REFERENSI": procedure,
            "PROSEDUR": procedure,
            "RESOLUSI": (
                f"{uut_res:g} s" if uut_res is not None else "-"
            ),
        })
        groups = _display_groups(data)
        for group_key, prefix, factor in (
            ("second", "SEC", 1.0),
            ("minute", "MIN", 60.0),
            ("hour", "HOUR", 3600.0),
        ):
            values = groups.get(group_key, []) or []
            profile_row_groups[prefix + "_"] = len(values)
            for row_index, setpoint_value in enumerate(values, start=1):
                value = float(setpoint_value)
                deviation = relative * value * factor
                profile_tokens[f"{prefix}_{row_index}_SP"] = f"{value:g}"
                profile_tokens[f"{prefix}_{row_index}_DEV"] = (
                    _format_number(deviation, 2)
                )
        raw_pairs = anchor.get("raw_pairs") or _raw_pairs_for_point(anchor)
        profile_row_groups["RAW_"] = len(raw_pairs)
        for raw_index, raw_pair in enumerate(raw_pairs, start=1):
            profile_tokens[f"RAW_{raw_index}_NO"] = str(raw_index)
            profile_tokens[f"RAW_{raw_index}_STD_START"] = raw_pair["std_start"]
            profile_tokens[f"RAW_{raw_index}_STD_END"] = raw_pair["std_end"]
            profile_tokens[f"RAW_{raw_index}_UUT_START"] = raw_pair["uut_start"]
            profile_tokens[f"RAW_{raw_index}_UUT_END"] = raw_pair["uut_end"]

    result = dict(section)
    result.update({
        "ok": not blockers,
        "profile": "time",
        "blockers": blockers,
        "warnings": warnings,
        "sections": [section],
        "presentation": data.get("presentation") or "count_up",
        "profile_tokens": profile_tokens,
        "profile_row_groups": profile_row_groups,
        "options": data.get("options", {}) or {},
    })
    return result


def _num(value, digits=8):
    if value is None:
        return "-"
    try:
        return f"{float(value):.{digits}g}"
    except (TypeError, ValueError):
        return str(value)


def calc(data, result, manifest):
    section_results = result.get("sections") or []
    views = _section_views(data)
    if len(section_results) > 1:
        blocks = []
        for index, (_section_raw, view) in enumerate(views, start=1):
            section_result = (
                section_results[index - 1]
                if index - 1 < len(section_results) else {}
            )
            label = (
                section_result.get("label") or view.get("label")
                or f"Section {index}"
            )
            blocks.append({
                "type": "heading", "text": f"SECTION {index}: {label}",
            })
            content = _calc_single(view, section_result, manifest) or {}
            blocks.extend(content.get("blocks") or [])
        return {"blocks": blocks}
    if len(views) == 1 and views[0][0] is not None:
        return _calc_single(views[0][1], result, manifest)
    return _calc_single(data, result, manifest)


def _calc_single(data, result, manifest):
    """Calculation evidence as paragraphs (no tables) for flexible text flow."""
    blocks = []
    uut = data.get("uut") or {}
    points_in, _points_errors = _points_for_data(data)

    blocks.append({"type": "heading", "text": "1. INSTRUMENT INFORMATION"})
    info_lines = [
        f"Nomet: {uut.get('nomet', '-')}   |   Name: {uut.get('nama', '-')}   |   "
        f"Manufacturer: {uut.get('merek', '-')}   |   Type: {uut.get('tipe', '-')}",
        f"Serial Number: {uut.get('sn', '-')}   |   Range: {uut.get('range', '-')}   |   "
        f"Resolution: {_num(uut.get('resolusi'))} s   |   Procedure: "
        f"{((data.get('lab') or {}).get('procedure') or '-')}",
        f"Report Certificate No.: "
        f"{data.get('cert_no') or (data.get('lab') or {}).get('cert_no') or '-'}",
    ]
    for line in info_lines:
        blocks.append({"type": "para", "text": line})
    for std in data.get("standards") or []:
        blocks.append({
            "type": "para",
            "text": (
                f"Standard [{std.get('function', '-')}] {std.get('nama', '-')} - "
                f"Nomet {std.get('nomet', '-')} - No Cert {std.get('no_cer', '-')} - "
                f"Due {std.get('due', '-')}"
            ),
        })

    blocks.append({
        "type": "heading",
        "text": "2. RAW DATA AND CORRECTION CALCULATION",
    })
    blocks.append({
        "type": "para",
        "italic": True,
        "text": (
            "F_eff = F + counter timer correction + frequency generator correction; "
            "C_time = 1/F_eff - 1/F; D_std_corr = D_std + C_time; "
            "delta_t = D_uut - D_std_corr; relative = delta_t / setpoint nominal."
        ),
    })
    profile_txt = data.get("profile_txt") or {}
    tables = profile_txt.get("tables") or []
    if tables:
        keys = profile_txt.get("keys") or {}
        blocks.append({
            "type": "para",
            "text": f"Test frequency F = {_num(keys.get('freq'))} Hz",
        })
        for table in tables:
            columns = table.get("columns") or []
            labels = table.get("rows") or []
            blocks.append({
                "type": "para",
                "text": (
                    "Raw profile table: "
                    + " ".join([str(table.get("label_column") or "type"),
                                *[str(c) for c in columns]])
                ),
            })
            for row in labels:
                label = row.get(table.get("label_column") or "type", "-")
                values = " ".join(
                    str(row.get(column, "-")) for column in columns
                )
                blocks.append({"type": "para", "text": f"{label} {values}"})
            blocks.append({
                "type": "para",
                "italic": True,
                "text": (
                    "Standard duration = (end - start) / F seconds; "
                    "UUT clock = seconds, MM:SS.s, or H:MM:SS.ss."
                ),
            })
    groups = _display_groups(data)
    for point in result.get("points") or []:
        idx = point.get("index", "-")
        raw_point = points_in[idx - 1] if idx - 1 < len(points_in) else {}
        blocks.append({
            "type": "para", "bold": True,
            "spaceBefore": "6pt",
            "text": (
                f"2.{idx} Point {idx} - Set point {_num(point.get('setpoint'))} s; "
                f"F = {_num(point.get('frequency'))} Hz"
            ),
        })
        for corr in point.get("corrections") or []:
            blocks.append({
                "type": "para",
                "text": (
                    f"Correction {corr.get('function', '-')} ({corr.get('nomet', '-')}): "
                    f"{_num(corr.get('value'), 10)} Hz"
                ),
            })
        blocks.append({
            "type": "para",
            "text": (
                f"F_eff = {_num(point.get('frequency'))} + corrections = "
                f"{_num(point.get('f_eff'), 10)} Hz"
            ),
        })
        blocks.append({
            "type": "para",
            "text": (
                f"C_time = 1/{_num(point.get('f_eff'), 10)} - "
                f"1/{_num(point.get('frequency'))} = "
                f"{_num(point.get('time_correction_s'), 10)} s"
            ),
        })
        for side, label in (("uut", "UUT"), ("std", "Standard")):
            pairs = _measurement_pairs(raw_point.get(side))
            parts = []
            for pair in pairs:
                try:
                    start = float(pair.get("start"))
                    end = float(pair.get("end"))
                    parts.append(
                        f"start {_num(start)} s, end {_num(end)} s, "
                        f"duration {_num(end - start)} s"
                    )
                except (TypeError, ValueError):
                    parts.append(str(pair))
            blocks.append({
                "type": "para",
                "text": f"Raw data {label}: " + ("; ".join(parts) or "-"),
            })
        blocks.append({
            "type": "para",
            "text": (
                f"D_std_corr = D_std + C_time = {_num(point.get('std_mean_raw'))} + "
                f"({_num(point.get('time_correction_s'), 10)}) = "
                f"{_num(point.get('std_corrected'), 10)} s"
            ),
        })
        blocks.append({
            "type": "para",
            "text": (
                f"delta_t = D_uut - D_std_corr = {_num(point.get('uut_mean'))} - "
                f"{_num(point.get('std_corrected'), 10)} = "
                f"{_num(point.get('deviation'), 10)} s"
            ),
        })
        blocks.append({
            "type": "para",
            "text": (
                f"Relative accuracy = delta_t / setpoint = "
                f"{_num(point.get('deviation'), 10)} / {_num(point.get('setpoint'))} = "
                f"{_num(point.get('relative_accuracy'), 8)} = "
                f"{_num(point.get('relative_accuracy') * 100, 6)} %"
            ),
        })
        blocks.append({
            "type": "para",
            "text": (
                f"Absolute accuracy = relative x 60 = "
                f"{_num(point.get('relative_accuracy'), 8)} x 60 = "
                f"{_num(point.get('absolute_accuracy_s_per_min'), 6)} s/min"
            ),
        })
        relative = point.get("relative_accuracy") or 0.0
        for key, label, factor in (
            ("second", "seconds", 1.0),
            ("minute", "minutes", 60.0),
            ("hour", "hours", 3600.0),
        ):
            for sp in groups.get(key) or []:
                seconds = float(sp) * factor
                blocks.append({
                    "type": "para",
                    "text": (
                        f"Setpoint deviation {_num(sp)} {label} = relative x "
                        f"{_num(seconds)} s = {_num(relative * seconds, 8)} s"
                    ),
                })

    blocks.append({
        "type": "heading",
        "text": "3. UNCERTAINTY CALCULATION",
    })
    for point in result.get("points") or []:
        idx = point.get("index", "-")
        blocks.append({
            "type": "para", "bold": True, "spaceBefore": "6pt",
            "text": (
                f"3.{idx} Point {idx} - Set point "
                f"{_num(point.get('setpoint'))} s"
            ),
        })
        for cidx, comp in enumerate(point.get("components") or [], start=1):
            contribution = (comp.get("c") or 0.0) * (comp.get("ui") or 0.0)
            blocks.append({
                "type": "para",
                "text": (
                    f"({cidx}) {comp.get('name', '-')} [{comp.get('type', '-')}/"
                    f"{comp.get('distribution', '-')}]: ui = {_num(comp.get('ui'))} s; "
                    f"c = {_num(comp.get('c'))}; c x ui = {_num(contribution)} s; "
                    f"dof = {_num(comp.get('dof'))}"
                    + (f"; {comp.get('note')}" if comp.get("note") else "")
                ),
            })
        blocks.append({
            "type": "para",
            "text": (
                f"u_c = sqrt(sum((c_i x ui)^2)) = {_num(point.get('uc'))} s"
            ),
        })
        blocks.append({
            "type": "para",
            "text": (
                f"nu_eff = {_num(point.get('nu_eff'))}; "
                f"k = {_num(point.get('k'))}"
            ),
        })
        blocks.append({
            "type": "para",
            "text": (
                f"U = k x u_c = {_num(point.get('U_computed'))} s; "
                f"U report = {_num(point.get('U_report_2sf'))} s"
            ),
        })

    env = result.get("environment") or {}
    if env:
        blocks.append({
            "type": "heading",
            "text": "4. ENVIRONMENTAL UNCERTAINTY (SEPARATE)",
        })
        blocks.append({
            "type": "para", "italic": True,
            "text": "Environmental budget is not added to calibration u_c.",
        })
        for key in ("temperature", "humidity"):
            block = env.get(key)
            if not block:
                continue
            dec = block.get("decimals")
            readings = block.get("readings") or []
            raw = ", ".join(_format_number(x, dec) for x in readings) if dec is not None else ", ".join(str(x) for x in readings)
            blocks.append({
                "type": "para",
                "text": (
                    f"{key}: raw = {raw or '-'}; mean = {_num(block.get('mean'))}; "
                    f"U = {_num(block.get('U_report'))} "
                    f"{block.get('unit', '')}"
                ),
            })
    return {"blocks": blocks}
