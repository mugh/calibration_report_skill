#!/usr/bin/env python3
"""Reference and rejection test cases for calibration-report-skill (stdlib unittest)."""

import copy
import json
import os
import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
os.environ.setdefault("KALIBRASI_DEV", "1")
os.environ.setdefault("KALIBRASI_PROFILE_DEV", "1")

import compute  # noqa: E402
import engine  # noqa: E402
import preflight  # noqa: E402
import render  # noqa: E402
import template_registry  # noqa: E402
import terms  # noqa: E402
import txt_input  # noqa: E402


def base_data():
    return {
        "profile": "general",
        "unit": "V",
        "result_mode": "deviation",
        "uut": {
            "asset_id": "U1",
            "instrument_name": "Digital Multimeter",
            "manufacturer": "Example",
            "model": "M1",
            "serial_number": "SN1",
            "resolution": 0.1,
            "calibration_date": "2026-12-16",
        },
        "standards": [{
            "asset_id": "STD1",
            "name": "Calibrator",
            "role": "standard",
            "unit": "V",
            "due_date": "2027-01-01",
            "traceability": "KAN",
            "resolution": 0.01,
            "cert_u": 0.01,
            "cert_k": 2,
            "drift": 0,
            "uniformity": 0,
            "stability": 0,
            "corrections": [
                {"setpoint": -200, "correction": 0},
                {"setpoint": 200, "correction": 0},
            ],
        }],
        "points": [{"setpoint": 10, "uut": [10.0], "std": [10.0]}],
        "components": [{
            "name": "Resolution UUT",
            "type": "B",
            "value": "uut.resolution/2",
            "divisor": "sqrt(3)",
            "c": 1,
            "dof": "inf",
            "domain": "uut",
        }],
    }


class ConformityNegativeTests(unittest.TestCase):
    def test_percent_tolerance_uses_absolute_basis(self):
        for basis in ("setpoint", "standard", "uut"):
            with self.subTest(basis=basis):
                data = base_data()
                data["conformity"] = {
                    "enabled": True, "mode": "simple",
                    "tolerance": f"10% * {basis}", "guard": "0", "rule_text": "",
                }
                data["points"] = [{"setpoint": -10, "uut": [-10.0], "std": [-10.0]}]
                result = compute.compute(data)
                self.assertTrue(result["ok"], result["blockers"])
                point = result["points"][0]
                self.assertAlmostEqual(point["tolerance"], 1.0, places=9)
                self.assertEqual(point["status"], "PASS")

    def test_negative_literal_tolerance_is_rejected(self):
        data = base_data()
        data["conformity"] = {
            "enabled": True, "mode": "simple", "tolerance": "-1",
            "guard": "0", "rule_text": "",
        }
        result = compute.compute(data)
        self.assertFalse(result["ok"])
        self.assertTrue(any("tolerance must not be negative" in b for b in result["blockers"]))

    def test_negative_guard_is_rejected(self):
        data = base_data()
        data["conformity"] = {
            "enabled": True, "mode": "guardband", "tolerance": "1",
            "guard": "-1", "rule_text": "",
        }
        result = compute.compute(data)
        self.assertFalse(result["ok"])
        self.assertTrue(any("guard band must not be negative" in b for b in result["blockers"]))

    def test_negative_point_override_tolerance_is_rejected(self):
        data = base_data()
        data["conformity"] = {
            "enabled": True, "mode": "simple", "tolerance": "1",
            "guard": "0", "rule_text": "",
        }
        data["points"] = [{"setpoint": 10, "uut": [10.0], "std": [10.0], "tolerance": "-0.5"}]
        result = compute.compute(data)
        self.assertFalse(result["ok"])
        self.assertTrue(any("tolerance must not be negative" in b for b in result["blockers"]))

    def test_negative_point_guard_percent_is_positive(self):
        data = base_data()
        data["conformity"] = {
            "enabled": True, "mode": "guardband", "tolerance": "10% * setpoint",
            "guard": "5% * setpoint", "rule_text": "",
        }
        data["points"] = [{"setpoint": -10, "uut": [-10.0], "std": [-10.0]}]
        result = compute.compute(data)
        self.assertTrue(result["ok"], result["blockers"])
        point = result["points"][0]
        self.assertAlmostEqual(point["tolerance"], 1.0, places=9)
        self.assertEqual(point["status"], "PASS")

    def test_error_percent_is_absolute_at_negative_reference(self):
        data = base_data()
        data["conformity"] = {
            "enabled": True, "mode": "simple", "tolerance": "10",
            "guard": "0", "rule_text": "",
        }
        data["points"] = [{"setpoint": -10, "uut": [-10.0], "std": [-8.0]}]
        result = compute.compute(data)
        self.assertTrue(result["ok"], result["blockers"])
        point = result["points"][0]
        # |deviation| / |corrected standard| * 100 = 2 / 8 * 100
        self.assertAlmostEqual(point["error_percent"], 25.0, places=9)
        self.assertGreaterEqual(point["error_percent"], 0.0)

    def test_percent_tolerance_zero_basis_is_skipped(self):
        data = base_data()
        data["conformity"] = {
            "enabled": True, "mode": "simple",
            "tolerance": "10% * setpoint", "guard": "0", "rule_text": "",
        }
        data["points"] = [
            {"setpoint": 0, "uut": [0.4], "std": [0.1]},
            {"setpoint": 10, "uut": [10.0], "std": [10.0]},
        ]
        result = compute.compute(data)
        self.assertTrue(result["ok"], result["blockers"])
        zero, ten = result["points"]
        self.assertIsNone(zero["tolerance"])
        self.assertTrue(zero["tolerance_not_applicable"])
        self.assertEqual(zero["status"], "NOT_EVALUATED")
        self.assertEqual(ten["status"], "PASS")
        self.assertEqual(result["overall"], "PASS")
        values = render.build_values(data, result)
        self.assertIsInstance(values["R1_TOLERANCE"], render.ExplicitValue)
        self.assertEqual(values["R1_TOLERANCE"], "N/A")

    def test_component_ui_is_absolute(self):
        data = base_data()
        data["components"] = [{
            "name": "Fixed negative", "type": "B", "value": "-1",
            "divisor": "2", "c": 1, "dof": "inf", "domain": "uut",
        }]
        negative = compute.compute(data)
        positive_data = copy.deepcopy(data)
        positive_data["components"][0]["value"] = "1"
        positive = compute.compute(positive_data)
        self.assertTrue(negative["ok"], negative["blockers"])
        self.assertTrue(positive["ok"], positive["blockers"])
        comp = negative["points"][0]["components"][0]
        self.assertAlmostEqual(comp["ui"], 0.5, places=12)
        self.assertAlmostEqual(
            negative["points"][0]["U_computed"],
            positive["points"][0]["U_computed"],
            places=12,
        )


