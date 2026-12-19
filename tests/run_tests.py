#!/usr/bin/env python3
"""Offline unit/integration tests for laporan-kalibrasi 0.7.4.

Run from the skill root:
    python tests/run_tests.py

Compile tests need Tectonic (TECTONIC env or tectonic on PATH) and are skipped
when it is unavailable. Unit tests use temporary directories and restore the
environment; no release/profile/template locks are written by this suite.
"""

import contextlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SCRIPTS = os.path.join(ROOT, "scripts")
sys.path.insert(0, SCRIPTS)

# Development env for tests: compute allows the stale release lock and the
# unlocked time profile; render/preflight allow temporary templates.
os.environ["KALIBRASI_DEV"] = "1"
os.environ["KALIBRASI_PROFILE_DEV"] = "1"
os.environ["KALIBRASI_TEMPLATE_DEV"] = "1"

import compute  # noqa: E402
import preflight  # noqa: E402
import render  # noqa: E402
import template_registry as tr  # noqa: E402
import txt_input  # noqa: E402

DEV_KEYS = ("KALIBRASI_DEV", "KALIBRASI_PROFILE_DEV", "KALIBRASI_TEMPLATE_DEV")


@contextlib.contextmanager
def production_env():
    """Temporarily act as production (no dev bypass env vars)."""
    saved = {key: os.environ.pop(key, None) for key in DEV_KEYS}
    try:
        yield
    finally:
        for key, value in saved.items():
            if value is not None:
                os.environ[key] = value


def sample_time_without_generator():
    data, _ = tr.load_sample_data("time", False)
    data = json.loads(json.dumps(data))
    data["standards"] = [
        s for s in data.get("standards", [])
        if s.get("function") != "frequency_generator"
    ]
    return data


