import contextlib
import copy
import io
import json
import os
import unittest
from datetime import date
from decimal import Decimal
from typing import Any, Dict, List, Optional

from payroll_cap_check import cli, samples
from payroll_cap_check.checks import audit, expected_rows
from payroll_cap_check.load import load_registers
from payroll_cap_check.model import Finding, load_year

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLES = os.path.join(os.path.dirname(HERE), "samples")


def build(reg: Dict[str, Any]) -> List[Finding]:
    out: List[Finding] = []
    for r in load_registers(json.dumps(reg)):
        out.extend(audit(r))
    return out


def run(argv: List[str], files: Optional[Dict[str, bytes]] = None) -> Any:
    out, err = io.StringIO(), io.StringIO()

    def reader(path: str) -> bytes:
        if files is None or path not in files:
            raise OSError(path)
        return files[path]

    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main(argv, reader if files is not None else None)
    return code, out.getvalue(), err.getvalue()


def one(name: str, patch: Dict[tuple, Dict[str, str]]) -> List[Finding]:
    days = samples.biweekly(date(2026, 1, 9), 26)
    people = [{"id": "A", "state": "CA", "days": days, "gross": ["10000.00"] * 26}]
    return build(samples.register(2026, people, patch))


def only(found: List[Finding], check: str, severity: str = "error") -> List[Finding]:
    return [f for f in found if f.check == check and f.severity == severity]


def rows_a(prior: Optional[Dict[str, Decimal]] = None, year: int = 2026) -> List[Dict[str, Decimal]]:
    days = samples.biweekly(date(year, 1, 9), 26)
    base = {"oasdi": Decimal(0), "medicare": Decimal(0), "futa": Decimal(0)}
    base.update(prior or {})
    return expected_rows(load_year(year), base, [(d, Decimal("10000.00")) for d in days])


class OasdiTests(unittest.TestCase):
    def test_oasdi_crossing_check(self) -> None:
        row = rows_a()[18]
        self.assertEqual(row["oasdi_wages"], Decimal("4500.00"))
        self.assertEqual(row["oasdi_ee"], Decimal("279.00"))
        self.assertEqual(row["oasdi_er"], Decimal("279.00"))

    def test_oasdi_stated_error(self) -> None:
        found = only(one("x", {(0, 18): {"oasdi_ee": "620.00"}}), "oasdi")
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0].where, "A:2026-09-18")
        self.assertEqual(found[0].message, "oasdi_ee stated 620.00, expected 279.00")

    def test_oasdi_after_cap_and_total(self) -> None:
        rows = rows_a()
        self.assertTrue(all(r["oasdi_ee"] == 0 for r in rows[19:]))
        self.assertEqual(sum((r["oasdi_ee"] for r in rows), Decimal(0)), Decimal("11439.00"))

    def test_oasdi_prior_wages(self) -> None:
        rows = rows_a({"oasdi": Decimal("2000.00")})
        self.assertEqual(sum((r["oasdi_wages"] for r in rows), Decimal(0)), Decimal("182500.00"))

    def test_oasdi_year_2027_base(self) -> None:
        rows = rows_a(None, 2027)
        self.assertEqual(sum((r["oasdi_wages"] for r in rows), Decimal(0)), Decimal("192300.00"))
        self.assertEqual(rows[19]["oasdi_wages"], Decimal("2300.00"))


class MedicareTests(unittest.TestCase):
    def test_addl_exact_threshold(self) -> None:
        self.assertEqual(rows_a()[19]["addl_medicare_wages"], Decimal(0))

    def test_addl_after_threshold(self) -> None:
        row = rows_a()[20]
        self.assertEqual(row["addl_medicare_wages"], Decimal("10000.00"))
        self.assertEqual(row["addl_medicare_ee"], Decimal("90.00"))
        self.assertEqual(row["addl_medicare_er"], Decimal(0))

    def test_addl_employer_share_error(self) -> None:
        found = only(one("x", {(0, 20): {"addl_medicare_er": "90.00"}}), "medicare")
        self.assertEqual(len(found), 1)
        self.assertIn("no employer share", found[0].message)

    def test_medicare_capped_error(self) -> None:
        found = only(one("x", {(0, 18): {"medicare_ee": "65.25", "medicare_er": "65.25"}}), "medicare")
        self.assertEqual([f.message for f in found], ["medicare_ee stated 65.25, expected 145.00", "medicare_er stated 65.25, expected 145.00"])