class StandardGateTests(unittest.TestCase):
    def test_due_date_missing_is_blocker(self):
        data = base_data()
        data["standards"][0].pop("due_date")
        result = compute.compute(data)
        self.assertFalse(result["ok"])
        self.assertTrue(any("due date missing" in b for b in result["blockers"]))

    def test_due_date_invalid_is_blocker(self):
        data = base_data()
        data["standards"][0]["due_date"] = "not-a-date"
        result = compute.compute(data)
        self.assertFalse(result["ok"])
        self.assertTrue(any("not a valid ISO date" in b for b in result["blockers"]))

    def test_due_date_expired_is_blocker(self):
        data = base_data()
        data["standards"][0]["due_date"] = "2026-01-01"
        result = compute.compute(data)
        self.assertFalse(result["ok"])
        self.assertTrue(any("certificate expired" in b for b in result["blockers"]))

    def test_calibration_date_missing_is_blocker(self):
        data = base_data()
        data["uut"].pop("calibration_date")
        result = compute.compute(data)
        self.assertFalse(result["ok"])
        self.assertTrue(any("Calibration date is missing" in b for b in result["blockers"]))

    def test_calibration_date_invalid_is_blocker(self):
        data = base_data()
        data["uut"]["calibration_date"] = "16/12/2026"
        result = compute.compute(data)
        self.assertFalse(result["ok"])
        self.assertTrue(any("Calibration date" in b and "not a valid ISO date" in b for b in result["blockers"]))

    def test_allowed_field_is_ignored(self):
        data = base_data()
        data["standards"][0]["allowed"] = "N"
        result = compute.compute(data)
        self.assertTrue(result["ok"], result["blockers"])
        self.assertFalse(any("not allowed" in b for b in result["blockers"]))

    def test_point_outside_certificate_range_is_blocker(self):
        data = base_data()
        data["standards"][0]["corrections"] = [
            {"setpoint": 0, "correction": 0},
            {"setpoint": 20, "correction": 0},
        ]
        data["points"] = [{"setpoint": 50, "uut": [50.0], "std": [50.0]}]
        result = compute.compute(data)
        self.assertFalse(result["ok"])
        self.assertTrue(any("extrapolation is not allowed" in b for b in result["blockers"]))