class TxtInputTests(unittest.TestCase):
    def test_sample_inputs_compute_all_profiles(self):
        for label, profile, multi in (
            ("general", "general", False),
            ("multisection", "general", True),
            ("time", "time", False),
        ):
            with self.subTest(label=label):
                data, _ = tr.load_sample_data(profile, multi)
                result = compute.compute(data)
                self.assertTrue(result.get("ok"), result.get("blockers"))

    def test_multiline_json_values(self):
        text = """
profile: general
[T T1]
id: T1
[S A]
id: a
std:
  [
    {
      "nomet": "S1",
      "role": "standard",
      "corrections": [{"setpoint": 0, "koreksi": 0.1}]
    }
  ]
components:
  [
    {"name": "Resolution UUT", "source": "uut_resolution", "type": "B"},
    {"name": "Certificate standard", "source": "std_cert", "nomet": "S1", "type": "B"}
  ]
sp inst std
0 0 1
"""
        data = txt_input.parse_string(text)[0]["data"]
        section = data["sections"][0]
        self.assertEqual(section["standards"][0]["nomet"], "S1")
        self.assertEqual(len(section["standards"]), 1)
        self.assertEqual(section["components"][1]["source"], "std_cert")
        self.assertEqual(section["points"][0]["std"], [1.0])

        with self.assertRaises(txt_input.TxtInputError) as ctx:
            txt_input.parse_string(
                "profile: general\n[T T1]\nstd: [\n  {\"nomet\": \"S1\"\n[T T2]\nsp inst std\n0 0 1\n"
            )
        self.assertEqual(ctx.exception.line, 3)
        self.assertIn("valid JSON", ctx.exception.message)

    def test_scope_inheritance_and_group_reset(self):
        text = """
profile: general
unit: deg C
result_mode: deviation
tol: 1.0
[G Batch 1]
unit: deg F
[T T1]
unit: deg R
[S A]
unit: K
sp inst std
0 0.0 0.1
[S B]
sp inst std
0 0.0 0.1
[G Batch 2]
[T T2]
sp inst std
0 0.0 0.1
"""
        tools = txt_input.parse_string(text)
        self.assertEqual([t["id"] for t in tools], ["", ""])
        t1, t2 = tools[0]["data"], tools[1]["data"]
        self.assertEqual(t1["sections"][0]["unit"], "K")
        self.assertNotIn("unit", t1["sections"][1])
        self.assertEqual(t1["unit"], "deg R")
        self.assertEqual(t1["conformity"]["tolerance"], 1.0)
        self.assertEqual(t2["points"][0]["std"], [0.1])
        self.assertEqual(t2["unit"], "deg C")
        self.assertEqual(t2["conformity"]["tolerance"], 1.0)
        scopes = {
            use["scope"] for use in t1["_txt"]["key_uses"]
            if use["canonical_key"] == "unit" and use["scope"] != "section"
        }
        self.assertEqual(scopes, {"tool"})

    def test_aliases_standards_env_tolerance(self):
        text = """
res: 0.1
tgl_kal: 16 Des 2026
trm: 2026-12-01
std: S1 S2
env_alat: E1
suhu: 23.1 23.2 23.1
rh: 55 56 55
tol: 5% of setpoint
[T 100]
id: 100
sp inst std
0 0.0 0.1
"""
        tool = txt_input.parse_string(text)[0]["data"]
        self.assertEqual(tool["uut"]["resolusi"], 0.1)
        self.assertEqual(tool["uut"]["tanggal_kalibrasi"], "2026-12-16")
        self.assertEqual(tool["uut"]["tanggal_terima"], "2026-12-01")
        roles = [(s["nomet"], s["role"]) for s in tool["standards"]]
        self.assertIn(("S1", "standard"), roles)
        self.assertIn(("E1", "environment"), roles)
        self.assertEqual(tool["conformity"]["tolerance_percent"], 5.0)
        self.assertEqual(tool["conformity"]["tolerance_basis"], "setpoint")
        self.assertEqual(tool["environment"]["temperature"]["readings"], [23.1, 23.2, 23.1])

        with self.assertRaises(txt_input.TxtInputError) as ctx:
            txt_input.parse_string("tol: 3% of reading\n[T X]\nsp inst std\n0 0 1\n")
        self.assertIn("of reading", ctx.exception.message)
        self.assertEqual(ctx.exception.line, 1)

    def test_section_keys_only_and_errors(self):
        with self.assertRaises(txt_input.TxtInputError) as ctx:
            txt_input.parse_string(
                "profile: general\n[T X]\n[S A]\ntgl: 2026-12-16\nsp inst std\n0 0 1\n"
            )
        self.assertEqual(ctx.exception.line, 4)
        self.assertIn("[S]", ctx.exception.message)

        with self.assertRaises(txt_input.TxtInputError) as ctx:
            txt_input.parse_string("foo_bar: 1\n[T X]\nsp inst std\n0 0 1\n")
        self.assertEqual(ctx.exception.line, 1)
        self.assertIn("unknown key", ctx.exception.message)

        with self.assertRaises(txt_input.TxtInputError) as ctx:
            txt_input.parse_string(
                "profile: general\n[T X]\nunit: deg C\nunit: K\nsp inst std\n0 0 1\n"
            )
        self.assertEqual(ctx.exception.line, 4)
        self.assertIn("duplicate key", ctx.exception.message)

        with self.assertRaises(txt_input.TxtInputError) as ctx:
            txt_input.parse_string("[S A]\nsp inst std\n0 0 1\n")
        self.assertIn("[S] must follow a [T]", ctx.exception.message)

        with self.assertRaises(txt_input.TxtInputError) as ctx:
            txt_input.parse_string(
                "profile: general\n[T X]\nsp inst std\n0 0 1\nunit: K\n"
            )
        self.assertIn("after the data table", ctx.exception.message)

    def test_tables_repeats_and_row_errors(self):
        text = """
profile: general
[T T1]
sp inst1 inst2 std1 std2 std3
10 10.0 10.2 6.59 6.6 6.8
20 20.0 20.1 20.0 20.1 20.2
"""
        tool = txt_input.parse_string(text)[0]["data"]
        self.assertEqual(len(tool["points"]), 2)
        self.assertEqual(tool["points"][0]["uut"], [10.0, 10.2])
        self.assertEqual(tool["points"][0]["std"], [6.59, 6.6, 6.8])
        self.assertEqual(tool["_txt"]["columns"]["inst"], 2)
        self.assertEqual(tool["_txt"]["columns"]["std"], 3)

        with self.assertRaises(txt_input.TxtInputError) as ctx:
            txt_input.parse_string(
                "profile: general\n[T T1]\nsp inst std\n0 0 1 2\n"
            )
        self.assertIn("fields", ctx.exception.message)

        with self.assertRaises(txt_input.TxtInputError) as ctx:
            txt_input.parse_string(
                "profile: general\n[T T1]\nsp,inst,std\n0,0,1\n"
            )
        self.assertIn("whitespace-separated", ctx.exception.message)

        with self.assertRaises(txt_input.TxtInputError) as ctx:
            txt_input.parse_string(
                "profile: general\n[T T1]\nsp inst inst1 std\n0 0 1 2\n"
            )
        self.assertIn("bare", ctx.exception.message)

        with self.assertRaises(txt_input.TxtInputError) as ctx:
            txt_input.parse_string(
                "profile: general\n[T T1]\nsp inst std\n0 0 1,5\n"
            )
        self.assertEqual(ctx.exception.line, 4)

    def test_bom_comments_and_blank_lines(self):
        text = (
            "\ufeff# comment\n"
            "profile: general  # inline comment\n"
            "[G G1]\n"
            "[T T1] # tool\n"
            "sp inst std\n"
            "0 0 1 # row comment\n"
        )
        tools = txt_input.parse_string(text)
        self.assertEqual(len(tools), 1)
        self.assertEqual(tools[0]["label"], "T1")
        self.assertEqual(tools[0]["data"]["profile"], "general")

    def test_multiple_tools_one_report_each(self):
        text = """
profile: general
[T 902437]
id: 902437
sp inst std
0 0 1
[T 900857]
id: 900857
sp inst std
0 0 1
"""
        tools = txt_input.parse_string(text)
        self.assertEqual(len(tools), 2)
        self.assertEqual({t["id"] for t in tools}, {"902437", "900857"})
        self.assertNotEqual(tools[0]["output_stem"], tools[1]["output_stem"])
        self.assertTrue(tools[0]["output_stem"].startswith("Laporan_902437_"))

    def test_points_json_and_conflict(self):
        text = """
profile: time
[T SW-1]
id: SW-1
points: [{"setpoint": 100, "frequency": 100, "uut": {"start": 0, "end": 10}, "std": {"start": 0, "end": 10}}]
"""
        tool = txt_input.parse_string(text)[0]["data"]
        self.assertEqual(len(tool["points"]), 1)
        self.assertEqual(tool["points"][0]["frequency"], 100)

        with self.assertRaises(txt_input.TxtInputError) as ctx:
            txt_input.parse_string(
                "profile: general\n[T T1]\npoints: []\nsp inst std\n0 0 1\n"
            )
        self.assertIn("both 'points:' JSON and a data table", ctx.exception.message)

    def test_legacy_upgrade_and_parse(self):
        legacy = """profile: general
unit: deg C
quantity: Temperature
nama: Legacy Tool
merek: WIKA
tipe: X
sn: 1
range: 0 - 100
tgl_kal: 2026-12-16
tek: T
app: A
std: S1
components: [{"name":"Resolution UUT","source":"uut_resolution","type":"B","distribution":"rectangular"}]
tolerance: 1.0
--
nomet: 902437
res: 0.1 deg C
sp,inst,std
0,0.0,0.1
100,100.2,100.1
--
nomet: 900857
res: 1 deg C
sp,inst,std
0,0.0,0.1
100,100.2,100.1
"""
        upgraded, line_map = txt_input.upgrade_legacy(legacy)
        self.assertIn("[T 902437]", upgraded)
        self.assertIn("[T 900857]", upgraded)
        self.assertIn("sp inst std", upgraded)
        self.assertTrue(line_map)
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "legacy.txt")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(legacy)
            tools = txt_input.parse_file(path)
        self.assertEqual(len(tools), 2)
        self.assertEqual(tools[0]["data"]["uut"]["nomet"], "902437")
        self.assertEqual(tools[1]["data"]["uut"]["nomet"], "900857")
        self.assertEqual(tools[0]["data"]["conformity"]["tolerance"], 1.0)
        self.assertEqual(tools[0]["data"]["points"][0]["std"], [0.1])


class TemplateRegistryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="kalibrasi_test_")
        self.saved = {
            "TEMPLATES_DIR": tr.TEMPLATES_DIR,
            "CACHE_DIR": tr.CACHE_DIR,
            "PROFILES_DIR": tr.PROFILES_DIR,
        }
        tr.TEMPLATES_DIR = os.path.join(self.tmp, "templates")
        tr.CACHE_DIR = os.path.join(self.tmp, "cache")
        os.makedirs(tr.TEMPLATES_DIR, exist_ok=True)

    def tearDown(self):
        for key, value in self.saved.items():
            setattr(tr, key, value)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _write(self, tid, source):
        folder = os.path.join(tr.TEMPLATES_DIR, tid)
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, "template.tex")
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(source)
        return path

    def test_new_check_sync_lock_and_gate(self):
        created = tr.new_template("t-one", profile="general")
        path = created["template"]
        self.assertTrue(os.path.isfile(path))
        self.assertFalse(os.path.exists(os.path.join(
            os.path.dirname(path), "input.suggested.txt"
        )))
        self.assertFalse(created["locked"])
        self.assertFalse(os.path.exists(tr.registry_lock_path("t-one")))

        report = tr.check_template_file(path, compile_check=False)
        self.assertTrue(report["ok"], report["issues"])
        codes = {item.get("code") for item in report["warnings"]}
        self.assertIn("template_unlocked", codes)

        # sync without approver checks but never writes a lock.
        result = tr.sync_templates(["t-one"], approver=None, compile_check=False)
        self.assertTrue(result["ok"])
        self.assertFalse(os.path.exists(tr.registry_lock_path("t-one")))

        result = tr.sync_templates(
            ["t-one"], approver="Test Human", date="2026-12-18",
            note="test lock", compile_check=False,
        )
        self.assertTrue(result["ok"], result)
        lock_path = tr.registry_lock_path("t-one")
        self.assertTrue(os.path.isfile(lock_path))
        with open(lock_path, encoding="utf-8") as handle:
            lock = json.load(handle)
        for field in (
            "id", "profile", "variant", "template_sha256",
            "tokens", "token_count", "markers", "checker_version",
            "approved_by", "approved_at",
        ):
            self.assertIn(field, lock)
        self.assertNotIn("suggested_sha256", lock)
        self.assertEqual(lock["approved_by"], "Test Human")
        self.assertEqual(lock["profile"], "general")

        report = tr.check_template_file(path, compile_check=False)
        self.assertTrue(report["ok"], report["issues"])
        self.assertTrue(report["locked"])

        with production_env():
            ok, info = tr.verify_template(path, "general")
            self.assertTrue(ok, info)
            ok, info = tr.verify_template(path, "time")
            self.assertFalse(ok)
            self.assertIn("belongs to profile", str(info))

        # Changed template is rejected in production, allowed in dev.
        with open(path, "a", encoding="utf-8") as handle:
            handle.write("% changed after lock\n")
        with production_env():
            ok, info = tr.verify_template(path, "general")
            self.assertFalse(ok)
            self.assertIn("changed after it was locked", str(info))
        ok, info = tr.verify_template(path, "general")
        self.assertTrue(ok, info)
        report = tr.check_template_file(path, compile_check=False)
        self.assertFalse(report["ok"])
        codes = {item.get("code") for item in report["issues"]}
        self.assertIn("template_hash_mismatch", codes)

    def test_unregistered_and_base_gate(self):
        base = tr.BASE_TEMPLATE
        with production_env():
            ok, info = tr.verify_template(base, "general")
            self.assertTrue(ok, info)
            ok, info = tr.verify_template(base, "time")
            self.assertFalse(ok)
        stray = os.path.join(self.tmp, "stray.tex")
        with open(stray, "w", encoding="utf-8") as handle:
            handle.write("\\documentclass{article}\\begin{document}x\\end{document}\n")
        with production_env():
            ok, info = tr.verify_template(stray, "general")
            self.assertFalse(ok)
            self.assertIn("not registered", str(info))
        ok, _ = tr.verify_template(stray, "general")
        self.assertTrue(ok)

    def test_profile_default_template_selection(self):
        self.assertEqual(tr.default_template_id("general"), "base")
        self.assertEqual(tr.default_template_id("time"), "time-count_up")
        self.assertEqual(
            tr.default_template_id("time", presentation="count_up"),
            "time-count_up",
        )
        self.assertEqual(
            tr.runtime_template_ref("time", data_template="time-count_up"),
            "time-count_up",
        )
        self.assertEqual(
            tr.runtime_template_ref("general", requested="base"),
            "base",
        )

    def test_token_and_marker_validation(self):
        spec = tr.profile_spec("general")
        source = (
            "\\documentclass{article}\\usepackage{lmodern}\\begin{document}\n"
            "{{NAMA}} {{S1_QUANTITY}} {{R1_SP}} {{BOGUS_TOKEN}}\n"
            "{{bad_token}}\n"
            "[[SECTION_BEGIN]] {{S1_LABEL}} [[SECTION_END]]\n"
            "\\end{document}\n"
        )
        tokens, markers, issues = tr.inspect_template_source(source, spec)
        codes = {item.get("code") for item in issues}
        self.assertIn("unknown_token", codes)
        self.assertIn("malformed_token", codes)
        self.assertIn("NAMA", tokens)
        self.assertEqual(markers["section_blocks"], 1)

        unbalanced = (
            "\\documentclass{article}\\begin{document}\n"
            "[[SECTION_BEGIN]] {{NAMA}}\n"
            "\\end{document}\n"
        )
        _, _, issues = tr.inspect_template_source(unbalanced, spec)
        codes = {item.get("code") for item in issues}
        self.assertIn("unbalanced_section_markers", codes)

        bad_doc = "\\begin{document} {{BOGUS_TOKEN}} \\end{document}\n"
        codes = {item.get("code") for item in tr.inspect_template_source(bad_doc, spec)[2]}
        self.assertIn("unknown_token", codes)
        doc_codes = {item.get("code") for item in tr._doc_errors(bad_doc)}
        self.assertIn("missing_document_class", doc_codes)

    def test_new_modes_blank_from_and_profile_template(self):
        blank = tr.new_template("blank-one", profile="general", blank=True)
        with open(blank["template"], encoding="utf-8") as handle:
            src = handle.read()
        self.assertNotIn("{{", src)
        report = tr.check_template_file(
            blank["template"], compile_check=False
        )
        self.assertTrue(report["ok"], report["issues"])

        with open(tr.BASE_TEMPLATE, encoding="utf-8") as handle:
            base_src = handle.read()
        from_path = os.path.join(self.tmp, "from.tex")
        with open(from_path, "w", encoding="utf-8") as handle:
            handle.write(base_src)
        copied = tr.new_template(
            "copy-one", profile="general", variant="v2", from_path=from_path
        )
        with open(copied["template"], encoding="utf-8") as handle:
            copied_src = handle.read()
        self.assertIn("id=copy-one profile=general variant=v2", copied_src)
        self.assertIn("{{NAMA}}", copied_src)

        # Profile-owned template copy path.
        fake_profiles = os.path.join(self.tmp, "profiles")
        profile_dir = os.path.join(fake_profiles, "time")
        os.makedirs(os.path.join(profile_dir, "templates"), exist_ok=True)
        os.makedirs(os.path.join(profile_dir, "tests"), exist_ok=True)
        shutil.copy(
            os.path.join(tr.PROFILES_DIR, "time", "profile.json"),
            os.path.join(profile_dir, "profile.json"),
        )
        shutil.copy(
            os.path.join(tr.PROFILES_DIR, "time", "tests", "input.example.json"),
            os.path.join(profile_dir, "tests", "input.example.json"),
        )
        profile_tpl = os.path.join(profile_dir, "templates", "count_up.tex")
        with open(profile_tpl, "w", encoding="utf-8") as handle:
            handle.write(
                "% kalibrasi-template: id=old profile=time variant=count_up\n"
                "\\documentclass{article}\\begin{document}{{NAMA}}{{RELATIVE_ACCURACY_PCT}}"
                "{{SEC_1_SP}}{{SEC_1_DEV}}\\end{document}\n"
            )
        saved_profiles = tr.PROFILES_DIR
        tr.PROFILES_DIR = fake_profiles
        try:
            made = tr.new_template(
                "time-copy", profile="time", variant="count_up"
            )
        finally:
            tr.PROFILES_DIR = saved_profiles
        with open(made["template"], encoding="utf-8") as handle:
            copied_time = handle.read()
        self.assertIn("id=time-copy profile=time variant=count_up", copied_time)
        self.assertIn("{{RELATIVE_ACCURACY_PCT}}", copied_time)
        self.assertFalse(os.path.exists(os.path.join(
            os.path.dirname(made["template"]), "input.suggested.txt"
        )))

    def test_preview_marking_and_cache(self):
        path = self._write(
            "prev-one",
            "% kalibrasi-template: id=prev-one profile=general variant=default\n"
            "\\documentclass{article}\\begin{document}\n{{NAMA}}\n\\end{document}\n",
        )
        captured = {}

        def fake_check(*args, **kwargs):
            return {"ok": True, "issues": [], "warnings": []}

        def fake_render(template_path, sample_data, pdf_path, timeout=300):
            with open(template_path, encoding="utf-8") as handle:
                captured["source"] = handle.read()
            os.makedirs(os.path.dirname(pdf_path), exist_ok=True)
            with open(pdf_path, "wb") as handle:
                handle.write(b"%PDF-1.4\n")
            return {
                "latex": {"overfull": 0},
                "leftover_tokens": [],
            }, ""

        def fake_png(pdf_path, png_path, pages_limit=10):
            with open(png_path, "wb") as handle:
                handle.write(b"PNG")
            return [png_path], None

        with mock.patch.object(tr, "check_template_file", side_effect=fake_check), \
                mock.patch.object(tr, "_render_sample", side_effect=fake_render), \
                mock.patch.object(tr, "_pdf_to_png", side_effect=fake_png):
            first = tr.preview_template("prev-one")
            self.assertTrue(first["ok"], first)
            self.assertFalse(first["cached"])
            self.assertIn("PREVIEW / DRAFT - NOT A CERTIFICATE", captured["source"])
            self.assertEqual(
                captured["source"].count("PREVIEW / DRAFT - NOT A CERTIFICATE"), 2
            )
            self.assertTrue(os.path.isfile(first["pdf"]))
            self.assertTrue(os.path.isfile(first["png"]))
            leftovers = [
                name for name in os.listdir(os.path.dirname(path))
                if name.startswith(".preview_")
            ]
            self.assertEqual(leftovers, [])

            second = tr.preview_template("prev-one")
            self.assertTrue(second["ok"])
            self.assertTrue(second["cached"])
            third = tr.preview_template("prev-one", force=True)
            self.assertFalse(third["cached"])

    def test_logo_placeholder_asset_and_policy(self):
        spec = tr.profile_spec("general")
        self.assertEqual(tr.token_kind("LOGO", spec)[0], "scalar")
        self.assertEqual(tr.token_kind("S1_LOGO", spec)[0], "section_scalar")
        template = os.path.join(self.tmp, "logo.tex")
        with open(template, "w", encoding="utf-8") as handle:
            handle.write("\\documentclass{article}\\begin{document}{{LOGO}}\\end{document}\n")
        source = "\\documentclass{article}\\begin{document}{{LOGO}}\\end{document}\n"
        shown = {
            "accreditation": {
                "show_logo": True, "logo_file": "logo_iso17025.png",
            }
        }
        text, info, latex, assets = render.prepare_logo(
            source, template, shown, {"logo_width": "3cm"}
        )
        self.assertIn("\\includegraphics[width=3cm]{logo_iso17025.png}", latex)
        self.assertIn("logo_iso17025.png", assets)
        self.assertTrue(info["logo_token"])
        self.assertTrue(info["logo_found"])
        self.assertFalse(info["logo_hidden"])
        hidden = {
            "accreditation": {
                "show_logo": False, "logo_file": "logo_iso17025.png",
            }
        }
        _, info_hidden, latex_hidden, assets_hidden = render.prepare_logo(
            source, template, hidden, {}
        )
        self.assertEqual(latex_hidden, "")
        self.assertEqual(assets_hidden, {})
        self.assertTrue(info_hidden["logo_hidden"])
        self.assertTrue(info_hidden["logo_found"])

    def test_preflight_explicit_na_input(self):
        with open(
            os.path.join(ROOT, "examples", "input.example.json"),
            encoding="utf-8-sig",
        ) as handle:
            data = json.load(handle)
        data["uut"]["nama"] = "N/A"
        data["uut"]["no_cer"] = "N/A"
        data["cert_no"] = "N/A"
        del data["gravitation"]
        result = compute.compute(data)
        self.assertTrue(result.get("ok"), result.get("blockers"))
        template = os.path.join(self.tmp, "explicit-na.tex")
        with open(template, "w", encoding="utf-8") as handle:
            handle.write(
                "\\documentclass{article}\\begin{document}\n"
                "{{NAMA}} {{CERT_NO}} {{UUT_NO_CERT}} {{BARO}} "
                "{{GRAV}} {{ADDITIONAL_REFERENCE}}\n"
                "\\end{document}\n"
            )
        report = preflight.check_template(data, result, template)
        self.assertFalse(report["ok"])
        missing = {item["token"] for item in report["missing"]}
        self.assertEqual(missing, {"GRAV", "ADDITIONAL_REFERENCE"})

        data["gravitation"] = "N/A"
        data["additional_reference"] = "N/A"
        report = preflight.check_template(data, result, template)
        self.assertTrue(report["ok"], report["missing"])

        txt = """
profile: general
result_mode: deviation
unit: deg C
quantity: Temperature
nama: N/A
merek: WIKA
tipe: X
sn: 1
range: 0 - 100
res: 0.1
tgl: 2026-12-16
tek: T
app: A
tol: 1.0
std: [{"nomet":"S1","role":"standard","due":"2027-01-01","allowed":"Y","corrections":[{"setpoint":0,"koreksi":0},{"setpoint":100,"koreksi":0}]}]
components: [{"name":"Resolution UUT","source":"uut_resolution","type":"B","distribution":"rectangular"}]
[T T1]
id: 100
sp inst std
0 0.0 0.0
100 100.1 100.0
"""
        parsed = txt_input.parse_string(txt)[0]["data"]
        txt_result = compute.compute(parsed)
        self.assertTrue(txt_result.get("ok"), txt_result.get("blockers"))
        txt_template = os.path.join(self.tmp, "explicit-na-txt.tex")
        with open(txt_template, "w", encoding="utf-8") as handle:
            handle.write(
                "\\documentclass{article}\\begin{document}{{NAMA}}\\end{document}\n"
            )
        txt_report = preflight.check_template(parsed, txt_result, txt_template)
        self.assertTrue(txt_report["ok"], txt_report["missing"])

        time_data, _ = tr.load_sample_data("time", False)
        time_data = json.loads(json.dumps(time_data))
        time_data["lab"]["procedure"] = "N/A"
        time_result = compute.compute(time_data)
        self.assertTrue(time_result.get("ok"), time_result.get("blockers"))
        time_template = os.path.join(self.tmp, "explicit-na-time.tex")
        with open(time_template, "w", encoding="utf-8") as handle:
            handle.write(
                "\\documentclass{article}\\begin{document}"
                "{{PROSEDUR}} {{REFERENSI}}\\end{document}\n"
            )
        time_report = preflight.check_template(
            time_data, time_result, time_template
        )
        self.assertTrue(time_report["ok"], time_report["missing"])

    def test_preflight_explicit_dash_input(self):
        with open(
            os.path.join(ROOT, "examples", "input.example.json"),
            encoding="utf-8-sig",
        ) as handle:
            data = json.load(handle)
        data["uut"]["nama"] = "-"
        data["cert_no"] = "-"
        data["gravitation"] = "-"
        data["additional_reference"] = "-"
        result = compute.compute(data)
        self.assertTrue(result.get("ok"), result.get("blockers"))
        template = os.path.join(self.tmp, "explicit-dash.tex")
        with open(template, "w", encoding="utf-8") as handle:
            handle.write(
                "\\documentclass{article}\\begin{document}\n"
                "{{NAMA}} {{CERT_NO}} {{GRAV}} {{ADDITIONAL_REFERENCE}}\n"
                "\\end{document}\n"
            )
        report = preflight.check_template(data, result, template)
        self.assertTrue(report["ok"], report["missing"])

        # A generated '-' fallback must still be reported as missing.
        del data["uut"]["nama"]
        report = preflight.check_template(data, result, template)
        self.assertFalse(report["ok"])
        missing = {item["token"] for item in report["missing"]}
        self.assertEqual(missing, {"NAMA"})

        time_data, _ = tr.load_sample_data("time", False)
        time_data = json.loads(json.dumps(time_data))
        time_data["lab"]["procedure"] = "-"
        time_result = compute.compute(time_data)
        self.assertTrue(time_result.get("ok"), time_result.get("blockers"))
        time_template = os.path.join(self.tmp, "explicit-dash-time.tex")
        with open(time_template, "w", encoding="utf-8") as handle:
            handle.write(
                "\\documentclass{article}\\begin{document}"
                "{{PROSEDUR}} {{REFERENSI}}\\end{document}\n"
            )
        report = preflight.check_template(
            time_data, time_result, time_template
        )
        self.assertTrue(report["ok"], report["missing"])
        time_data["lab"].pop("procedure", None)
        report = preflight.check_template(
            time_data, time_result, time_template
        )
        self.assertFalse(report["ok"])

    def test_besaran_requires_quantity_without_temperature_default(self):
        with open(
            os.path.join(ROOT, "examples", "input.example.json"),
            encoding="utf-8-sig",
        ) as handle:
            data = json.load(handle)
        del data["quantity"]
        result = compute.compute(data)
        self.assertTrue(result.get("ok"), result.get("blockers"))
        values = render.build_values(data, result)
        self.assertEqual(values["BESARAN"], "-")
        self.assertNotIsInstance(values["BESARAN"], render.ExplicitValue)
        template = os.path.join(self.tmp, "besaran.tex")
        with open(template, "w", encoding="utf-8") as handle:
            handle.write(
                "\\documentclass{article}\\begin{document}"
                "{{BESARAN}}\\end{document}\n"
            )
        report = preflight.check_template(data, result, template)
        self.assertFalse(report["ok"])
        self.assertEqual(
            {item["token"] for item in report["missing"]}, {"BESARAN"}
        )

        for explicit in ("-", "N/A"):
            data["quantity"] = explicit
            result = compute.compute(data)
            self.assertTrue(result.get("ok"), result.get("blockers"))
            report = preflight.check_template(data, result, template)
            self.assertTrue(report["ok"], report["missing"])

        data["quantity"] = "Voltage"
        result = compute.compute(data)
        self.assertTrue(result.get("ok"), result.get("blockers"))
        values = render.build_values(data, result)
        self.assertEqual(values["BESARAN"], "Voltage")
        report = preflight.check_template(data, result, template)
        self.assertTrue(report["ok"], report["missing"])

        txt = """
profile: general
result_mode: deviation
unit: deg C
besaran: Pressure
nama: N/A
merek: WIKA
tipe: X
sn: 1
range: 0 - 100
res: 0.1
tgl: 2026-12-16
tek: T
app: A
tol: 1.0
std: [{"nomet":"S1","role":"standard","due":"2027-01-01","allowed":"Y","corrections":[{"setpoint":0,"koreksi":0},{"setpoint":100,"koreksi":0}]}]
components: [{"name":"Resolution UUT","source":"uut_resolution","type":"B","distribution":"rectangular"}]
[T T1]
id: 100
sp inst std
0 0.0 0.0
100 100.1 100.0
"""
        parsed = txt_input.parse_string(txt)[0]["data"]
        self.assertEqual(parsed["quantity"], "Pressure")
        txt_result = compute.compute(parsed)
        self.assertTrue(txt_result.get("ok"), txt_result.get("blockers"))
        txt_values = render.build_values(parsed, txt_result)
        self.assertEqual(txt_values["BESARAN"], "Pressure")
        self.assertTrue(
            preflight.check_template(parsed, txt_result, template)["ok"]
        )

        time_data, _ = tr.load_sample_data("time", False)
        time_data = json.loads(json.dumps(time_data))
        time_result = compute.compute(time_data)
        self.assertTrue(time_result.get("ok"), time_result.get("blockers"))
        time_values = render.build_values(time_data, time_result)
        self.assertEqual(time_values["BESARAN"], "Time")
        time_report = preflight.check_template(time_data, time_result, template)
        self.assertTrue(time_report["ok"], time_report["missing"])

    def test_preflight_txt_hints(self):
        text = """
profile: general
result_mode: deviation
unit: deg C
quantity: Temperature
merek: WIKA
tipe: X
sn: 1
range: 0 - 100
res: 0.1
tgl: 2026-12-16
tek: T
app: A
tol: 1.0
std: [{"nomet":"S1","role":"standard","due":"2027-01-01","allowed":"Y","corrections":[{"setpoint":0,"koreksi":0},{"setpoint":100,"koreksi":0}]}]
components: [{"name":"Resolution UUT","source":"uut_resolution","type":"B","distribution":"rectangular"}]
[T T1]
id: 100
sp inst std
0 0.0 0.0
100 100.1 100.0
"""
        parsed = txt_input.parse_string(text)[0]["data"]
        result = compute.compute(parsed)
        self.assertTrue(result.get("ok"), result.get("blockers"))
        template = os.path.join(self.tmp, "token.tex")
        with open(template, "w", encoding="utf-8") as handle:
            handle.write(
                "\\documentclass{article}\\begin{document}\n"
                "{{NAMA}} {{MEREK}} {{R1_STD}}\n"
                "\\end{document}\n"
            )
        report = preflight.check_template(parsed, result, template)
        self.assertFalse(report["ok"])
        self.assertEqual(report["input_format"], "txt")
        missing = {item["token"]: item for item in report["missing"]}
        self.assertIn("NAMA", missing)
        self.assertIn("nama", missing["NAMA"]["txt_hint"])
        self.assertNotIn("MEREK", missing)
        self.assertNotIn("R1_STD", missing)

        txt = parsed["_txt"]
        hint = preflight.txt_hint_for("R1_STD", {"columns": {"std": 0, "inst": 1, "sp": True}, "tables": []})
        self.assertIn("std", hint)
        hint = preflight.txt_hint_for("R1_SP", {"columns": {"std": 1, "inst": 1, "sp": False}, "tables": []})
        self.assertIn("sp inst std", hint)

        time_data = sample_time_without_generator()
        # Give it TXT provenance for the hints path.
        time_data["_txt"] = {
            "source": "<test>", "keys": {}, "key_uses": [], "tables": [],
            "columns": {"sp": False, "inst": 0, "std": 0, "headers": []},
        }
        blocked = compute.compute(time_data)
        self.assertFalse(blocked.get("ok"))
        hints = preflight.blocker_txt_hints(blocked.get("blockers"), time_data["_txt"])
        self.assertTrue(hints)
        self.assertTrue(any("std" in item["txt_hint"] for item in hints))