class FutaTests(unittest.TestCase):
    def valid_found(self) -> List[Finding]:
        return build(samples.valid())

    def test_futa_wages_per_employee(self) -> None:
        self.assertEqual(rows_a()[0]["futa_wages"], Decimal("7000.00"))
        days = samples.biweekly(date(2026, 1, 9), 26)
        b = expected_rows(load_year(2026), {"oasdi": Decimal(0), "medicare": Decimal(0), "futa": Decimal(0)}, [(d, Decimal("3076.93")) for d in days])
        c = expected_rows(load_year(2026), {"oasdi": Decimal(0), "medicare": Decimal(0), "futa": Decimal(0)}, [(d, Decimal("1234.57")) for d in days])
        self.assertEqual(b[2]["futa_wages"], Decimal("846.14"))
        self.assertEqual(c[5]["futa_wages"], Decimal("827.15"))

    def test_futa_quarter_liability(self) -> None:
        reg = samples.valid()
        self.assertEqual(reg["futa_quarters"][0], {"quarter": 1, "liability": "126.00", "deposit_required": False})
        self.assertEqual(self.valid_found(), [])

    def test_futa_deposit_flag_error(self) -> None:
        reg = samples.valid()
        reg["futa_quarters"][0]["deposit_required"] = True
        found = only(build(reg), "futa")
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0].where, "Q1")

    def test_credit_reduction_total(self) -> None:
        reg = samples.valid()
        self.assertEqual(reg["credit_reduction_total"], "315.00")
        reg["credit_reduction_total"] = "300.00"
        found = only(build(reg), "futa")
        self.assertEqual([f.message for f in found], ["credit_reduction_total stated 300.00, expected 315.00"])

    def test_credit_reduction_booked_early_warning(self) -> None:
        reg = samples.valid()
        reg["futa_quarters"][0]["credit_reduction"] = "315.00"
        found = build(reg)
        self.assertEqual(len(only(found, "futa", "warning")), 1)
        self.assertEqual(only(found, "futa"), [])

    def test_credit_reduction_unlisted_state_error(self) -> None:
        reg = samples.valid()
        reg["employees"][0]["suta_state"] = "VI"
        reg["employees"][0]["credit_reduction"] = "105.00"
        found = only(build(reg), "futa")
        self.assertIn("state VI is not on the 2026 credit-reduction list", found[0].message)

    def test_credit_reduction_null_year_error(self) -> None:
        found = only(build(samples.register(2027, samples.small(2027))), "futa")
        self.assertEqual(len(found), 1)
        self.assertIn("no declared_credit_reduction", found[0].message)

    def test_credit_reduction_declared(self) -> None:
        reg = samples.register(2027, samples.small(2027), None, None, {"declared_credit_reduction": {"CA": "0.01"}})
        self.assertEqual(build(reg), [])