class ExpressionRobustnessTests(unittest.TestCase):
    def test_huge_power_is_blocker_not_crash(self):
        data = base_data()
        data["components"] = [{
            "name": "Extreme", "type": "B", "value": "1",
            "divisor": "1", "c": 1, "dof": "9^9^9", "domain": "uut",
        }]
        result = compute.compute(data)
        self.assertFalse(result["ok"])
        self.assertTrue(any("Extreme" in b and "cannot be evaluated" in b for b in result["blockers"]))

    def test_zero_negative_power_is_blocker_not_crash(self):
        data = base_data()
        data["components"] = [{
            "name": "ZeroPower", "type": "B", "value": "0^-1",
            "divisor": "1", "c": 1, "dof": "inf", "domain": "uut",
        }]
        result = compute.compute(data)
        self.assertFalse(result["ok"])
        self.assertTrue(any("ZeroPower" in b and "cannot be evaluated" in b for b in result["blockers"]))

    def test_huge_power_in_tolerance_is_blocker(self):
        data = base_data()
        data["conformity"] = {
            "enabled": True, "mode": "simple", "tolerance": "9^9^9",
            "guard": "0", "rule_text": "",
        }
        result = compute.compute(data)
        self.assertFalse(result["ok"])
        self.assertTrue(any("conformity.tolerance" in b for b in result["blockers"]))


class UnitConversionTests(unittest.TestCase):
    def test_10mv_equals_1000a_ratio(self):
        data = base_data()
        data.update({
            "unit": "A",
            "conversion": {"from": "mV", "to": "A", "factor": 100},
        })
        data["uut"]["resolution"] = 1
        data["standards"][0].update({
            "unit": "mV", "resolution": 0.01, "cert_u": 0.01, "cert_k": 2,
            "corrections": [
                {"setpoint": 0, "correction": 0},
                {"setpoint": 20, "correction": 0},
            ],
        })
        data["points"] = [{"setpoint": 1000, "uut": [1000.0], "std": [10.0]}]
        data["components"] = [{
            "name": "Standard certificate", "type": "B", "value": "std.cert_u",
            "divisor": "std.cert_k", "c": 1, "dof": "inf", "domain": "std",
        }]
        result = compute.compute(data)
        self.assertTrue(result["ok"], result["blockers"])
        point = result["points"][0]
        self.assertAlmostEqual(point["std_corrected"], 1000.0, places=9)
        self.assertAlmostEqual(point["deviation"], 0.0, places=9)
        comp = point["components"][0]
        self.assertAlmostEqual(comp["ui"], 0.005, places=12)
        self.assertAlmostEqual(comp["c"], 100.0, places=12)
        self.assertAlmostEqual(point["U_computed"], 1.0, places=9)

    def test_degc_to_degf_offset_and_delta_scaling(self):
        data = base_data()
        data.update({"unit": "°F", "conversion": {"from": "deg C", "to": "deg F"}})
        data["uut"]["resolution"] = 0.1
        data["standards"][0].update({
            "unit": "deg C", "resolution": 0.01, "cert_u": 0.1, "cert_k": 2,
            "corrections": [
                {"setpoint": 0, "correction": 2},
                {"setpoint": 20, "correction": 2},
            ],
        })
        data["points"] = [{"setpoint": 50, "uut": [50.0], "std": [10.0]}]
        data["components"] = [{
            "name": "Standard certificate", "type": "B", "value": "std.cert_u",
            "divisor": "std.cert_k", "c": 1, "dof": "inf", "domain": "std",
        }]
        result = compute.compute(data)
        self.assertTrue(result["ok"], result["blockers"])
        conv = result["conversion"]
        self.assertAlmostEqual(conv["factor"], 1.8, places=9)
        self.assertAlmostEqual(conv["offset"], 32.0, places=9)
        point = result["points"][0]
        self.assertAlmostEqual(point["std_corrected"], 53.6, places=9)
        self.assertAlmostEqual(point["deviation"], -3.6, places=9)
        comp = point["components"][0]
        self.assertAlmostEqual(comp["ui"], 0.05, places=12)
        self.assertAlmostEqual(comp["c"], 1.8, places=9)
        self.assertAlmostEqual(point["U_computed"], 0.18, places=9)

    def test_correction_in_volts_converted_to_mv_before_scaling(self):
        data = base_data()
        data.update({
            "unit": "A",
            "conversion": {"from": "mV", "to": "A", "factor": 100},
        })
        data["uut"]["resolution"] = 1
        data["standards"][0].update({
            "unit": "mV", "resolution": 0.01, "cert_u": 0.01, "cert_k": 2,
            # 0.005 V converted to 5 mV before input; reading is 10 mV
            "corrections": [
                {"setpoint": 0, "correction": 5},
                {"setpoint": 20, "correction": 5},
            ],
        })
        data["points"] = [{"setpoint": 1500, "uut": [1500.0], "std": [10.0]}]
        data["components"] = [{
            "name": "Standard certificate", "type": "B", "value": "std.cert_u",
            "divisor": "std.cert_k", "c": 1, "dof": "inf", "domain": "std",
        }]
        result = compute.compute(data)
        self.assertTrue(result["ok"], result["blockers"])
        point = result["points"][0]
        self.assertEqual(point["corrections"][0]["value"], 5.0)
        self.assertEqual(point["corrections"][0]["value_uut"], 500.0)
        self.assertAlmostEqual(point["std_corrected"], 1500.0, places=9)
        self.assertAlmostEqual(point["deviation"], 0.0, places=9)

    def test_conversion_rejections(self):
        data = base_data()
        data["conversion"] = {"from": "mV", "to": "A", "factor": 100}
        # unit still V, must match conversion.to
        result = compute.compute(data)
        self.assertFalse(result["ok"])
        self.assertTrue(any("does not match conversion.to" in b for b in result["blockers"]))

        data = base_data()
        data["conversion"] = {"from": "V", "to": "mV", "factor": 1}
        data["unit"] = "mV"
        result = compute.compute(data)
        self.assertFalse(result["ok"])
        self.assertTrue(any("does not match unit conversion" in b for b in result["blockers"]))

        data = base_data()
        data.update({"unit": "A", "conversion": {"from": "mV", "to": "A"}})
        data["standards"][0]["unit"] = "mV"
        result = compute.compute(data)
        self.assertFalse(result["ok"])
        self.assertTrue(any("conversion.factor is required" in b for b in result["blockers"]))

    def test_domain_mismatch_and_missing_domain_are_blockers(self):
        data = base_data()
        data.update({"unit": "A", "conversion": {"from": "mV", "to": "A", "factor": 100}})
        data["standards"][0]["unit"] = "mV"
        data["components"] = [{
            "name": "Standard certificate", "type": "B", "value": "std.cert_u",
            "divisor": "std.cert_k", "c": 1, "dof": "inf", "domain": "uut",
        }]
        result = compute.compute(data)
        self.assertFalse(result["ok"])
        self.assertTrue(any("domain is 'uut'" in b for b in result["blockers"]))

        data["components"][0].pop("domain")
        result = compute.compute(data)
        self.assertFalse(result["ok"])
        self.assertTrue(any("field 'domain'" in b for b in result["blockers"]))


