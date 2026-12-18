#!/usr/bin/env python3
"""Template registry: token/marker checks, locks, suggested TXT, previews.

A registered template lives at ``templates/<id>/template.tex`` next to
``template.lock.json`` and ``input.suggested.txt``.  Template locks are
separate from ``profile.lock.json`` and the core ``release.lock.json``.
Production rendering requires a matching template lock; development modes
(``KALIBRASI_TEMPLATE_DEV=1`` or ``KALIBRASI_DEV=1``) bypass the gate.
"""

import copy
import datetime
import difflib
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
TEMPLATES_DIR = os.path.join(ROOT, "templates")
BASE_TEMPLATE = os.path.join(ROOT, "assets", "base_template.tex")
PROFILES_DIR = os.path.join(ROOT, "profiles")
CACHE_DIR = os.path.join(ROOT, "cache", "preview")
TEMPLATE_FILE = "template.tex"
LOCK_FILE = "template.lock.json"
SUGGESTED_FILE = "input.suggested.txt"
TEMPLATE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
META_RE = re.compile(r"^%\s*kalibrasi-template:\s*(.*)$", re.M)
MARKER_RE = re.compile(r"\[\[([^\[\]\n]*)\]\]")
TOKEN_RE = re.compile(r"\{\{([A-Z0-9_]+)\}\}")
ANY_TOKEN_RE = re.compile(r"\{\{([^{}\n]*)\}\}")
RAW_ROW_RE = re.compile(r"^(?:S(?:10|[1-9])|U(?:10|[1-9])|RAW(?:10|[1-9]))$")

CORE_SCALARS = {
    "NOMET", "NAMA", "MEREK", "RANGE", "SETPOINT", "SN", "TIPE", "RESOLUSI",
    "REFERENSI", "ADDITIONAL_REFERENCE", "REFERENSI_TAMBAHAN", "ALAMAT",
    "PELANGGAN", "LOKASI", "TGL_TERIMA", "TGL_KAL", "TEKNISI", "APPROVER",
    "BESARAN", "INPUT_TYPE", "UNIT", "RESULT_LABEL", "SUHU", "RH", "SUHU_RAW",
    "SUHU_MEAN", "SUHU_U", "SUHU_UNIT", "SUHU_N", "SUHU_RES", "ENV_TEMP_RAW",
    "ENV_TEMP_MEAN", "ENV_TEMP_U", "ENV_TEMP_UNIT", "ENV_TEMP_N", "ENV_TEMP_RES",
    "RH_RAW", "RH_MEAN", "RH_U", "RH_UNIT", "RH_N", "RH_RES", "ENV_RH_RAW",
    "ENV_RH_MEAN", "ENV_RH_U", "ENV_RH_UNIT", "ENV_RH_N", "ENV_RH_RES",
    "BARO", "GRAV", "INSTRUMEN", "INSTRUMEN_KOREKSI", "INSTRUMEN_ENV",
    "STD_LIST", "PROSEDUR", "TOLERANSI", "CONFORMITY", "RULE", "FOOTNOTE",
    "SCOPE_NOTE", "ACCREDITATION_NOTE", "DOC_NO", "CERT_NO", "NO_CERT",
    "UUT_NO_CERT", "STD_NO_CERT", "LOGO",
}
CORE_ROW_SUFFIXES = {
    "NO", "SP", "MARK", "IN_SCOPE", "STD", "UUT", "CORR", "CSTD", "RES",
    "PCTERR", "PCTERR_SP", "PCTERR_STD", "PCTERR_UUT", "PCTRES",
    "PCTRES_SP", "PCTRES_STD", "PCTRES_UUT", "UNC", "TOL", "RESO",
    "STD_RAW", "UUT_RAW", "RAW_SIDE", "RAW_COUNT", "RAW_MEAN", "RAW_UNIT",
}
SECTION_EXTRA = {
    "ID", "LABEL", "QUANTITY", "UNIT", "STD_UNIT", "NO", "COUNT",
    "RESULT_MODE",
}


def software_version():
    path = os.path.join(ROOT, "VERSION")
    try:
        with open(path, encoding="utf-8") as handle:
            return handle.read().strip() or "unknown"
    except OSError:
        return "unknown"