class Form941Tests(unittest.TestCase):
    def test_form941_q1(self) -> None:
        f = samples.valid()["forms_941"][0]
        self.assertEqual((f["l5a_c1"], f["l5a_c2"], f["l5c_c2"]), ("85869.00", "10647.76", "2490.20"))

    def test_form941_q3(self) -> None:
        f = samples.valid()["forms_941"][2]
        self.assertEqual((f["l5a_c1"], f["l5c_c1"]), ("80369.00", "85869.00"))

    def test_form941_q4_addl(self) -> None:
        f = samples.valid()["forms_941"][3]
        self.assertEqual((f["l5a_c1"], f["l5c_c1"], f["l5d_c1"], f["l5d_c2"]), ("30180.50", "100180.50", "60000.00", "540.00"))

    def test_form941_addl_error(self) -> None:
        reg = samples.valid()
        reg["forms_941"][3]["l5d_c2"] = "1080.00"
        found = only(build(reg), "form941")
        self.assertEqual(found[0].message, "l5d_c2 stated 1080.00, expected 540.00")
        self.assertEqual(found[0].where, "Q4")

    def small_pay(self, l7: str) -> Dict[str, Any]:
        days = [date(2026, 1, 1 + n // 4) for n in range(100)]
        reg = samples.register(2026, [{"id": "A", "state": "NY", "days": days, "gross": ["100.08"] * 100}])
        reg["forms_941"][0]["l7"] = l7
        return reg

    def test_form941_fractions_of_cents(self) -> None:
        reg = self.small_pay("-0.61")
        self.assertEqual(build(reg), [])
        self.assertEqual(reg["forms_941"][0]["l5c_c1"], "10008.00")

    def test_form941_fractions_error(self) -> None:
        found = only(build(self.small_pay("0.00")), "form941")
        self.assertEqual([f.message for f in found], ["l7 stated 0.00, expected -0.61"])


class CliTests(unittest.TestCase):
    def test_valid_sample(self) -> None:
        code, out, err = run([os.path.join(SAMPLES, "valid.json")])
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out, "files: 1, registers: 1, errors: 0, warnings: 0" + chr(10))

    def test_fail_sample(self) -> None:
        code, out, err = run([os.path.join(SAMPLES, "fail.json")])
        self.assertEqual((code, err), (1, ""))
        self.assertIn("registers: 11, errors: 17, warnings: 0", out)

    def test_samples_match_generator(self) -> None:
        for name in ("valid", "fail"):
            with open(os.path.join(SAMPLES, name + ".json"), "r", encoding="utf-8") as fh:
                self.assertEqual(fh.read(), samples.text(name))

    def test_invalid_json_exit_2(self) -> None:
        code, out, err = run(["a.json"], {"a.json": b"{"})
        self.assertEqual((code, out, err), (2, "", "error: a.json: invalid JSON" + chr(10)))

    def test_year_not_in_rates(self) -> None:
        reg = samples.valid()
        reg["year"] = 2025
        code, out, err = run(["a.json"], {"a.json": json.dumps(reg).encode()})
        self.assertEqual((code, out, err), (2, "", "error: a.json: year 2025 is not in rates.json" + chr(10)))

    def test_pay_date_outside_year(self) -> None:
        reg = samples.valid()
        reg["employees"][0]["checks"][0]["pay_date"] = "2027-01-01"
        code, out, err = run(["a.json"], {"a.json": json.dumps(reg).encode()})
        self.assertEqual((code, out), (2, ""))
        self.assertIn("pay_date is outside year 2026", err)

    def test_negative_gross_and_missing_key(self) -> None:
        reg = samples.valid()
        reg["employees"][0]["checks"][0]["gross"] = "-1.00"
        code, out, err = run(["a.json"], {"a.json": json.dumps(reg).encode()})
        self.assertEqual(code, 2)
        self.assertIn("must not be negative", err)
        reg = samples.valid()
        del reg["employees"][0]["checks"][0]["stated"]["futa_wages"]
        code, out, err = run(["a.json"], {"a.json": json.dumps(reg).encode()})
        self.assertEqual(code, 2)
        self.assertIn("is missing futa_wages", err)

    def test_bad_date_and_file_errors(self) -> None:
        reg = samples.valid()
        reg["employees"][0]["checks"][0]["pay_date"] = "2026-13-01"
        self.assertEqual(run(["a.json"], {"a.json": json.dumps(reg).encode()})[0], 2)
        self.assertEqual(run(["a.json"], {"a.json": b"xx" * 600000})[2], "error: a.json: larger than 1000000 bytes" + chr(10))
        self.assertEqual(run(["a.json"], {"a.json": bytes([255, 254])})[2], "error: a.json: not valid UTF-8" + chr(10))
        self.assertEqual(run(["b.json"], {"a.json": b"{}"})[2], "error: b.json: cannot read file" + chr(10))

    def test_usage_errors(self) -> None:
        for argv in ([], ["--bogus"], [""], ["--json", "--json", "a.json"]):
            self.assertEqual(run(argv, {"a.json": b"{}"}), (2, "", "error: expected [--json] FILE..." + chr(10)))

    def test_json_output_and_list_case(self) -> None:
        reg = samples.failing()[:1]
        code, out, err = run(["--json", "a.json"], {"a.json": json.dumps(reg).encode()})
        data = json.loads(out)
        self.assertEqual((code, data["errors"], data["registers"], data["files"]), (1, 3, 1, 1))
        self.assertEqual(data["findings"][0]["where"], "oasdi-after-base/A:2026-01-23")

    def test_output_is_ascii(self) -> None:
        name = "caf" + chr(233) + ".json"
        code, out, err = run([name], {name: json.dumps(samples.failing()[:1]).encode()})
        self.assertTrue(out.isascii())
        self.assertIn("caf?.json:oasdi-after-base/A:2026-01-23", out)