class RegressionTests(unittest.TestCase):
    def test_example_general(self):
        data = json.loads((ROOT / "examples" / "input.example.json").read_text())
        result = compute.compute(data)
        self.assertTrue(result["ok"], result["blockers"])

    def test_show_logo_only_above_half_scope(self):
        data = json.loads((ROOT / "examples" / "input.example.json").read_text())
        for lo, hi, expected in ((0, 600, True), (0, 25, False), (0, 35, True), (0, 5, False)):
            with self.subTest(lo=lo, hi=hi):
                item = copy.deepcopy(data)
                item["cmc"] = [{"lo": lo, "hi": hi, "u": 0.37}]
                result = compute.compute(item)
                self.assertTrue(result["ok"], result["blockers"])
                self.assertEqual(result["accreditation"]["show_logo"], expected)


class EnvironmentMissingTests(unittest.TestCase):
    def _template(self, body):
        import tempfile
        handle = tempfile.NamedTemporaryFile(
            "w", suffix=".tex", delete=False, encoding="utf-8"
        )
        handle.write("\\documentclass{article}\\begin{document}" + body
                     + "\\end{document}\n")
        handle.close()
        self.addCleanup(os.unlink, handle.name)
        return handle.name

    def test_txt_accepts_explicit_missing_marker(self):
        registry = txt_input.terms.load_registry()
        local_maps = {
            "keys": {}, "table": {}, "values": {}, "component": {},
            "profiles": {}, "profile_tables": {},
        }
        for canonical in ("env_temperature", "env_humidity"):
            spec = registry["inputs"][canonical]
            for marker in ("N/A", "-"):
                with self.subTest(canonical=canonical, marker=marker):
                    value = txt_input._parse_value(
                        canonical, spec, marker, 1, local_maps, registry
                    )
                    self.assertEqual(value, marker)

    def test_compute_allows_explicit_na_environment(self):
        data = base_data()
        data["environment"] = {
            "temperature": {"readings": "N/A"},
            "humidity": {"readings": "-"},
        }
        result = compute.compute(data)
        self.assertTrue(result["ok"], result["blockers"])
        self.assertEqual(result["environment"], {})

    def test_compute_keeps_numeric_environment_when_other_side_na(self):
        data = base_data()
        data["environment"] = {
            "temperature": {"readings": "N/A"},
            "humidity": {
                "readings": [50.1, 50.2],
                "resolution": 0.1,
                "cert_u": 1.2,
                "cert_k": 2,
                "unit": "%RH",
            },
        }
        result = compute.compute(data)
        self.assertTrue(result["ok"], result["blockers"])
        self.assertNotIn("temperature", result["environment"])
        self.assertIn("humidity", result["environment"])

    def test_preflight_accepts_explicit_na_and_still_blocks_absent(self):
        template = self._template(
            "{{ENV_TEMPERATURE}} {{ENV_HUMIDITY}} "
            "{{ENV_TEMPERATURE_RAW}} {{ENV_TEMPERATURE_UNIT}} "
            "{{ENV_HUMIDITY_RAW}} {{ENV_HUMIDITY_UNIT}}"
        )
        data = base_data()
        data["environment"] = {
            "temperature": {"readings": "N/A"},
            "humidity": {"readings": "N/A"},
        }
        result = compute.compute(data)
        report = preflight.check_template(data, result, template)
        self.assertTrue(report["ok"], report["missing"])
        values = render.build_values(data, result)
        self.assertIsInstance(values["ENV_TEMPERATURE"], render.ExplicitValue)
        self.assertEqual(values["ENV_TEMPERATURE_UNIT"], "")

        absent = base_data()
        absent_result = compute.compute(absent)
        absent_report = preflight.check_template(absent, absent_result, template)
        self.assertFalse(absent_report["ok"])
        tokens = {item["token"] for item in absent_report["missing"]}
        self.assertIn("ENV_TEMPERATURE", tokens)

    def test_lowercase_na_is_normalized(self):
        registry = txt_input.terms.load_registry()
        local_maps = {
            "keys": {}, "table": {}, "values": {}, "component": {},
            "profiles": {}, "profile_tables": {},
        }
        text_spec = registry["inputs"]["barometer"]
        self.assertEqual(
            txt_input._parse_value(
                "barometer", text_spec, "n/a", 1, local_maps, registry
            ),
            "N/A",
        )
        env_spec = registry["inputs"]["env_temperature"]
        self.assertEqual(
            txt_input._parse_value(
                "env_temperature", env_spec, "n/a", 1, local_maps, registry
            ),
            "N/A",
        )
        values = render.build_values(
            {"barometer": "n/a", "gravitation": "n/a", "uut": {}},
            {"points": [], "uut": {}},
        )
        self.assertIsInstance(values["BAROMETER"], render.ExplicitValue)
        self.assertEqual(values["BAROMETER"], "N/A")
        self.assertEqual(values["GRAVITATION"], "N/A")

        data = base_data()
        data["environment"] = {
            "temperature": {"readings": "n/a"},
            "humidity": {"readings": "n/a"},
        }
        result = compute.compute(data)
        self.assertTrue(result["ok"], result["blockers"])
        self.assertEqual(result["environment"], {})
        env_values = render.build_values(data, result)
        self.assertIsInstance(env_values["ENV_TEMPERATURE"], render.ExplicitValue)
        self.assertEqual(env_values["ENV_TEMPERATURE"], "N/A")

        import tempfile
        handle = tempfile.NamedTemporaryFile(
            "w", suffix=".tex", delete=False, encoding="utf-8"
        )
        handle.write(
            "\\documentclass{article}\\begin{document} "
            "{{ENV_TEMPERATURE}} {{ENV_HUMIDITY}} "
            "{{ENV_TEMPERATURE_RAW}} {{ENV_HUMIDITY_RAW}} "
            "{{ENV_TEMPERATURE_UNIT}}{{ENV_HUMIDITY_UNIT}}"
            "\\end{document}\n"
        )
        handle.close()
        self.addCleanup(os.unlink, handle.name)
        report = preflight.check_template(data, result, handle.name)
        self.assertTrue(report["ok"], report["missing"])