def sha256_text(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _dev_env(env=None):
    target = dict(os.environ if env is None else env)
    target["KALIBRASI_DEV"] = "1"
    target["KALIBRASI_PROFILE_DEV"] = "1"
    target["KALIBRASI_TEMPLATE_DEV"] = "1"
    target["PYTHONIOENCODING"] = "utf-8"
    return target


def dev_mode():
    return (
        os.environ.get("KALIBRASI_TEMPLATE_DEV") == "1"
        or os.environ.get("KALIBRASI_DEV") == "1"
    )


def load_profile_manifest(profile):
    if not profile or profile == "general":
        return None
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", str(profile)):
        raise ValueError(f"invalid profile name: {profile!r}")
    path = os.path.join(PROFILES_DIR, str(profile), "profile.json")
    if not os.path.isfile(path):
        raise FileNotFoundError(f"profile not found: {profile}")
    with open(path, encoding="utf-8-sig") as handle:
        return json.load(handle)


def profile_spec(profile):
    manifest = load_profile_manifest(profile)
    scalars = set()
    row_groups = {}
    if manifest:
        tokens = manifest.get("tokens") or {}
        scalars = set((tokens.get("scalars") or {}).keys())
        for prefix, spec in (tokens.get("row_groups") or {}).items():
            row_groups[str(prefix)] = [str(f) for f in ((spec or {}).get("fields") or [])]
    return {
        "name": profile or "general",
        "manifest": manifest,
        "scalars": scalars,
        "row_groups": row_groups,
    }


def token_kind(token, spec):
    """Return (kind, reason). Kind is one of scalar/row/profile/... or unknown."""
    token = str(token)
    if token in CORE_SCALARS:
        return "scalar", ""

    def classify_base(base, allow_section_extra=False):
        if base in CORE_SCALARS:
            return "scalar", ""
        if allow_section_extra and base in SECTION_EXTRA:
            return "section_extra", ""
        match = re.fullmatch(r"R(\d+)_([A-Z0-9_]+)", base)
        if match:
            number = int(match.group(1))
            suffix = match.group(2)
            if number < 1 or number > 10:
                return None, "point row index must be 1..10"
            if suffix in CORE_ROW_SUFFIXES or RAW_ROW_RE.fullmatch(suffix):
                return "row", ""
            return None, f"unknown row suffix {suffix!r}"
        if base in spec["scalars"]:
            return "profile_scalar", ""
        for prefix, fields in spec["row_groups"].items():
            match = re.fullmatch(re.escape(prefix) + r"(\d+)_([A-Z0-9_]+)", base)
            if match:
                if int(match.group(1)) < 1:
                    return None, "row group index must be >= 1"
                if fields and match.group(2) not in fields:
                    return None, (
                        f"field {match.group(2)!r} is not documented for row "
                        f"group {prefix!r} (allowed: {', '.join(fields)})"
                    )
                return "profile_row", ""
        return None, "not registered in core or profile token registry"

    section = re.fullmatch(r"S(\d+)_(.+)", token)
    if section:
        if int(section.group(1)) < 1:
            return None, "section index must be >= 1"
        base_kind, reason = classify_base(
            section.group(2), allow_section_extra=True
        )
        if base_kind:
            return "section_" + base_kind, ""
        return None, reason
    kind, reason = classify_base(token, allow_section_extra=False)
    if kind:
        return kind, ""
    return None, reason


def known_token_names(spec):
    names = set(CORE_SCALARS) | set(SECTION_EXTRA) | set(spec["scalars"])
    names.update("R1_" + suffix for suffix in CORE_ROW_SUFFIXES)
    names.update({"R1_S1", "R1_U1", "R1_RAW1"})
    for prefix in spec["row_groups"]:
        names.add(f"{prefix}1_SP")
    return sorted(names)


def parse_meta_comment(source):
    match = META_RE.search(source)
    if not match:
        return {}
    result = {}
    for item in match.group(1).split():
        if "=" in item:
            key, value = item.split("=", 1)
            result[key.strip()] = value.strip()
    return result


def registry_id(template_path):
    path = os.path.abspath(str(template_path))
    if os.path.normcase(path) == os.path.normcase(os.path.abspath(BASE_TEMPLATE)):
        return "base"
    parent = os.path.dirname(path)
    if (
        os.path.normcase(os.path.dirname(parent))
        == os.path.normcase(os.path.abspath(TEMPLATES_DIR))
        and os.path.basename(path) == TEMPLATE_FILE
    ):
        return os.path.basename(parent)
    return None


def registry_template(tid):
    return os.path.join(TEMPLATES_DIR, tid, TEMPLATE_FILE)


def registry_suggested(tid):
    return os.path.join(TEMPLATES_DIR, tid, SUGGESTED_FILE)


def registry_lock_path(tid):
    return os.path.join(TEMPLATES_DIR, tid, LOCK_FILE)


def resolve_template_ref(ref):
    if ref == "base":
        return os.path.abspath(BASE_TEMPLATE)
    if os.path.isfile(ref):
        return os.path.abspath(ref)
    candidate = registry_template(ref)
    if os.path.isfile(candidate):
        return os.path.abspath(candidate)
    raise SystemExit(f"Template not found: {ref}")


def profile_templates_spec(profile):
    if not profile or profile == "general":
        return None
    manifest = load_profile_manifest(profile) or {}
    return manifest.get("templates")


def default_template_id(profile, presentation=None):
    """Return the manifest default template id for a profile."""
    if not profile or profile == "general":
        return "base"
    spec = profile_templates_spec(profile)
    if isinstance(spec, str) and spec:
        return spec
    if isinstance(spec, dict):
        variants = spec.get("variants") or {}
        if presentation and isinstance(variants, dict):
            item = variants.get(presentation)
            if isinstance(item, str) and item:
                return item
            if isinstance(item, dict):
                ref = item.get("template") or item.get("id")
                if ref:
                    return str(ref)
        default = spec.get("default")
        if default:
            return str(default)
    raise SystemExit(
        f"Profile {profile!r} has no default template registered in "
        f"profiles/{profile}/profile.json (templates.default); "
        "pass --template <id>."
    )


def runtime_template_ref(profile, requested=None, data_template=None,
                         presentation=None):
    """Pick CLI --template, input template key, or profile default."""
    if requested:
        return str(requested)
    if data_template:
        return str(data_template)
    return default_template_id(profile, presentation)


def read_lock(template_path):
    tid = registry_id(template_path)
    if tid in (None, "base"):
        return None
    path = registry_lock_path(tid)
    if not os.path.isfile(path):
        return None
    try:
        with open(path, encoding="utf-8-sig") as handle:
            return json.load(handle)
    except Exception:
        return {"_invalid": True}


def template_profile(template_path, override=None):
    if override:
        return str(override)
    path = os.path.abspath(template_path)
    try:
        with open(path, encoding="utf-8-sig") as handle:
            source = handle.read()
        meta = parse_meta_comment(source)
        if meta.get("profile"):
            return meta["profile"]
    except OSError:
        pass
    lock = read_lock(path)
    if isinstance(lock, dict) and not lock.get("_invalid") and lock.get("profile"):
        return str(lock["profile"])
    tid = registry_id(path)
    if tid not in (None, "base"):
        suggested = registry_suggested(tid)
        if os.path.isfile(suggested):
            try:
                with open(suggested, encoding="utf-8-sig") as handle:
                    for line in handle:
                        match = re.match(r"^\s*profile\s*:\s*(\S+)", line)
                        if match:
                            return match.group(1)
            except OSError:
                pass
    return "general"


def template_variant(template_path, override=None):
    if override:
        return str(override)
    path = os.path.abspath(template_path)
    lock = read_lock(path)
    if isinstance(lock, dict) and not lock.get("_invalid") and lock.get("variant"):
        return str(lock["variant"])
    try:
        with open(path, encoding="utf-8-sig") as handle:
            meta = parse_meta_comment(handle.read())
        if meta.get("variant"):
            return meta["variant"]
    except OSError:
        pass
    return "default"


def list_registry_ids():
    if not os.path.isdir(TEMPLATES_DIR):
        return []
    ids = []
    for name in sorted(os.listdir(TEMPLATES_DIR)):
        if TEMPLATE_ID_RE.fullmatch(name) and os.path.isfile(registry_template(name)):
            ids.append(name)
    return ids


# ---------------------------------------------------------------- verification

def verify_template(template_path, profile=None):
    """Return (ok, info). Production rejects unregistered or changed templates."""
    path = os.path.abspath(str(template_path))
    profile = profile or "general"
    if not os.path.isfile(path):
        return False, f"template file not found: {path}"
    if not path.lower().endswith(".tex"):
        return False, f"template must be a .tex file: {path}"
    tid = registry_id(path)
    if tid == "base":
        if profile == "general":
            return True, {"builtin": True, "id": "base", "profile": "general"}
        if dev_mode():
            return True, {
                "dev": True, "builtin": True, "id": "base",
                "profile": profile, "warning": "base template is for general profile",
            }
        return False, (
            "The built-in base template belongs to profile 'general'. "
            "Register a profile template with `python scripts/template.py new "
            f"<id> --profile {profile}`."
        )
    if tid is None:
        if dev_mode():
            return True, {"dev": True, "registered": False, "profile": profile}
        return False, (
            "Template is not registered in the template registry. Register and "
            "lock it with `python scripts/template.py new <id> --profile "
            f"{profile}` then `python scripts/template.py sync <id> --approver "
            '"<name>"`. Development only: KALIBRASI_TEMPLATE_DEV=1.'
        )
    lock = read_lock(path)
    if lock is None:
        if dev_mode():
            return True, {
                "dev": True, "registered": True, "locked": False,
                "id": tid, "profile": profile,
            }
        return False, (
            f"Template {tid!r} is not locked (missing {LOCK_FILE}). After "
            "`template.py check` passes and a human reviews it, run `python "
            f"scripts/template.py sync {tid} --approver \"<name>\"`. "
            "Development only: KALIBRASI_TEMPLATE_DEV=1."
        )
    if lock.get("_invalid"):
        return False, f"{LOCK_FILE} for template {tid!r} is not valid JSON."
    if lock.get("id") != tid:
        return False, f"template lock id {lock.get('id')!r} does not match {tid!r}."
    if not lock.get("approved_by"):
        return False, f"template lock for {tid!r} has no approver."
    if str(lock.get("profile")) != str(profile):
        if dev_mode():
            return True, {
                "dev": True, "id": tid, "profile": profile,
                "lock_profile": lock.get("profile"),
                "warning": "profile mismatch in development mode",
            }
        return False, (
            f"Template {tid!r} belongs to profile {lock.get('profile')!r}, "
            f"not {profile!r}."
        )
    if lock.get("checker_version") != software_version() and not dev_mode():
        return False, (
            f"Template {tid!r} was checked by version "
            f"{lock.get('checker_version')!r}, current version is "
            f"{software_version()!r}; re-run `template.py sync {tid}` and "
            "re-approve."
        )
    digest = sha256_file(path)
    if lock.get("template_sha256") != digest:
        if dev_mode():
            return True, {
                "dev": True, "id": tid, "profile": profile,
                "template_sha256": digest,
                "warning": "template hash changed in development mode",
            }
        return False, (
            f"Template {tid!r} changed after it was locked. Re-run check and "
            f"`template.py sync {tid} --approver \"<name>\"`."
        )
    return True, {
        "registered": True,
        "locked": True,
        "id": tid,
        "profile": lock.get("profile"),
        "variant": lock.get("variant"),
        "template_sha256": digest,
        "checker_version": lock.get("checker_version"),
        "approved_by": lock.get("approved_by"),
        "approved_at": lock.get("approved_at"),
    }


# ---------------------------------------------------------------- sample data

def _read_json(path):
    with open(path, encoding="utf-8-sig") as handle:
        return json.load(handle)


def _as_multisection(data):
    if data.get("sections"):
        return copy.deepcopy(data)
    out = copy.deepcopy(data)
    sec = {}
    for key in ("id", "label", "quantity", "unit", "resolusi", "input_type",
                "range", "result_mode", "correction_method", "conversion",
                "components", "cmc", "conformity", "tolerance", "footnote"):
        if key in out:
            sec[key] = copy.deepcopy(out.pop(key))
    if "points" in out:
        sec["points"] = copy.deepcopy(out.pop("points"))
    sec.setdefault("id", "section-1")
    sec.setdefault("label", "Section 1")
    sec2 = copy.deepcopy(sec)
    sec2["id"] = str(sec.get("id", "section")) + "-2"
    sec2["label"] = str(sec.get("label", "Section")) + " 2"
    out["sections"] = [sec, sec2]
    return out


def _profile_has_compute_hook(profile):
    if not profile or profile == "general":
        return False
    manifest = load_profile_manifest(profile) or {}
    hooks = manifest.get("hooks") or {}
    return isinstance(hooks, dict) and "compute" in (hooks.get("functions") or [])


def load_sample_data(profile, needs_multi=False):
    profile = profile or "general"
    if profile == "general":
        name = "input.multisection.json" if needs_multi else "input.example.json"
        path = os.path.join(ROOT, "examples", name)
        if not os.path.isfile(path):
            raise FileNotFoundError(f"sample input not found: {path}")
        return _read_json(path), path
    tests = os.path.join(PROFILES_DIR, profile, "tests")
    if not os.path.isdir(tests):
        raise FileNotFoundError(f"profile {profile!r} has no tests/ sample input")
    wants_multi = needs_multi and not _profile_has_compute_hook(profile)
    if wants_multi:
        for name in ("input.multisection.json", "input.multi.json"):
            path = os.path.join(tests, name)
            if os.path.isfile(path):
                data = _read_json(path)
                if not data.get("sections"):
                    data = _as_multisection(data)
                data.setdefault("profile", profile)
                return data, path
    preferred = os.path.join(tests, "input.example.json")
    candidates = [preferred] if os.path.isfile(preferred) else [
        os.path.join(tests, name) for name in sorted(os.listdir(tests))
        if name.endswith(".json") and "expected" not in name
    ]
    if not candidates:
        raise FileNotFoundError(f"profile {profile!r} has no sample input JSON")
    data = _read_json(candidates[0])
    if wants_multi and not data.get("sections"):
        data = _as_multisection(data)
    data.setdefault("profile", profile)
    return data, candidates[0]


# ---------------------------------------------------------------- suggested TXT

def _clean_text(text):
    return re.sub(r"[\r\n]+", " ", str(text)).strip()


TOKEN_TXT_KEYS = {
    "NOMET": ("id",),
    "NAMA": ("nama",),
    "MEREK": ("merek",),
    "TIPE": ("tipe",),
    "SN": ("sn",),
    "RANGE": ("range",),
    "RESOLUSI": ("res",),
    "REFERENSI": ("ref",),
    "ADDITIONAL_REFERENCE": ("add",),
    "REFERENSI_TAMBAHAN": ("add",),
    "ALAMAT": ("alamat",),
    "PELANGGAN": ("pelanggan",),
    "LOKASI": ("lokasi",),
    "TGL_TERIMA": ("trm",),
    "TGL_KAL": ("tgl",),
    "TEKNISI": ("tek",),
    "APPROVER": ("app",),
    "CERT_NO": ("cert_no",),
    "NO_CERT": ("cert_no",),
    "UUT_NO_CERT": ("no_cer",),
    "PROSEDUR": ("prosedur",),
    "DOC_NO": ("doc_no",),
    "FOOTNOTE": ("footnote",),
    "BARO": ("baro",),
    "GRAV": ("grav",),
    "BESARAN": ("quantity",),
    "QUANTITY": ("quantity",),
    "INPUT_TYPE": ("input_type",),
    "UNIT": ("unit",),
    "STD_LIST": ("std",),
    "INSTRUMEN": ("std",),
    "INSTRUMEN_KOREKSI": ("std",),
    "INSTRUMEN_ENV": ("env_alat",),
    "STD_NO_CERT": ("std",),
    "TOLERANSI": ("tol",),
    "CONFORMITY": ("tol",),
    "RULE": ("tol",),
}
SECTION_TXT_KEYS = {
    "id", "res", "range", "unit", "quantity", "input_type",
    "result_mode", "correction_method", "conversion", "components",
    "cmc", "tol", "footnote", "std", "env_alat",
}
TOOL_KEY_ORDER = (
    "id", "nama", "merek", "tipe", "sn", "range", "lokasi", "pelanggan",
    "alamat", "trm", "tgl", "tek", "app", "ref", "add", "cert_no", "no_cer",
    "prosedur", "doc_no", "footnote", "baro", "grav", "suhu", "suhu_unit",
    "suhu_res", "suhu_cert_u", "suhu_cert_k", "rh", "rh_unit", "rh_res",
    "rh_cert_u", "rh_cert_k", "std", "env_alat", "components", "tol",
    "presentation", "points", "display_setpoints",
)
SECTION_KEY_ORDER = (
    "id", "res", "range", "unit", "quantity", "input_type", "result_mode",
    "correction_method", "conversion", "components", "cmc", "tol",
    "footnote", "std", "env_alat",
)
SKELETON_OUT_KEYS = {
    "id": "id",
    "nama": "name",
    "merek": "manufacturer",
    "tipe": "type",
    "sn": "serial_number",
    "range": "range",
    "res": "resolution",
    "lokasi": "location",
    "pelanggan": "customer",
    "alamat": "address",
    "trm": "received_date",
    "tgl": "calibration_date",
    "tek": "technician",
    "app": "approver",
    "ref": "reference",
    "add": "additional_reference",
    "cert_no": "certificate_no",
    "no_cer": "instrument_no_cert",
    "prosedur": "procedure",
    "doc_no": "document_no",
    "footnote": "footnote",
    "baro": "barometer",
    "grav": "gravitation",
    "suhu": "temperature",
    "suhu_unit": "env_t_unit",
    "suhu_res": "env_t_res",
    "suhu_cert_u": "env_t_cert_u",
    "suhu_cert_k": "env_t_cert_k",
    "rh": "humidity",
    "rh_unit": "env_rh_unit",
    "rh_res": "env_rh_res",
    "rh_cert_u": "env_rh_cert_u",
    "rh_cert_k": "env_rh_cert_k",
    "std": "standard",
    "env_alat": "environment_standard",
    "components": "components",
    "tol": "tolerance",
    "unit": "unit",
    "quantity": "quantity",
    "input_type": "input_type",
    "result_mode": "result_mode",
    "correction_method": "correction_method",
    "conversion": "conversion",
    "cmc": "cmc",
    "presentation": "presentation",
    "points": "points",
    "display_setpoints": "display_setpoints",
}
KEY_NOTES = {
    "std": "list of standards + corrections; see references/txt-format.md",
    "env_alat": "environment recorder standards; see references/txt-format.md",
    "components": "uncertainty components; see references/txt-format.md",
    "tol": "numeric tolerance, or '5% of setpoint'",
    "points": "measurement points per profile; see references/txt-format.md",
    "display_setpoints": "display setpoints per profile",
}


def _out_key(key):
    return SKELETON_OUT_KEYS.get(key, key)


def _profile_defaults(profile, spec):
    manifest = spec.get("manifest") or {}
    defaults = dict(manifest.get("defaults") or {})
    presentation = manifest.get("presentation") or {}
    if isinstance(presentation, dict) and presentation.get("default"):
        defaults.setdefault("presentation", presentation["default"])
    if not profile or profile == "general":
        base = {
            "result_mode": "deviation",
            "correction_method": "linear",
            "unit": "deg C",
            "quantity": "Temperature",
        }
        base.update(defaults)
        defaults = base
    return defaults


def _default_order():
    return (
        "result_mode", "correction_method", "unit", "quantity", "input_type",
        "presentation",
    )


def _skeleton_from_tokens(source, tokens, markers, profile, spec,
                          template_id, variant):
    profile = profile or "general"
    manifest = spec.get("manifest") or {}
    defaults = _profile_defaults(profile, spec)
    labeled = []
    for token in tokens:
        match = re.match(r"S(\d+)_(.+)$", token)
        if match:
            labeled.append((match.group(2), True))
        else:
            labeled.append((token, False))
    use_sections = profile == "general" and bool(
        markers.get("uses_section_tokens") or markers.get("needs_multi_section")
    )
    tool_keys = []
    section_keys = []

    def add_key(target, key):
        if key not in target:
            target.append(key)

    has_rows = any(re.match(r"R\d+_", base) for base, _ in labeled)
    has_profile_rows = any(
        re.match(re.escape(prefix) + r"\d+_", token)
        for token in tokens
        for prefix in spec.get("row_groups", {})
    )
    has_env_t = False
    has_env_rh = False

    for base, in_section in labeled:
        if base.startswith("S") and re.match(r"^S\d+_", base):
            continue
        if re.match(r"R\d+_", base):
            continue
        key = None
        special = None
        if base in TOKEN_TXT_KEYS:
            if profile == "time" and base in ("REFERENSI", "PROSEDUR"):
                keys = ("prosedur",)
            else:
                keys = TOKEN_TXT_KEYS[base]
            key = keys[0]
        elif base.startswith("SUHU") or base.startswith("ENV_TEMP"):
            has_env_t = True
            key = "suhu"
            if base.endswith("_UNIT"):
                key = "suhu_unit"
            elif base.endswith("_RES"):
                key = "suhu_res"
            elif base.endswith("_U"):
                add_key(tool_keys, "suhu_cert_u")
                add_key(tool_keys, "suhu_cert_k")
                special = "suhu_cert"
            elif base.endswith("_N"):
                key = "suhu"
        elif base.startswith("RH") or base.startswith("ENV_RH"):
            has_env_rh = True
            key = "rh"
            if base.endswith("_UNIT"):
                key = "rh_unit"
            elif base.endswith("_RES"):
                key = "rh_res"
            elif base.endswith("_U"):
                add_key(tool_keys, "rh_cert_u")
                add_key(tool_keys, "rh_cert_k")
                special = "rh_cert"
            elif base.endswith("_N"):
                key = "rh"
        if not key:
            continue
        if special:
            continue
        if use_sections and in_section and key in SECTION_TXT_KEYS:
            add_key(section_keys, key)
        elif use_sections and key in ("unit", "quantity", "input_type", "res"):
            # Section-specific value tokens still belong under [S] when the
            # template is multi-section, even if written as a scalar token.
            add_key(section_keys, key)
        else:
            add_key(tool_keys, key)

    # Profile compute hooks (e.g. time) use structured points and standards.
    structured_profile = bool(
        profile != "general" and _profile_has_compute_hook(profile)
    )
    if profile == "general":
        add_key(tool_keys, "id")
        if "res" not in section_keys:
            add_key(tool_keys, "res")
        add_key(tool_keys, "std")
        add_key(tool_keys, "components")
        if "tol" in tool_keys or "tol" in section_keys:
            pass
        elif any(
            re.search(r"TOL$", base) or base in ("TOLERANSI", "CONFORMITY", "RULE")
            for base, _ in labeled
        ):
            add_key(tool_keys, "tol")
        if use_sections:
            add_key(section_keys, "id")
    else:
        add_key(tool_keys, "id")
        add_key(tool_keys, "std")
        add_key(tool_keys, "components")
        if structured_profile:
            add_key(tool_keys, "points")
            if has_profile_rows:
                add_key(tool_keys, "display_setpoints")
            if "tol" not in tool_keys and "tol" not in section_keys:
                add_key(tool_keys, "tol")

    # Order the collected keys.
    tool_order = [k for k in TOOL_KEY_ORDER if k in tool_keys]
    tool_order += [k for k in tool_keys if k not in tool_order]
    section_order = [k for k in SECTION_KEY_ORDER if k in section_keys]
    section_order += [k for k in section_keys if k not in section_order]

    lines = [
        f"# TXT input guide: {template_id} "
        f"(profile {profile}, variant {variant})",
        "# Replace every <...> with real data. Lines starting with # are comments.",
        "# Keys below are required by this template; optional keys are at the end.",
        "# Required order: global keys -> optional [G] -> [T] -> [S] -> data table.",
        "# [T] = one tool = one PDF; [S] = function/range within the same tool.",
        "",
        "# ===== GLOBAL (applies to all [G]/[T]/[S]) =====",
        f"profile: {profile}",
    ]
    for key in _default_order():
        if key in defaults and defaults[key] not in (None, ""):
            if use_sections and key in section_order:
                continue
            lines.append(f"{_out_key(key)}: {_clean_text(defaults[key])}")
    lines.extend([
        "",
        "# ===== [G] GROUP / BATCH (optional) =====",
        "# [G <batch name>]",
        "# global keys can be overridden here; a new [G] resets to global defaults",
        "",
        "# ===== [T] TOOL (required; one [T] = one PDF) =====",
        "[T <tool id>]",
    ])
    for key in tool_order:
        out_key = _out_key(key)
        if key in ("std", "components", "tol", "points", "display_setpoints", "env_alat"):
            note = KEY_NOTES.get(key)
            if note:
                lines.append(f"# {out_key}: {note}")
            lines.append(f"{out_key}: <value>")
        elif key in defaults and key in (
            "result_mode", "correction_method", "unit", "quantity",
            "input_type", "presentation",
        ):
            continue
        else:
            lines.append(f"{out_key}: <value>")

    if use_sections:
        lines.extend([
            "",
            "# ===== [S] SECTION / FUNCTION =====",
            "# Template uses section blocks/tokens; duplicate [S] per function/range.",
            "[S <section name>]",
        ])
        if not section_order:
            section_order = ["id", "res", "unit", "quantity"]
        for key in section_order:
            note = KEY_NOTES.get(key)
            out_key = _out_key(key)
            if note:
                lines.append(f"# {out_key}: {note}")
            lines.append(f"{out_key}: <value>")
        lines.extend([
            "",
            "# Raw data table: sp = setpoint; inst = instrument reading; std = standard reading.",
            "# inst/std columns may repeat: inst1 inst2 ..., std1 std2 std3 ...",
            "# One row = one point; column count must match the header.",
            "sp inst std1 std2",
            "<value> <value> <value> <value>",
        ])
    elif structured_profile:
        pass
    else:
        lines.extend([
            "",
            "# Raw data table: sp = setpoint; inst = instrument reading; std = standard reading.",
            "# inst/std columns may repeat: inst1 inst2 ..., std1 std2 std3 ...",
            "# One row = one point; column count must match the header.",
            "sp inst std1 std2",
            "<value> <value> <value> <value>",
        ])
        for key in section_order:
            if key in tool_order:
                continue
            if key in ("unit", "quantity", "result_mode", "correction_method"):
                continue
            note = KEY_NOTES.get(key)
            out_key = _out_key(key)
            if note:
                lines.append(f"# {out_key}: {note}")
            lines.append(f"{out_key}: <value>")

    optional = []
    for key in ("cmc", "conversion", "env_alat", "logo_file", "options", "footnote"):
        if key not in tool_order and key not in section_order and key not in defaults:
            optional.append(key)
    if has_env_t:
        optional.extend(["suhu_unit", "suhu_res", "suhu_cert_u", "suhu_cert_k"])
    if has_env_rh:
        optional.extend(["rh_unit", "rh_res", "rh_cert_u", "rh_cert_k"])
    optional = [key for key in optional if key not in tool_order]
    if optional:
        lines.append("")
        lines.append("# Optional keys (fill if needed):")
        current = "#  "
        names = [_out_key(key) for key in optional]
        for index, key in enumerate(names):
            piece = key + ("," if index < len(names) - 1 else "")
            if len(current) + len(piece) + 1 > 78:
                lines.append(current.rstrip())
                current = "#  " + piece + " "
            else:
                current += piece + " "
        if current.strip() != "#":
            lines.append(current.rstrip())
    return "\n".join(lines) + "\n"


def suggested_txt(template_path, profile=None, template_id=None, variant=None):
    """Build a fill-in TXT guidance skeleton for a template."""
    path = os.path.abspath(str(template_path))
    import render as render_mod
    source = render_mod.load_template(path)
    profile = profile or template_profile(path)
    spec = profile_spec(profile)
    tokens, markers, _issues = inspect_template_source(source, spec)
    template_id = template_id or registry_id(path) or os.path.basename(path)
    variant = variant or template_variant(path)
    return _skeleton_from_tokens(
        source, tokens, markers, profile, spec, template_id, variant
    )


# ---------------------------------------------------------------- template checks

def _doc_errors(source):
    issues = []
    if not re.search(r"\\documentclass\b", source):
        issues.append({
            "severity": "error", "code": "missing_document_class",
            "message": "Template is missing \\documentclass; provide a complete LaTeX document.",
        })
    if "\\begin{document}" not in source:
        issues.append({
            "severity": "error", "code": "missing_begin_document",
            "message": "Template is missing \\begin{document}.",
        })
    if "\\end{document}" not in source:
        issues.append({
            "severity": "error", "code": "missing_end_document",
            "message": "Template is missing \\end{document}.",
        })
    return issues


def inspect_template_source(source, spec):
    """Validate tokens/markers; return tokens, markers summary, issues."""
    issues = []
    tokens = sorted(set(TOKEN_RE.findall(source)))
    for raw_match in ANY_TOKEN_RE.finditer(source):
        raw_token = raw_match.group(1)
        if not re.fullmatch(r"[A-Z0-9_]+", raw_token):
            issues.append({
                "severity": "error",
                "code": "malformed_token",
                "token": raw_token,
                "message": (
                    f"placeholder {{{{{raw_token}}}}} must use uppercase "
                    "letters, digits, and underscores only."
                ),
            })
    if source.count("{{") != len(list(ANY_TOKEN_RE.finditer(source))):
        issues.append({
            "severity": "error",
            "code": "malformed_token",
            "message": "Unbalanced '{{' / '}}' placeholder syntax.",
        })
    for token in tokens:
        kind, reason = token_kind(token, spec)
        if kind:
            continue
        item = {
            "severity": "error",
            "code": "unknown_token",
            "token": token,
            "message": f"token {{{{{token}}}}} is not registered: {reason}",
        }
        close = difflib.get_close_matches(token, known_token_names(spec), n=1)
        if close:
            item["suggestion"] = close[0]
        issues.append(item)

    markers = [item.group(1) for item in MARKER_RE.finditer(source)]
    if source.count("[[") != len(markers) or source.count("]]") != len(markers):
        issues.append({
            "severity": "error", "code": "malformed_marker",
            "message": "Unbalanced or malformed [[...]] marker syntax.",
        })
    allowed_simple = {"SECTION_BEGIN", "SECTION_END", "ROWS_BEGIN", "ROWS_END"}
    stack = []
    row_groups = []
    for marker in markers:
        if marker in allowed_simple:
            name = marker
        elif marker.startswith("ROWS_BEGIN:"):
            group = marker.split(":", 1)[1]
            if group == "R":
                name = "ROWS_BEGIN"
            elif group in spec["row_groups"]:
                name = "ROWS_BEGIN"
                row_groups.append(group)
            else:
                issues.append({
                    "severity": "error",
                    "code": "unknown_row_group",
                    "marker": marker,
                    "message": (
                        f"{marker} refers to row group {group!r}, which is not "
                        "documented in the profile tokens.row_groups registry."
                    ),
                })
                continue
        else:
            issues.append({
                "severity": "error",
                "code": "unknown_marker",
                "marker": marker,
                "message": f"marker [[{marker}]] is not registered.",
            })
            continue
        if name == "SECTION_BEGIN":
            if stack:
                issues.append({
                    "severity": "error", "code": "nested_section_block",
                    "message": "[[SECTION_BEGIN]] cannot be nested inside another block.",
                })
            stack.append("section")
        elif name == "SECTION_END":
            if not stack or stack[-1] != "section":
                issues.append({
                    "severity": "error", "code": "unbalanced_section_markers",
                    "message": "[[SECTION_END]] has no matching [[SECTION_BEGIN]].",
                })
            else:
                stack.pop()
        elif name == "ROWS_BEGIN":
            if "rows" in stack:
                issues.append({
                    "severity": "error", "code": "nested_row_block",
                    "message": "[[ROWS_BEGIN]] cannot be nested.",
                })
            stack.append("rows")
            if not marker.startswith("ROWS_BEGIN:"):
                row_groups.append("R")
        elif name == "ROWS_END":
            if not stack or stack[-1] != "rows":
                issues.append({
                    "severity": "error", "code": "unbalanced_row_markers",
                    "message": "[[ROWS_END]] has no matching [[ROWS_BEGIN]].",
                })
            else:
                stack.pop()
    if stack:
        code = "unbalanced_section_markers" if "section" in stack else "unbalanced_row_markers"
        issues.append({
            "severity": "error", "code": code,
            "message": "Unclosed template block marker(s); every BEGIN needs an END.",
        })

    import render as render_mod  # local import avoids a circular module load
    section_blocks = list(render_mod.SECTION_BLOCK_RE.finditer(source))
    section_begin_count = source.count("[[SECTION_BEGIN]]")
    section_end_count = source.count("[[SECTION_END]]")
    if section_begin_count != section_end_count or (
        section_begin_count and len(section_blocks) != section_begin_count
    ):
        if not any(item["code"] == "unbalanced_section_markers" for item in issues):
            issues.append({
                "severity": "error", "code": "unbalanced_section_markers",
                "message": "Incomplete or out-of-order [[SECTION_BEGIN]]/[[SECTION_END]] blocks.",
            })
    for block in section_blocks:
        content = block.group(1)
        if not content.strip():
            issues.append({
                "severity": "error", "code": "empty_section_block",
                "message": "A [[SECTION_BEGIN]] block is empty.",
            })
        for token in TOKEN_RE.findall(content):
            match = re.match(r"S(\d+)_", token)
            if match and match.group(1) != "1":
                issues.append({
                    "severity": "error", "code": "section_block_token_prefix",
                    "token": token,
                    "message": (
                        "Tokens inside [[SECTION_BEGIN]] blocks must use S1_ "
                        f"(bare row tokens are auto-prefixed); got {token}."
                    ),
                })

    row_blocks = list(render_mod.ROWS_BLOCK_RE.finditer(source))
    row_begin_count = source.count("[[ROWS_BEGIN")
    if row_begin_count != source.count("[[ROWS_END]]") or len(row_blocks) != row_begin_count:
        if not any(item["code"] == "unbalanced_row_markers" for item in issues):
            issues.append({
                "severity": "error", "code": "unbalanced_row_markers",
                "message": "Incomplete or out-of-order [[ROWS_BEGIN...]]/[[ROWS_END]] blocks.",
            })
    for block in row_blocks:
        group = block.group(1) or "R"
        block_tokens = TOKEN_RE.findall(block.group(2))
        if group == "R":
            pattern = re.compile(r"^(?:S\d+_)?R1_[A-Z0-9_]+$")
        else:
            pattern = re.compile(
                r"^(?:S\d+_)?(?:S\d+_)?"
                + re.escape(group) + r"1_[A-Z0-9_]+$"
            )
        if not any(pattern.match(token) for token in block_tokens):
            issues.append({
                "severity": "error", "code": "row_block_missing_first",
                "message": (
                    "Row block [[ROWS_BEGIN"
                    + ("" if group == "R" else ":" + group)
                    + "]] needs a "
                    + ("{{R1_...}}" if group == "R" else "{{" + group + "1_...}}")
                    + " placeholder."
                ),
            })

    uses_section_tokens = any(re.match(r"S\d+_", token) for token in tokens)
    needs_multi = bool(section_blocks) or any(
        re.match(r"S(?:[2-9]|[1-9]\d+)_", token) for token in tokens
    )
    markers_info = {
        "section_begin": section_begin_count,
        "section_end": section_end_count,
        "section_blocks": len(section_blocks),
        "row_begin": row_begin_count,
        "row_end": source.count("[[ROWS_END]]"),
        "row_blocks": row_blocks_count(row_blocks),
        "row_groups": sorted(set(row_groups)),
        "uses_section_tokens": uses_section_tokens,
        "needs_multi_section": needs_multi,
    }
    return tokens, markers_info, issues


def row_blocks_count(row_blocks):
    return len(row_blocks)


def _compute_sample(sample_data):
    import compute
    old = {k: os.environ.get(k) for k in (
        "KALIBRASI_DEV", "KALIBRASI_PROFILE_DEV", "KALIBRASI_TEMPLATE_DEV",
    )}
    os.environ.update(_dev_env())
    try:
        return compute.compute(copy.deepcopy(sample_data))
    finally:
        for key, value in old.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def _render_sample(template_path, sample_data, pdf_path, timeout=300):
    """Run render.py against a computed sample; return (json, stderr)."""
    work = tempfile.mkdtemp(prefix="kalibrasi_render_")
    try:
        result = _compute_sample(sample_data)
        if not result.get("ok"):
            return None, "sample input blocked: " + json.dumps(
                result.get("blockers", []), ensure_ascii=False
            )
        input_path = os.path.join(work, "input.json")
        result_path = os.path.join(work, "result.json")
        with open(input_path, "w", encoding="utf-8") as handle:
            json.dump(sample_data, handle, ensure_ascii=False, indent=2)
        with open(result_path, "w", encoding="utf-8") as handle:
            json.dump(result, handle, ensure_ascii=False, indent=2)
        cmd = [
            sys.executable, os.path.join(HERE, "render.py"),
            "--input", input_path, "--result", result_path,
            "--out", pdf_path, "--template", template_path,
        ]
        proc = subprocess.run(
            cmd, cwd=ROOT, env=_dev_env(), capture_output=True,
            text=True, encoding="utf-8", errors="replace", timeout=timeout,
        )
        if proc.returncode != 0:
            return None, (proc.stderr or proc.stdout or "").strip()
        try:
            return json.loads(proc.stdout), proc.stderr or ""
        except json.JSONDecodeError:
            return None, "render did not return JSON: " + (proc.stdout or "")[:400]
    except subprocess.TimeoutExpired:
        return None, f"render timed out after {timeout}s"
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _registry_suggested_status(tid, generated_text):
    path = registry_suggested(tid)
    if not os.path.isfile(path):
        return "missing", None
    try:
        with open(path, encoding="utf-8-sig") as handle:
            current = handle.read()
    except OSError:
        return "missing", None
    return ("current" if current == generated_text else "outdated"), sha256_text(current)


def check_template_file(template_path, profile=None, variant=None,
                        compile_check=True, check_suggested=True,
                        ignore_existing_lock=False):
    """Run the full template check and return a JSON-serializable report."""
    template_path = os.path.abspath(str(template_path))
    tid = registry_id(template_path)
    inferred_profile = template_profile(template_path, profile)
    variant = template_variant(template_path, variant)
    report = {
        "ok": False,
        "template": template_path,
        "id": tid,
        "profile": inferred_profile,
        "variant": variant,
        "checker_version": software_version(),
        "template_sha256": None,
        "tokens": [],
        "token_count": 0,
        "markers": {},
        "issues": [],
        "warnings": [],
        "latex": None,
        "leftover_tokens": [],
        "suggested_sha256": None,
        "suggested_status": None,
        "locked": False,
    }
    issues = report["issues"]
    warnings = report["warnings"]

    if not os.path.isfile(template_path):
        issues.append({
            "severity": "error", "code": "missing_template",
            "message": f"Template not found: {template_path}",
        })
        return report
    if not template_path.lower().endswith(".tex"):
        issues.append({
            "severity": "error", "code": "not_tex",
            "message": "Template must be a .tex file; DOCX templates are rejected.",
        })
        return report
    report["template_sha256"] = sha256_file(template_path)

    try:
        spec = profile_spec(inferred_profile)
    except Exception as exc:
        issues.append({
            "severity": "error", "code": "profile_missing",
            "message": f"Profile {inferred_profile!r} is not available: {exc}",
        })
        return report

    import render as render_mod
    try:
        source = render_mod.load_template(template_path)
    except BaseException as exc:
        issues.append({
            "severity": "error", "code": "read_error",
            "message": f"Could not read template: {exc}",
        })
        return report
    issues.extend(_doc_errors(source))
    tokens, markers, marker_issues = inspect_template_source(source, spec)
    report["tokens"] = tokens
    report["token_count"] = len(tokens)
    report["markers"] = markers
    issues.extend(marker_issues)

    lock = read_lock(template_path)
    if tid not in (None, "base"):
        if lock is None:
            report["locked"] = False
            warnings.append({
                "severity": "warning", "code": "template_unlocked",
                "message": (
                    "Template has no template.lock.json yet; run "
                    f"`template.py sync {tid} --approver \"<name>\"` after review."
                ),
            })
        elif lock.get("_invalid"):
            issues.append({
                "severity": "error", "code": "invalid_lock",
                "message": "template.lock.json is not valid JSON.",
            })
        else:
            report["locked"] = bool(lock.get("approved_by"))
            if not lock.get("approved_by"):
                issues.append({
                    "severity": "error", "code": "missing_approver",
                    "message": (
                        f"{LOCK_FILE} has no approved_by; a human must approve "
                        "the template with `template.py sync <id> --approver "
                        "\"<name>\"`."
                    ),
                })
            meta = parse_meta_comment(source)
            if not ignore_existing_lock:
                if meta.get("profile") and lock.get("profile") != meta.get("profile"):
                    issues.append({
                        "severity": "error", "code": "profile_mismatch",
                        "message": (
                            f"Lock profile {lock.get('profile')!r} differs from the "
                            f"template header profile {meta.get('profile')!r}."
                        ),
                    })
                if lock.get("checker_version") != software_version():
                    issues.append({
                        "severity": "error", "code": "stale_checker_version",
                        "message": (
                            f"Lock was produced by checker {lock.get('checker_version')!r}; "
                            f"current version is {software_version()!r}."
                        ),
                    })
                if lock.get("template_sha256") != report["template_sha256"]:
                    issues.append({
                        "severity": "error", "code": "template_hash_mismatch",
                        "message": (
                            "Template changed after lock; re-run sync with approval."
                        ),
                    })
                if lock.get("tokens") is not None and lock.get("tokens") != tokens:
                    issues.append({
                        "severity": "error", "code": "token_list_mismatch",
                        "message": (
                            f"Locked token list differs from the current "
                            "template tokens; re-run sync with approval."
                        ),
                    })

    sample_data = None
    try:
        sample_data, sample_path = load_sample_data(
            inferred_profile, markers["needs_multi_section"]
        )
    except Exception as exc:
        issues.append({
            "severity": "error", "code": "sample_missing",
            "message": f"Could not load sample input for {inferred_profile!r}: {exc}",
        })

    try:
        suggested = suggested_txt(
            template_path, profile=inferred_profile, template_id=tid,
            variant=variant,
        )
        report["suggested_sha256"] = sha256_text(suggested)
        report["suggested_lines"] = len(suggested.splitlines())
    except BaseException as exc:
        suggested = None
        issues.append({
            "severity": "error", "code": "suggested_input_invalid",
            "message": f"Could not generate {SUGGESTED_FILE}: {exc}",
        })

    if suggested is not None and check_suggested and tid not in (None, "base"):
        status, current_sha = _registry_suggested_status(tid, suggested)
        report["suggested_status"] = status
        report["suggested_path"] = registry_suggested(tid)
        if status == "missing":
            issues.append({
                "severity": "error", "code": "suggested_input_missing",
                "message": (
                    f"Missing {SUGGESTED_FILE}; run `template.py sync {tid}`."
                ),
            })
        elif status == "outdated":
            issues.append({
                "severity": "error", "code": "suggested_input_outdated",
                "message": (
                    f"{SUGGESTED_FILE} differs from the template/guide; run "
                    f"`template.py sync {tid}`."
                ),
            })
        if (
            not ignore_existing_lock
            and lock
            and not lock.get("_invalid")
            and lock.get("suggested_sha256")
        ):
            if lock.get("suggested_sha256") != report["suggested_sha256"]:
                issues.append({
                    "severity": "error", "code": "suggested_hash_mismatch",
                    "message": (
                        "Locked suggested-input hash differs from the current "
                        "template guide; re-run sync with approval."
                    ),
                })

    if sample_data is not None:
        structural_error = any(
            item["severity"] == "error"
            and item["code"] in (
                "missing_document_class", "missing_begin_document",
                "missing_end_document", "malformed_marker",
                "unbalanced_section_markers", "unbalanced_row_markers",
                "nested_section_block", "nested_row_block",
                "section_block_token_prefix", "row_block_missing_first",
                "unknown_row_group",
            )
            for item in issues
        )
        if compile_check and not structural_error:
            work = tempfile.mkdtemp(prefix="kalibrasi_check_")
            pdf_path = os.path.join(work, "check.pdf")
            try:
                rendered, stderr = _render_sample(
                    template_path, sample_data, pdf_path
                )
                if rendered is None:
                    issues.append({
                        "severity": "error", "code": "compile_error",
                        "message": stderr[:2000] if stderr else "render/compile failed",
                    })
                else:
                    latex = rendered.get("latex") or {}
                    report["latex"] = latex
                    leftover = rendered.get("leftover_tokens") or []
                    report["leftover_tokens"] = leftover
                    if leftover:
                        issues.append({
                            "severity": "error", "code": "leftover_token",
                            "tokens": leftover,
                            "message": "Unfilled template token(s): "
                            + ", ".join("{{" + token + "}}" for token in leftover),
                        })
                    if latex.get("undefined", 0):
                        issues.append({
                            "severity": "error", "code": "undefined_control",
                            "message": f"{latex['undefined']} undefined LaTeX control sequence(s).",
                        })
                    if latex.get("missing_characters", 0):
                        issues.append({
                            "severity": "error", "code": "missing_glyph",
                            "message": f"{latex['missing_characters']} missing character(s)/glyph(s) in compiled PDF.",
                        })
                    if latex.get("overfull", 0):
                        issues.append({
                            "severity": "error", "code": "overfull",
                            "message": f"{latex['overfull']} overfull box(es) in compiled PDF.",
                        })
                    if latex.get("underfull", 0):
                        warnings.append({
                            "severity": "warning", "code": "underfull",
                            "message": f"{latex['underfull']} underfull box(es) in compiled PDF.",
                        })
                    if rendered.get("warnings"):
                        for item in rendered["warnings"]:
                            warnings.append({
                                "severity": "warning", "code": "render_warning",
                                "message": str(item),
                            })
                    if not os.path.isfile(pdf_path) or os.path.getsize(pdf_path) == 0:
                        issues.append({
                            "severity": "error", "code": "compile_error",
                            "message": "Compiled PDF is missing or empty.",
                        })
            finally:
                shutil.rmtree(work, ignore_errors=True)

    report["ok"] = not any(item.get("severity") == "error" for item in issues)
    return report


def write_suggested(template_path, profile=None):
    path = os.path.abspath(str(template_path))
    tid = registry_id(path)
    if tid in (None, "base"):
        raise SystemExit("Only registry templates have input.suggested.txt.")
    profile = template_profile(path, profile)
    text = suggested_txt(path, profile=profile, template_id=tid)
    out_path = registry_suggested(tid)
    with open(out_path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    return out_path, text


def write_template_lock(template_path, profile=None, variant=None,
                        approver=None, date=None, note=""):
    path = os.path.abspath(str(template_path))
    tid = registry_id(path)
    if tid in (None, "base"):
        raise SystemExit("Cannot lock a non-registry template.")
    profile = template_profile(path, profile)
    variant = template_variant(path, variant)
    if not approver:
        raise SystemExit("An approver name is required to write template.lock.json.")
    import render as render_mod
    source = render_mod.load_template(path)
    spec = profile_spec(profile)
    tokens, markers, _ = inspect_template_source(source, spec)
    suggested_path = registry_suggested(tid)
    suggested_sha = sha256_file(suggested_path) if os.path.isfile(suggested_path) else None
    lock = {
        "id": tid,
        "profile": profile,
        "variant": variant,
        "template_sha256": sha256_file(path),
        "suggested_sha256": suggested_sha,
        "tokens": tokens,
        "token_count": len(tokens),
        "markers": markers,
        "checker_version": software_version(),
        "checked_by": f"template.py {software_version()}",
        "checked_at": date or datetime.date.today().isoformat(),
        "approved_by": approver,
        "approved_at": date or datetime.date.today().isoformat(),
        "note": note,
    }
    lock_path = registry_lock_path(tid)
    with open(lock_path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(lock, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    return lock_path, lock


# ---------------------------------------------------------------- list / show

def list_templates(profile=None):
    entries = []
    base_entry = {
        "id": "base",
        "profile": "general",
        "variant": "default",
        "type": "built-in",
        "path": os.path.abspath(BASE_TEMPLATE),
        "status": "locked",
        "locked": True,
        "suggested": None,
        "suggested_status": "n/a",
    }
    if not profile or profile == "general":
        try:
            import render as render_mod
            source = render_mod.load_template(BASE_TEMPLATE)
            base_entry["token_count"] = len(set(TOKEN_RE.findall(source)))
        except Exception:
            pass
        entries.append(base_entry)
    for tid in list_registry_ids():
        path = registry_template(tid)
        meta_profile = template_profile(path)
        meta_variant = template_variant(path)
        if profile and meta_profile != profile:
            continue
        lock = read_lock(path)
        locked = False
        status = "unlocked"
        lock_profile = None
        lock_variant = None
        suggested_status = None
        if lock is not None:
            if lock.get("_invalid"):
                status = "invalid_lock"
            else:
                locked = bool(lock.get("approved_by"))
                lock_profile = lock.get("profile")
                lock_variant = lock.get("variant")
                if lock.get("template_sha256") != sha256_file(path):
                    status = "changed"
                elif lock.get("checker_version") != software_version():
                    status = "stale_checker"
                elif lock_profile and meta_profile and lock_profile != meta_profile:
                    status = "profile_mismatch"
                elif not locked:
                    status = "unlocked"
                else:
                    status = "locked"
                suggested_path = lock.get("suggested_sha256")
                if suggested_path and os.path.isfile(registry_suggested(tid)):
                    suggested_status = (
                        "current"
                        if sha256_file(registry_suggested(tid)) == suggested_path
                        else "outdated"
                    )
                elif os.path.isfile(registry_suggested(tid)):
                    suggested_status = "unlocked"
                else:
                    suggested_status = "missing"
        else:
            suggested_status = (
                "present" if os.path.isfile(registry_suggested(tid)) else "missing"
            )
        entry = {
            "id": tid,
            "profile": meta_profile,
            "variant": meta_variant,
            "type": "registry",
            "path": path,
            "status": status,
            "locked": locked,
            "lock_profile": lock_profile,
            "lock_variant": lock_variant,
            "suggested": registry_suggested(tid),
            "suggested_status": suggested_status,
        }
        try:
            import render as render_mod
            source = render_mod.load_template(path)
            entry["token_count"] = len(set(TOKEN_RE.findall(source)))
        except Exception:
            entry["token_count"] = None
        entries.append(entry)
    return entries


def show_template(ref):
    path = resolve_template_ref(ref)
    tid = registry_id(path)
    profile = template_profile(path)
    variant = template_variant(path)
    info = {
        "id": tid,
        "profile": profile,
        "variant": variant,
        "path": path,
        "template_sha256": sha256_file(path) if os.path.isfile(path) else None,
        "lock": read_lock(path) if tid not in (None, "base") else None,
        "suggested": None,
        "tokens": [],
        "markers": {},
        "verification": None,
    }
    if tid not in (None, "base"):
        suggested = registry_suggested(tid)
        info["suggested"] = {
            "path": suggested,
            "exists": os.path.isfile(suggested),
            "sha256": sha256_file(suggested) if os.path.isfile(suggested) else None,
        }
    try:
        spec = profile_spec(profile)
        import render as render_mod
        source = render_mod.load_template(path)
        tokens, markers, issues = inspect_template_source(source, spec)
        info["tokens"] = tokens
        info["markers"] = markers
        info["token_issues"] = issues
    except BaseException as exc:
        info["token_error"] = str(exc)
    ok, verify_info = verify_template(path, profile)
    info["verification"] = {"ok": ok, "info": verify_info}
    cache_root = os.path.join(CACHE_DIR, tid or "custom")
    if os.path.isdir(cache_root):
        caches = []
        for name in sorted(os.listdir(cache_root)):
            folder = os.path.join(cache_root, name)
            if os.path.isfile(os.path.join(folder, "preview.pdf")):
                caches.append({
                    "key": name,
                    "pdf": os.path.join(folder, "preview.pdf"),
                    "png": os.path.join(folder, "preview.png"),
                })
        info["previews"] = caches
    else:
        info["previews"] = []
    return info


# ---------------------------------------------------------------- new / sync

def generic_template(profile, variant="default"):
    try:
        spec = profile_spec(profile)
    except Exception:
        spec = {"name": profile, "scalars": set(), "row_groups": {}}
    profile_rows = []
    for prefix, fields in spec["row_groups"].items():
        fields = fields or ["SP"]
        header = " & ".join("\\textbf{" + field + "}" for field in fields)
        cells = " & ".join(
            "{{" + prefix + "1_" + field + "}}" for field in fields
        )
        profile_rows.append(
            "\\subsection*{" + prefix.rstrip("_").replace("_", "\\_") + "}\n"
            "\\begin{tabularx}{\\textwidth}{|" + "X|" * len(fields) + "}\n"
            "\\hline\n" + header + " \\\\ \\hline\n"
            "[[ROWS_BEGIN:" + prefix + "]]\n" + cells + " \\\\ \\hline\n"
            "[[ROWS_END]]\n"
            "\\end{tabularx}"
        )
    profile_scalar_rows = []
    scalars = sorted(spec.get("scalars") or [])
    for index in range(0, len(scalars), 2):
        left = scalars[index]
        right = scalars[index + 1] if index + 1 < len(scalars) else None
        left_label = left.replace("_", " ")
        row = "\\textbf{" + left_label + "} & {{" + left + "}}"
        if right:
            right_label = right.replace("_", " ")
            row += " & \\textbf{" + right_label + "} & {{" + right + "}}"
        else:
            row += " & &"
        profile_scalar_rows.append(row + " \\\\ \\hline")
    profile_block = ""
    if profile_scalar_rows or profile_rows:
        profile_block = (
            "\\section*{Profile " + profile.replace("_", "\\_") + " (" + variant.replace("_", "\\_") + ")}\n"
        )
        if profile_scalar_rows:
            profile_block += (
                "{\\footnotesize\n"
                "\\begin{tabularx}{\\textwidth}{|>{\\raggedright\\arraybackslash}p{5.6cm}|X|>{\\raggedright\\arraybackslash}p{5.6cm}|X|}\n"
                "\\hline\n" + "\n".join(profile_scalar_rows) + "\n"
                "\\end{tabularx}\\par}\n"
            )
        if profile_rows:
            profile_block += "\n".join(profile_rows) + "\n"
    core_scalars = [
        ("Instrument", "NAMA", "Nomet", "NOMET"),
        ("Manufacture", "MEREK", "Type", "TIPE"),
        ("Serial no.", "SN", "Range", "RANGE"),
        ("Resolution", "RESOLUSI", "Cal. date", "TGL_KAL"),
        ("Received", "TGL_TERIMA", "Location", "LOKASI"),
        ("User", "PELANGGAN", "Address", "ALAMAT"),
        ("Technician", "TEKNISI", "Approver", "APPROVER"),
        ("Reference", "REFERENSI", "Add. ref.", "ADDITIONAL_REFERENCE"),
        ("Cert. no.", "CERT_NO", "UUT cert no.", "UUT_NO_CERT"),
        ("Standards", "STD_LIST", "Unit", "UNIT"),
    ]
    core_rows = []
    for left_label, left, right_label, right in core_scalars:
        core_rows.append(
            "\\textbf{" + left_label + "} & {{" + left +
            "}} & \\textbf{" + right_label + "} & {{" + right + "}} \\\\ \\hline"
        )
    core_rows.append(
        "\\textbf{Procedure} & {{PROSEDUR}} & \\textbf{Tolerance} & {{TOLERANSI}} \\\\ \\hline"
    )
    core_rows.append(
        "\\textbf{Conformity} & {{CONFORMITY}} & \\textbf{Input type} & {{INPUT_TYPE}} \\\\ \\hline"
    )
    source = (
        "% kalibrasi-template: id=NEW_ID profile=" + profile + " variant=" + variant + "\n"
        "% Generated starter template for laporan-kalibrasi.\n"
        "\\documentclass[10pt,a4paper]{article}\n"
        "\\usepackage[a4paper,top=1.6cm,bottom=1.5cm,left=1.6cm,right=1.6cm]{geometry}\n"
        "\\usepackage[T1]{fontenc}\n"
        "\\usepackage{lmodern}\n"
        "\\usepackage{array}\n"
        "\\usepackage{tabularx}\n"
        "\\setlength{\\parindent}{0pt}\n"
        "\\setlength{\\parskip}{2pt}\n"
        "\\pagestyle{empty}\n"
        "\\begin{document}\n"
        "{\\centering\\Large\\bfseries CALIBRATION REPORT \\par}\n"
        "\\vspace{4pt}\n"
        "[[SECTION_BEGIN]]\n"
        "{\\centering\\textbf{Section {{S1_NO}}: {{S1_LABEL}} "
        "({{S1_QUANTITY}}, {{S1_UNIT}})}\\par}\n"
        "\\vspace{3pt}\n"
        "\\begin{tabularx}{\\textwidth}{|p{3.8cm}|X|p{3.8cm}|X|}\n"
        "\\hline\n" + "\n".join(core_rows) + "\n"
        "\\end{tabularx}\n"
        "\\vspace{4pt}\n"
        "\\begin{tabularx}{\\textwidth}{|c|c|c|c|c|c|}\n"
        "\\hline\n"
        "\\textbf{SP} & \\textbf{STD} & \\textbf{UUT} & "
        "\\textbf{CORR} & \\textbf{RESULT} & \\textbf{U} \\\\ \\hline\n"
        "[[ROWS_BEGIN]]\n"
        "{{S1_R1_SP}} & {{S1_R1_STD}} & {{S1_R1_UUT}} & "
        "{{S1_R1_CORR}} & {{S1_R1_RES}} & {{S1_R1_UNC}} \\\\ \\hline\n"
        "[[ROWS_END]]\n"
        "\\end{tabularx}\n"
        "\\vspace{3pt}\n"
        "{\\small \\textbf{Environment:} {{SUHU}} / {{RH}}; "
        "\\textbf{Standards:} {{INSTRUMEN}}\\par}\n"
        "{\\small \\textbf{Result:} {{S1_CONFORMITY}}\\par}\n"
        "[[SECTION_END]]\n"
        + profile_block +
        "\\end{document}\n"
    )
    return source


def new_template(tid, profile="general", variant="default", blank=False,
                 from_path=None, force=False):
    if not TEMPLATE_ID_RE.fullmatch(str(tid)) or tid in ("base",):
        raise SystemExit(f"Invalid template id: {tid!r}")
    folder = os.path.join(TEMPLATES_DIR, tid)
    path = os.path.join(folder, TEMPLATE_FILE)
    if os.path.exists(folder) and not force:
        raise SystemExit(
            f"Template {tid!r} already exists at {folder}; use --force to overwrite."
        )
    profile = profile or "general"
    spec = profile_spec(profile)
    del spec
    os.makedirs(folder, exist_ok=True)
    if from_path:
        from_path = os.path.abspath(from_path)
        if not os.path.isfile(from_path):
            raise SystemExit(f"--from template not found: {from_path}")
        with open(from_path, encoding="utf-8-sig") as handle:
            source = handle.read()
        meta = parse_meta_comment(source)
        meta.update({"id": tid, "profile": profile, "variant": variant})
        source = META_RE.sub("", source).lstrip("\n")
        header = (
            "% kalibrasi-template: id=" + tid + " profile=" + profile
            + " variant=" + variant + "\n"
        )
        source = header + source
    elif blank:
        source = (
            "% kalibrasi-template: id=" + tid + " profile=" + profile
            + " variant=" + variant + "\n"
            "% Blank starter template. Add registered placeholders.\n"
            "\\documentclass[10pt,a4paper]{article}\n"
            "\\usepackage[a4paper,margin=1.6cm]{geometry}\n"
            "\\usepackage[T1]{fontenc}\n"
            "\\usepackage{lmodern}\n"
            "\\pagestyle{empty}\n"
            "\\begin{document}\n"
            "{\\centering\\Large\\bfseries CALIBRATION REPORT\\par}\n"
            "\\vspace{1em}\n"
            "\\end{document}\n"
        )
    else:
        profile_tpl_dir = os.path.join(PROFILES_DIR, profile, "templates")
        source = None
        if os.path.isdir(profile_tpl_dir):
            names = sorted(
                name for name in os.listdir(profile_tpl_dir)
                if name.endswith(".tex")
            )
            preferred = [name for name in names if variant.lower() in name.lower()]
            pick = preferred[0] if preferred else (names[0] if names else None)
            if pick:
                with open(os.path.join(profile_tpl_dir, pick),
                          encoding="utf-8-sig") as handle:
                    source = handle.read()
                source = META_RE.sub("", source).lstrip("\n")
                source = (
                    "% kalibrasi-template: id=" + tid + " profile=" + profile
                    + " variant=" + variant + "\n" + source
                )
        if source is None:
            if profile == "general":
                with open(BASE_TEMPLATE, encoding="utf-8-sig") as handle:
                    body = handle.read()
                source = (
                    "% kalibrasi-template: id=" + tid + " profile=general"
                    + " variant=" + variant + "\n" + body
                )
            else:
                source = generic_template(profile, variant).replace(
                    "id=NEW_ID", "id=" + tid
                )
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(source)
    lock_path = registry_lock_path(tid)
    if os.path.isfile(lock_path):
        os.remove(lock_path)
    suggested_path, _ = write_suggested(path, profile)
    return {
        "id": tid,
        "folder": folder,
        "template": path,
        "suggested": suggested_path,
        "profile": profile,
        "variant": variant,
        "locked": False,
    }


def sync_templates(ids=None, profile=None, approver=None, date=None,
                   note="", compile_check=True, all_templates=False):
    if all_templates:
        ids = list_registry_ids()
        if profile:
            ids = [
                tid for tid in ids
                if template_profile(registry_template(tid)) == profile
            ]
    if not ids:
        if profile:
            ids = [
                tid for tid in list_registry_ids()
                if template_profile(registry_template(tid)) == profile
            ]
        if not ids:
            raise SystemExit("No registry templates selected. Run template.py list.")
    results = []
    failed = False
    for tid in ids:
        path = registry_template(tid)
        if not os.path.isfile(path):
            results.append({
                "id": tid, "ok": False,
                "issues": [{
                    "severity": "error", "code": "missing_template",
                    "message": f"Template not found for id {tid!r}: {path}",
                }],
            })
            failed = True
            continue
        tpl_profile = template_profile(path, profile)
        suggested_path, _ = write_suggested(path, tpl_profile)
        report = check_template_file(
            path, profile=tpl_profile, compile_check=compile_check,
            check_suggested=True, ignore_existing_lock=True,
        )
        locked_path = None
        if report["ok"] and approver:
            locked_path, lock = write_template_lock(
                path, profile=tpl_profile, approver=approver, date=date,
                note=note,
            )
            report["lock"] = {
                "path": locked_path,
                "approved_by": lock["approved_by"],
                "approved_at": lock["approved_at"],
                "checker_version": lock["checker_version"],
            }
        elif report["ok"] and read_lock(path) is not None:
            lock = read_lock(path)
            if (
                not lock.get("_invalid")
                and lock.get("template_sha256") == report.get("template_sha256")
                and lock.get("suggested_sha256") == report.get("suggested_sha256")
                and lock.get("checker_version") == software_version()
            ):
                report["lock"] = {
                    "path": registry_lock_path(tid),
                    "approved_by": lock.get("approved_by"),
                    "approved_at": lock.get("approved_at"),
                    "unchanged": True,
                }
            else:
                report.setdefault("warnings", []).append({
                    "severity": "warning", "code": "relock_needed",
                    "message": (
                        "Template/suggested input changed; run sync with "
                        "--approver \"<name>\" after review to update the lock."
                    ),
                })
        elif report["ok"]:
            report.setdefault("warnings", []).append({
                "severity": "warning", "code": "template_unlocked",
                "message": (
                    "Template checked OK but is not locked; run sync with "
                    "--approver \"<name>\" after review."
                ),
            })
        report["suggested"] = suggested_path
        results.append({"id": tid, "ok": report["ok"], "report": report,
                        "issues": report["issues"]})
        if not report["ok"]:
            failed = True
    return {"ok": not failed, "results": results}


# ---------------------------------------------------------------- preview

def _preview_marked_source(source):
    banner = (
        "\\noindent\\fbox{\\textbf{PREVIEW / DRAFT - NOT A CERTIFICATE}}\\par\\medskip\n"
    )
    index = source.find("\\begin{document}")
    if index < 0:
        raise SystemExit("Template is missing \\begin{document}.")
    insert_at = index + len("\\begin{document}")
    source = source[:insert_at] + "\n" + banner + source[insert_at:]
    end = source.rfind("\\end{document}")
    if end >= 0:
        footer = (
            "\n\\par\\medskip\\noindent\\fbox{\\textbf{PREVIEW / DRAFT - NOT A "
            "CERTIFICATE}}\\par\n"
        )
        source = source[:end] + footer + source[end:]
    return source


def _pdf_to_png(pdf_path, png_path, pages_limit=10):
    """Render PDF pages to PNG using pypdfium2 or pdftoppm when available."""
    try:
        import pypdfium2 as pdfium  # type: ignore
    except Exception:
        pdfium = None
    if pdfium is not None:
        document = pdfium.PdfDocument(pdf_path)
        count = min(len(document), pages_limit)
        outputs = []
        for index in range(count):
            page = document[index]
            bitmap = page.render(scale=2.0)
            image = bitmap.to_pil()
            if index == 0:
                target = png_path
            else:
                target = os.path.splitext(png_path)[0] + f"-{index + 1}.png"
            image.save(target)
            outputs.append(target)
        return outputs, None
    tool = shutil.which("pdftoppm")
    if tool:
        base = os.path.splitext(png_path)[0]
        subprocess.run(
            [tool, "-png", "-r", "120", pdf_path, base],
            check=True, capture_output=True,
        )
        outputs = sorted(
            os.path.join(os.path.dirname(png_path), name)
            for name in os.listdir(os.path.dirname(png_path))
            if name.startswith(os.path.basename(base)) and name.endswith(".png")
        )
        # pdftoppm names files base-1.png etc.; make page 1 the canonical PNG.
        if outputs:
            first = [p for p in outputs if p.endswith("-1.png")]
            if first and os.path.abspath(first[0]) != os.path.abspath(png_path):
                if os.path.exists(png_path):
                    os.remove(png_path)
                os.replace(first[0], png_path)
        return outputs, None
    return [], (
        "No PDF rasterizer available (install pypdfium2 or poppler pdftoppm); "
        "PDF preview was still produced."
    )


def preview_template(ref, profile=None, force=False):
    path = resolve_template_ref(ref)
    tid = registry_id(path)
    profile = template_profile(path, profile)
    report = check_template_file(
        path, profile=profile, compile_check=False, check_suggested=False,
        ignore_existing_lock=True,
    )
    if not report["ok"]:
        return {
            "ok": False,
            "template": path,
            "profile": profile,
            "issues": report["issues"],
        }
    spec = profile_spec(profile)
    import render as render_mod
    source = render_mod.load_template(path)
    _, markers, _ = inspect_template_source(source, spec)
    sample_data, sample_path = load_sample_data(
        profile, markers["needs_multi_section"]
    )
    key_source = (
        sha256_file(path)
        + json.dumps(sample_data, sort_keys=True, ensure_ascii=False, default=str)
        + software_version()
        + "preview-v1"
    )
    key = sha256_text(key_source)[:16]
    cache_id = tid or ("custom-" + sha256_text(path)[:8])
    folder = os.path.join(CACHE_DIR, cache_id, key)
    pdf_path = os.path.join(folder, "preview.pdf")
    png_path = os.path.join(folder, "preview.png")
    if (
        not force and os.path.isfile(pdf_path) and os.path.isfile(png_path)
        and os.path.getsize(pdf_path) > 0 and os.path.getsize(png_path) > 0
    ):
        pages = sorted(
            name for name in os.listdir(folder)
            if name.startswith("preview") and name.endswith(".png")
        )
        return {
            "ok": True,
            "cached": True,
            "id": tid,
            "profile": profile,
            "template": path,
            "sample": sample_path,
            "cache_key": key,
            "pdf": pdf_path,
            "png": png_path,
            "png_pages": [os.path.join(folder, name) for name in pages],
        }
    os.makedirs(folder, exist_ok=True)
    marked = _preview_marked_source(source)
    temp_path = os.path.join(os.path.dirname(path), f".preview_{os.getpid()}_{key}.tex")
    with open(temp_path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(marked)
    tmp_pdf = os.path.join(folder, "render.pdf")
    try:
        rendered, stderr = _render_sample(temp_path, sample_data, tmp_pdf)
        if rendered is None:
            return {
                "ok": False, "template": path, "profile": profile,
                "issues": [{
                    "severity": "error", "code": "preview_compile_error",
                    "message": stderr[:2000],
                }],
            }
        if os.path.isfile(tmp_pdf):
            os.replace(tmp_pdf, pdf_path)
        pngs, raster_warning = _pdf_to_png(pdf_path, png_path)
        result = {
            "ok": True,
            "cached": False,
            "id": tid,
            "profile": profile,
            "template": path,
            "sample": sample_path,
            "cache_key": key,
            "pdf": pdf_path,
            "png": png_path if os.path.isfile(png_path) else None,
            "png_pages": pngs,
            "marked": "PREVIEW / DRAFT - NOT A CERTIFICATE",
            "latex": rendered.get("latex"),
            "leftover_tokens": rendered.get("leftover_tokens") or [],
        }
        if rendered.get("leftover_tokens"):
            result["warning"] = (
                "Preview has unfilled template token(s): "
                + ", ".join("{{" + token + "}}" for token in rendered["leftover_tokens"])
            )
        if raster_warning:
            result["warning"] = raster_warning
        return result
    finally:
        if os.path.exists(temp_path):
            try:
                os.remove(temp_path)
            except OSError:
                pass


def preview_profile(profile, force=False):
    entries = list_templates(profile)
    results = []
    for entry in entries:
        if entry["id"] == "base" or entry["type"] == "built-in":
            result = preview_template("base", profile="general", force=force)
        else:
            result = preview_template(entry["id"], force=force)
        results.append(result)
    return {
        "ok": all(item.get("ok") for item in results),
        "profile": profile,
        "previews": results,
    }