class CliAndGateTests(unittest.TestCase):
    def _run_cli(self, *args, env_extra=None):
        env = os.environ.copy()
        env.update({
            "KALIBRASI_DEV": "1",
            "KALIBRASI_PROFILE_DEV": "1",
            "KALIBRASI_TEMPLATE_DEV": "1",
            "PYTHONIOENCODING": "utf-8",
        })
        if env_extra:
            env.update(env_extra)
        proc = subprocess.run(
            [sys.executable, os.path.join(SCRIPTS, "template.py"), *args],
            cwd=ROOT, env=env, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=300,
        )
        try:
            payload = json.loads(proc.stdout)
        except json.JSONDecodeError:
            payload = None
        return proc, payload

    def test_template_cli_list_show_check(self):
        proc, payload = self._run_cli("list")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(payload["ok"])
        ids = {entry["id"] for entry in payload["templates"]}
        self.assertIn("base", ids)
        for tid in ("general-default", "time-count_up"):
            if os.path.isfile(tr.registry_template(tid)):
                self.assertIn(tid, ids)

        proc, payload = self._run_cli("list", "--profile", "time")
        self.assertEqual(proc.returncode, 0)
        ids = {entry["id"] for entry in payload["templates"]}
        self.assertNotIn("base", ids)
        if os.path.isfile(tr.registry_template("time-count_up")):
            self.assertIn("time-count_up", ids)

        proc, payload = self._run_cli("show", "base")
        self.assertEqual(proc.returncode, 0)
        self.assertTrue(payload["template"]["verification"]["ok"])

        if os.path.isfile(tr.registry_template("general-default")):
            proc, payload = self._run_cli("check", "general-default", "--no-compile")
            self.assertEqual(proc.returncode, 0, proc.stdout)
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["profile"], "general")

        if os.path.isfile(tr.registry_template("time-count_up")):
            proc, payload = self._run_cli("check", "time-count_up", "--no-compile")
            self.assertEqual(proc.returncode, 0, proc.stdout)
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["profile"], "time")

    def test_render_and_preflight_enforce_template_gate(self):
        tmp = tempfile.mkdtemp(prefix="kalibrasi_gate_")
        try:
            input_path = os.path.join(tmp, "input.json")
            result_path = os.path.join(tmp, "result.json")
            out_path = os.path.join(tmp, "out.pdf")
            with open(input_path, "w", encoding="utf-8") as handle:
                json.dump({"profile": "general", "points": []}, handle)
            with open(result_path, "w", encoding="utf-8") as handle:
                json.dump({"ok": True, "points": []}, handle)
            stray = os.path.join(tmp, "stray.tex")
            with open(stray, "w", encoding="utf-8") as handle:
                handle.write(
                    "\\documentclass{article}\\begin{document}x\\end{document}\n"
                )

            saved_argv = sys.argv
            try:
                with production_env(), \
                        mock.patch.object(render, "require_release_lock", return_value={}):
                    sys.argv = [
                        "render.py", "--input", input_path, "--result", result_path,
                        "--out", out_path, "--template", stray,
                    ]
                    with self.assertRaises(SystemExit) as ctx:
                        render.main()
                    self.assertIn("not approved for production", str(ctx.exception))
                with production_env(), \
                        mock.patch.object(preflight, "require_release_lock", return_value={}):
                    sys.argv = [
                        "preflight.py", "--input", input_path, "--result",
                        result_path, "--template", stray,
                    ]
                    with self.assertRaises(SystemExit) as ctx:
                        preflight.main()
                    self.assertIn("not approved for production", str(ctx.exception))
            finally:
                sys.argv = saved_argv
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