class InstrumentBlockTests(unittest.TestCase):
    def _standards(self):
        return [
            {
                "asset_id": "STD1", "name": "Calibrator", "role": "standard",
                "certificate_number": "CERT-1", "due_date": "2027-01-01",
                "traceability": "KAN",
            },
            {
                "asset_id": "ENV1", "name": "Thermohygro", "role": "environment",
                "certificate_number": "CERT-2", "due_date": "2027-05-07",
                "traceability": "KAN",
            },
        ]

    def test_expand_instrument_blocks_and_roles(self):
        block = (
            "[[INSTRUMENTS_BEGIN]]\n"
            "{{INST_ROLE}}|{{INST_NAME}}|{{INST_ASSET_ID}}|"
            "{{INST_CERTIFICATE}}|{{INST_DUE_DATE}}|{{INST_TRACEABILITY}}\n"
            "[[INSTRUMENTS_END]]"
        )
        expanded = render.expand_instruments_tex(block, self._standards())
        self.assertIn("{{INST1_NAME}}", expanded)
        self.assertIn("{{INST2_NAME}}", expanded)
        self.assertIn("{{INST1_CERTIFICATE}}", expanded)

        only_std = render.expand_instruments_tex(
            "[[INSTRUMENTS_BEGIN:standard]]\n{{INST_NAME}}\n"
            "[[INSTRUMENTS_END]]",
            self._standards(),
        )
        self.assertIn("{{INST1_NAME}}", only_std)
        self.assertNotIn("{{INST2_NAME}}", only_std)

        only_env = render.expand_instruments_tex(
            "[[INSTRUMENTS_BEGIN:environment]]\n{{INST_NAME}}\n"
            "[[INSTRUMENTS_END]]",
            self._standards(),
        )
        self.assertIn("{{INST2_NAME}}", only_env)
        self.assertNotIn("{{INST1_NAME}}", only_env)

        empty = render.expand_instruments_tex(block, [self._standards()[0]])
        self.assertIn("{{INST1_NAME}}", empty)
        self.assertNotIn("{{INST2_NAME}}", empty)

    def test_values_and_preflight_for_instrument_block(self):
        data = base_data()
        std = copy.deepcopy(base_data()["standards"][0])
        std.update({
            "asset_id": "STD1", "name": "Calibrator",
            "certificate_number": "CERT-1", "traceability": "KAN",
        })
        data["standards"] = [std, {
            "asset_id": "ENV1", "name": "Thermohygro",
            "role": "environment", "due_date": "2027-05-07",
            "certificate_number": "CERT-2", "traceability": "KAN",
        }]
        result = compute.compute(data)
        self.assertTrue(result["ok"], result["blockers"])
        values = render.build_values(data, result)
        self.assertEqual(values["INST1_NAME"], "Calibrator")
        self.assertEqual(values["INST2_ROLE"], "environment")
        self.assertEqual(values["INST2_CERTIFICATE"], "CERT-2")

        import tempfile
        handle = tempfile.NamedTemporaryFile(
            "w", suffix=".tex", delete=False, encoding="utf-8"
        )
        handle.write(
            "\\documentclass{article}\\begin{document}\n"
            "\\begin{tabular}{ll}\n"
            "[[INSTRUMENTS_BEGIN]]\n"
            "{{INST_NAME}} & {{INST_ASSET_ID}} & {{INST_CERTIFICATE}} \\\\\n"
            "[[INSTRUMENTS_END]]\n"
            "\\end{tabular}\n"
            "\\end{document}\n"
        )
        handle.close()
        self.addCleanup(os.unlink, handle.name)
        report = preflight.check_template(data, result, handle.name)
        self.assertTrue(report["ok"], report["missing"])

    def test_template_registry_validates_instrument_markers(self):
        spec = template_registry.profile_spec("general")
        valid = (
            "\\documentclass{article}\\begin{document}\n"
            "[[INSTRUMENTS_BEGIN:standard]]{{INST_NAME}}{{INST_DUE_DATE}}"
            "[[INSTRUMENTS_END]]\n\\end{document}\n"
        )
        _, markers, issues = template_registry.inspect_template_source(valid, spec)
        self.assertEqual(issues, [])
        self.assertEqual(markers["instrument_blocks"], 1)

        outside = "\\documentclass{article}\\begin{document}\n{{INST_NAME}}\n\\end{document}\n"
        _, _, issues = template_registry.inspect_template_source(outside, spec)
        self.assertIn("instrument_token_outside_block", {item["code"] for item in issues})

        bad_role = (
            "\\documentclass{article}\\begin{document}\n"
            "[[INSTRUMENTS_BEGIN:other]]{{INST_NAME}}[[INSTRUMENTS_END]]\n"
            "\\end{document}\n"
        )
        _, _, issues = template_registry.inspect_template_source(bad_role, spec)
        self.assertIn("unknown_instrument_role", {item["code"] for item in issues})


