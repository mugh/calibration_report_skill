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


def _durations(api, value, label):
    durations = []
    for index, pair in enumerate(_measurement_pairs(value), start=1):
        start = _as_float(api, pair.get("start"), f"{label}[{index}].start")
        end = _as_float(api, pair.get("end"), f"{label}[{index}].end")
        if start is None or end is None:
            raise ValueError(f"{label}[{index}]: start and end are required.")
        if end < start:
            raise ValueError(f"{label}[{index}]: end must be >= start.")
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
    points = data.get("points") or []
    if not points:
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
                if end < start:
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
    for index, point in enumerate(data.get("points") or [], start=1):
        try:
            frequency = float(point.get("frequency"))
            setpoint = float(point.get("setpoint"))
            uut_durations = _durations(api, point.get("uut"), "uut")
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
            (p for p in (data.get("points") or []) if p.get("anchor")),
            (data.get("points") or [])[0],
        )
        anchor_index = (data.get("points") or []).index(anchor) + 1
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
        profile_tokens.update({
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
        groups = data.get("display_setpoints") or {
            "second": [1, 30, 60], "minute": [10, 30, 60],
        }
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
    """Calculation evidence as paragraphs (no tables) for flexible text flow."""
    blocks = []
    uut = data.get("uut") or {}
    points_in = data.get("points") or []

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
    groups = data.get("display_setpoints") or {
        "second": [1, 30, 60], "minute": [10, 30, 60],
    }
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