def _tectonic_available():
    return bool(
        os.environ.get("TECTONIC")
        and os.path.isfile(os.environ.get("TECTONIC"))
    ) or bool(shutil.which("tectonic"))


class LatexBackendTests(unittest.TestCase):
    def test_prepare_xelatex_source_drops_pdflatex_packages(self):
        source = (
            "\\documentclass{article}\n"
            "\\usepackage[utf8]{inputenc}\n"
            "\\usepackage[T1]{fontenc}\n"
            "\\usepackage[scaled=0.95]{helvet}\n"
            "\\usepackage{lmodern}\n"
            "\\usepackage[table]{xcolor}\n"
            "\\usepackage[T1]{fontenc,array}\n"
            "\\begin{document}\n"
            "\\end{document}\n"
        )
        prepared = render.prepare_xelatex_source(source)
        self.assertNotIn("inputenc", prepared)
        self.assertNotIn("fontenc", prepared)
        self.assertNotIn("helvet", prepared)
        self.assertNotIn("lmodern", prepared)
        self.assertIn("\\usepackage[table]{xcolor}", prepared)
        self.assertIn("\\usepackage{array}", prepared)
        self.assertIn("\\documentclass{article}", prepared)

    def test_latex_backends_order_and_override(self):
        with mock.patch.dict(os.environ, {"KALIBRASI_LATEX": "auto"}), \
                mock.patch.object(render, "find_tectonic", return_value="tec"), \
                mock.patch.object(render, "find_xelatex", return_value="xe"):
            self.assertEqual(
                render.latex_backends(),
                [("tectonic", "tec"), ("xelatex", "xe")],
            )
        with mock.patch.dict(os.environ, {"KALIBRASI_LATEX": "auto"}), \
                mock.patch.object(render, "find_tectonic", return_value=None), \
                mock.patch.object(render, "find_xelatex", return_value="xe"):
            self.assertEqual(
                render.latex_backends(), [("xelatex", "xe")]
            )
        with mock.patch.dict(os.environ, {"KALIBRASI_LATEX": "xelatex"}), \
                mock.patch.object(render, "find_xelatex", return_value="xe") as xe:
            self.assertEqual(render.latex_backends(), [("xelatex", "xe")])
            xe.assert_called_once()
        with mock.patch.dict(os.environ, {"KALIBRASI_LATEX": "bogus"}):
            with self.assertRaises(SystemExit):
                render.latex_backends()

    def test_compile_latex_falls_back_to_xelatex(self):
        tmp = tempfile.mkdtemp(prefix="kalibrasi_xe_test_")
        try:
            template = os.path.join(tmp, "template.tex")
            source = (
                "\\documentclass{article}\n"
                "\\usepackage[utf8]{inputenc}\n"
                "\\usepackage[T1]{fontenc}\n"
                "\\usepackage{lmodern}\n"
                "\\begin{document}ok\\end{document}\n"
            )
            with open(template, "w", encoding="utf-8") as handle:
                handle.write(source)
            out_pdf = os.path.join(tmp, "out.pdf")

            def fail_tectonic(*args, **kwargs):
                raise render.LatexCompileError("relay blocked")

            seen = {}

            def fake_xelatex(exe, tex_path, work_dir, tex_name):
                with open(tex_path, encoding="utf-8") as handle:
                    seen["source"] = handle.read()
                produced = os.path.splitext(tex_path)[0] + ".pdf"
                with open(produced, "wb") as handle:
                    handle.write(b"%PDF-1.4\n")
                with open(
                    os.path.splitext(tex_path)[0] + ".log", "w",
                    encoding="utf-8",
                ) as handle:
                    handle.write("")
                return mock.Mock(returncode=0, stdout="", stderr=""), ""

            with mock.patch.dict(
                os.environ, {"KALIBRASI_LATEX": "auto"}
            ), mock.patch.object(
                render, "latex_backends",
                return_value=[("tectonic", "fake-tec"), ("xelatex", "fake-xe")],
            ), mock.patch.object(
                render, "_compile_tectonic", side_effect=fail_tectonic
            ), mock.patch.object(
                render, "_compile_xelatex", side_effect=fake_xelatex
            ):
                info = render.compile_latex(template, source, out_pdf)
            self.assertTrue(os.path.isfile(out_pdf))
            self.assertEqual(info["backend"], "xelatex")
            self.assertIn("tectonic", info["fallback_from"])
            self.assertNotIn("inputenc", seen["source"])
            self.assertNotIn("fontenc", seen["source"])
            self.assertNotIn("lmodern", seen["source"])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


@unittest.skipUnless(_tectonic_available(), "Tectonic unavailable")
class CompileIntegrationTests(unittest.TestCase):
    def test_reference_templates_full_check(self):
        for tid, profile in (
            ("general-default", "general"),
            ("time-count_up", "time"),
        ):
            with self.subTest(template=tid):
                path = tr.registry_template(tid)
                if not os.path.isfile(path):
                    self.skipTest(f"reference template missing: {path}")
                report = tr.check_template_file(
                    path, profile=profile, compile_check=True
                )
                self.assertTrue(report["ok"], report["issues"])
                self.assertEqual(report["leftover_tokens"], [])
                self.assertEqual(report["latex"]["overfull"], 0)
                self.assertEqual(report["latex"]["missing_characters"], 0)
                self.assertEqual(report["latex"]["undefined"], 0)

    def test_profile_check_time_includes_template(self):
        import profile_check
        folder = os.path.join(ROOT, "profiles", "time")
        errors = profile_check.check(folder)
        self.assertEqual(errors, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