class DateFormatTests(unittest.TestCase):
    def test_fmt_date_default_and_override(self):
        old_path = render.USER_PREFERENCES_FILE
        try:
            render.USER_PREFERENCES_FILE = os.path.join(
                os.path.dirname(old_path), "missing-preferences-for-test.json"
            )
            self.assertEqual(render.fmt_date("2026-12-16"), "16-12-26")
        finally:
            render.USER_PREFERENCES_FILE = old_path
        self.assertEqual(render.fmt_date("2026-12-16", "%d/%m/%Y"), "16/12/2026")
        self.assertEqual(render.fmt_date("2026-12-16", "%Y-%m-%d"), "2026-12-16")
        self.assertEqual(render.fmt_date("not-a-date"), "not-a-date")
        self.assertEqual(render.fmt_date(""), "-")

    def test_fmt_date_reads_user_preferences(self):
        import tempfile
        old_path = render.USER_PREFERENCES_FILE
        handle = tempfile.NamedTemporaryFile(
            "w", suffix=".json", delete=False, encoding="utf-8"
        )
        handle.write('{"date_format": "%d/%m/%Y"}')
        handle.close()
        self.addCleanup(os.unlink, handle.name)
        try:
            render.USER_PREFERENCES_FILE = handle.name
            self.assertEqual(render.fmt_date("2026-12-16"), "16/12/2026")
            self.assertEqual(render.instrument_field_values({
                "due_date": "2027-05-07", "name": "X",
            })["DUE_DATE"], "07/05/2027")
        finally:
            render.USER_PREFERENCES_FILE = old_path



class CompositionTests(unittest.TestCase):
    def _install_fixture_profile(self):
        import shutil
        import tempfile
        folder = tempfile.mkdtemp(prefix="fixture_profile_")
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        profile_dir = os.path.join(folder, "fixture")
        os.makedirs(profile_dir)
        manifest = {
            "name": "fixture",
            "version": "1.0.0",
            "result_schema_version": 1,
            "description": "Test-only minimal profile for core composition tests.",
            "defaults": {"result_mode": "deviation"},
            "terms": {
                "keys": {"factor": {"type": "number"}},
                "table": {
                    "label_column": "side",
                    "columns": ["start", "end"],
                    "row_labels": ["uut", "standard"],
                },
                "tokens": {
                    "scalars": {"FIXTURE_LABEL": "fixture label"},
                    "row_groups": {"RAW_": {"fields": ["NO"]}},
                },
            },
            "hooks": {
                "file": "hooks.py",
                "functions": ["validate", "compute", "present"],
            },
        }
        hooks = """from collections import UserDict


def validate(data, manifest):
    return []


def compute(data, api, manifest):
    points = []
    for item in data.get("points") or []:
        uut = [float(x) for x in item.get("uut", [])]
        std = [float(x) for x in item.get("std", [])]
        uut_mean = api["mean"](uut)
        std_mean = api["mean"](std)
        deviation = uut_mean - std_mean
        points.append({
            "setpoint": float(item["setpoint"]),
            "uut_readings": uut,
            "std_readings": std,
            "std_readings_raw": std,
            "std_mean_raw": std_mean,
            "std_mean": std_mean,
            "std_corrected": std_mean,
            "uut_mean": uut_mean,
            "deviation": deviation,
            "correction": -deviation,
            "result_value": deviation,
            "uut_resolution": (data.get("uut") or {}).get("resolution"),
        })
    label = data.get("label") or "Fixture"
    return {"sections": [{
        "id": label,
        "label": label,
        "quantity": data.get("quantity") or label,
        "unit": data.get("unit") or "",
        "std_unit": data.get("unit") or "",
        "result_mode": data.get("result_mode") or "deviation",
        "points": points,
        "conformity": data.get("conformity") or {
            "enabled": False, "mode": "simple", "tolerance": None,
            "guard": None, "rule_text": "", "basis": "standard",
        },
        "profile_tokens": {"FIXTURE_LABEL": label},
        "profile_row_groups": {"RAW_": len(points)},
    }]}


def present(result, manifest):
    return UserDict({})
"""
        with open(os.path.join(profile_dir, "profile.json"), "w", encoding="utf-8") as handle:
            handle.write(json.dumps(manifest))
        with open(os.path.join(profile_dir, "hooks.py"), "w", encoding="utf-8") as handle:
            handle.write(hooks)
        old_terms_dir = terms.PROFILES_DIR
        old_compute_dir = compute.PROFILES_DIR
        terms.PROFILES_DIR = folder
        compute.PROFILES_DIR = folder
        self.addCleanup(setattr, terms, "PROFILES_DIR", old_terms_dir)
        self.addCleanup(setattr, compute, "PROFILES_DIR", old_compute_dir)

    def test_composed_general_and_fixture_report(self):
        self._install_fixture_profile()
        base = base_data()
        data = copy.deepcopy(base)
        data["sections"] = [
            {
                "label": "Voltage",
                "unit": "V",
                "quantity": "Voltage",
                "points": copy.deepcopy(base["points"]),
                "standards": copy.deepcopy(base["standards"]),
                "components": copy.deepcopy(base["components"]),
                "cmc": [{"lo": 0, "hi": 10, "u": 0.01}],
            },
            {
                "profile": "fixture",
                "label": "Fixture",
                "unit": "V",
                "quantity": "Fixture",
                "points": [{"setpoint": 10, "uut": [10.2], "std": [10.0]}],
                "standards": copy.deepcopy(base["standards"]),
                "components": copy.deepcopy(base["components"]),
                "cmc": [{"lo": 0, "hi": 10, "u": 0.5}],
            },
        ]
        result = compute.compute(data)
        self.assertTrue(result["ok"], result["blockers"])
        self.assertEqual(len(result["sections"]), 2)
        self.assertEqual(
            [section.get("profile") for section in result["sections"]],
            ["general", "fixture"],
        )
        self.assertEqual(result["sections"][0]["points"][0]["cmc"], 0.01)
        fixture = result["sections"][-1]
        self.assertEqual(fixture["points"][0]["cmc"], 0.5)
        self.assertEqual(fixture["profile_tokens"]["FIXTURE_LABEL"], "Fixture")
        self.assertEqual(fixture["profile_row_groups"]["RAW_"], 1)

    def test_section_profile_parsing(self):
        self._install_fixture_profile()
        text = (
            "result_mode: deviation\n"
            "calibration_date: 28 dec 2026\n"
            "received_date: 28 dec 2026\n"
            "technician: Tech\n"
            "approver: App\n"
            "[t]\n"
            "asset_id: T1\n"
            "unit: V\n"
            "resolution: 0.1\n"
            "[s]\n"
            "quantity: Temp\n"
            "setpoint uut standard1\n"
            "10 10 10.1\n"
            "[s]\n"
            "profile: fixture\n"
            "factor: 2\n"
            "side start1 end1\n"
            "uut 1 2\n"
            "standard 1 2\n"
        )
        parsed = txt_input.parse_text(text, "<test>")
        sections = parsed[0]["data"]["sections"]
        self.assertEqual(sections[-1].get("profile"), "fixture")
        self.assertEqual(sections[-1]["profile_txt"]["keys"]["factor"], 2)
        self.assertEqual(
            sections[-1]["profile_txt"]["tables"][0]["label_column"], "side"
        )

    def test_profile_filtered_section_expansion_keeps_indices(self):
        text = (
            "[[SECTION_BEGIN:alpha]]A{{S1_PROFILE}}[[SECTION_END]]"
            "[[SECTION_BEGIN:beta]]B{{S1_PROFILE}}[[SECTION_END]]"
        )
        expanded, ok = render.expand_sections_tex(
            text, 3, profiles=["alpha", "alpha", "beta"]
        )
        self.assertTrue(ok)
        self.assertIn("A{{S1_PROFILE}}", expanded)
        self.assertIn("A{{S2_PROFILE}}", expanded)
        self.assertIn("B{{S3_PROFILE}}", expanded)
        self.assertNotIn("B{{S1_PROFILE}}", expanded)


class CoverageFactorTests(unittest.TestCase):
    def _dof2_data(self):
        data = base_data()
        data["components"] = [{
            "name": "Finite dof", "type": "A", "value": "1",
            "divisor": 1, "c": 1, "dof": 2, "domain": "uut",
        }]
        return data

    def test_default_is_fixed_k2(self):
        result = compute.compute(self._dof2_data())
        self.assertTrue(result["ok"], result["blockers"])
        point = result["points"][0]
        self.assertEqual(result["coverage_factor_mode"], "2")
        self.assertEqual(point["coverage_factor_mode"], "2")
        self.assertEqual(point["k"], 2.0)
        self.assertAlmostEqual(point["U_computed"], 2.0, places=9)
        values = render.build_section_values(self._dof2_data(), result, 1)
        self.assertEqual(values["S1_K_LABEL"], "K=2")

    def test_dof_mode_uses_student_t(self):
        data = self._dof2_data()
        data["coverage_factor_mode"] = "dof"
        result = compute.compute(data)
        self.assertTrue(result["ok"], result["blockers"])
        point = result["points"][0]
        expected_k = compute.t_ppf_95(2.0)
        self.assertEqual(result["coverage_factor_mode"], "dof")
        self.assertAlmostEqual(point["k"], expected_k, places=9)
        self.assertAlmostEqual(point["U_computed"], expected_k, places=9)
        values = render.build_section_values(data, result, 1)
        self.assertEqual(values["S1_K_LABEL"], "K=dof")

    def test_mode_aliases_and_invalid(self):
        for value, expected in (
            ("fixed2", "2"), ("welch_satterthwaite", "dof"),
        ):
            data = self._dof2_data()
            data["coverage_factor_mode"] = value
            result = compute.compute(data)
            self.assertTrue(result["ok"], result["blockers"])
            self.assertEqual(result["coverage_factor_mode"], expected)
        data = self._dof2_data()
        data["coverage_factor_mode"] = "invalid"
        result = compute.compute(data)
        self.assertFalse(result["ok"])
        self.assertTrue(any("coverage_factor_mode" in b for b in result["blockers"]))


if __name__ == "__main__":
    unittest.main()
