from datetime import date
from decimal import Decimal
from typing import Dict, List, Optional, Tuple

from .model import FORM_KEYS, STATED_KEYS, Finding, Register, YearRates, fmt, q2

ZERO = Decimal(0)
DEPOSIT_LIMIT = Decimal("500.00")


def quarter_of(day: date) -> int:
    return (day.month - 1) // 3 + 1


def expected_rows(rt: YearRates, prior: Dict[str, Decimal], rows: List[Tuple[date, Decimal]]) -> List[Dict[str, Decimal]]:
    oasdi, medicare, futa = prior["oasdi"], prior["medicare"], prior["futa"]
    out: List[Dict[str, Decimal]] = []
    for _day, gross in rows:
        wages = min(gross, max(ZERO, rt.oasdi_base - oasdi))
        addl = max(ZERO, medicare + gross - max(rt.addl_threshold, medicare))
        fw = min(gross, max(ZERO, rt.futa_base - futa))
        out.append(
            {
                "oasdi_wages": wages,
                "oasdi_ee": q2(wages * rt.oasdi),
                "oasdi_er": q2(wages * rt.oasdi),
                "medicare_ee": q2(gross * rt.medicare),
                "medicare_er": q2(gross * rt.medicare),
                "addl_medicare_wages": addl,
                "addl_medicare_ee": q2(addl * rt.addl),
                "addl_medicare_er": ZERO,
                "futa_wages": fw,
            }
        )
        oasdi += wages
        medicare += gross
        futa += fw
    return out


def form_lines(rt: YearRates, a: Decimal, c: Decimal, d: Decimal, withheld: Decimal) -> Dict[str, Decimal]:
    ca, cc, cd = q2(a * 2 * rt.oasdi), q2(c * 2 * rt.medicare), q2(d * rt.addl)
    exact = a * rt.oasdi + c * rt.medicare + d * rt.addl
    return {"l5a_c1": a, "l5a_c2": ca, "l5c_c1": c, "l5c_c2": cc, "l5d_c1": d, "l5d_c2": cd, "l5e": ca + cc + cd, "l7": q2(withheld - exact)}


def futa_plan(rt: YearRates, wages: Dict[int, Decimal], reduction: Decimal) -> Tuple[Dict[int, Decimal], Dict[int, bool]]:
    liability = {q: q2(wages.get(q, ZERO) * rt.futa_net) for q in (1, 2, 3, 4)}
    deposit: Dict[int, bool] = {}
    carry = ZERO
    for q in (1, 2, 3, 4):
        due = carry + liability[q] + (reduction if q == 4 else ZERO)
        deposit[q] = due > DEPOSIT_LIMIT
        carry = ZERO if deposit[q] else due
    return liability, deposit


def reductions_for(reg: Register) -> Optional[Dict[str, Decimal]]:
    return reg.rates.reductions if reg.rates.reductions is not None else reg.declared


def audit(reg: Register) -> List[Finding]:
    found: List[Finding] = []
    rt = reg.rates
    w0 = reg.label + "/" if reg.label else ""
    year = str(rt.year)

    def add(check: str, severity: str, where: str, message: str) -> None:
        found.append(Finding(check, severity, w0 + where, message))

    futa_by_q: Dict[int, Decimal] = {1: ZERO, 2: ZERO, 3: ZERO, 4: ZERO}
    sums: Dict[int, Dict[str, Decimal]] = {}
    reductions = reductions_for(reg)
    if reductions is None:
        add("futa", "error", year, "no credit-reduction list for " + year + " and no declared_credit_reduction")
    expected_total = ZERO
    for emp in reg.employees:
        rows = expected_rows(rt, emp.prior, [(c.day, c.gross) for c in emp.checks])
        emp_futa = ZERO
        for pc, ex in zip(emp.checks, rows):
            where = emp.ident + ":" + pc.day.isoformat()
            for key in STATED_KEYS:
                if pc.stated[key] != ex[key]:
                    check = "oasdi" if key.startswith("oasdi") else "futa" if key == "futa_wages" else "medicare"
                    msg = key + " stated " + fmt(pc.stated[key]) + ", expected " + fmt(ex[key])
                    if key == "addl_medicare_er":
                        msg += " (no employer share of Additional Medicare Tax)"
                    add(check, "error", where, msg)
            q = quarter_of(pc.day)
            futa_by_q[q] += ex["futa_wages"]
            emp_futa += ex["futa_wages"]
            s = sums.setdefault(q, {"a": ZERO, "c": ZERO, "d": ZERO, "w": ZERO})
            s["a"] += pc.stated["oasdi_wages"]
            s["c"] += pc.gross
            s["d"] += pc.stated["addl_medicare_wages"]
            s["w"] += pc.stated["oasdi_ee"] + pc.stated["medicare_ee"] + pc.stated["addl_medicare_ee"]
        rate = reductions.get(emp.state, ZERO) if reductions is not None else ZERO
        owed = q2(emp_futa * rate)
        expected_total += owed
        if emp.stated_reduction is not None and emp.stated_reduction != owed:
            where = emp.ident + ":" + year
            if rate == 0:
                add("futa", "error", where, "state " + emp.state + " is not on the " + year + " credit-reduction list, stated " + fmt(emp.stated_reduction))
            else:
                add("futa", "error", where, "credit_reduction stated " + fmt(emp.stated_reduction) + ", expected " + fmt(owed))
    if reg.reduction_total is not None and reg.reduction_total != expected_total:
        add("futa", "error", year, "credit_reduction_total stated " + fmt(reg.reduction_total) + ", expected " + fmt(expected_total))
    liability, deposit = futa_plan(rt, futa_by_q, expected_total)
    for fq in reg.futa:
        where = "Q" + str(fq.quarter)
        if fq.liability != liability[fq.quarter]:
            add("futa", "error", where, "liability stated " + fmt(fq.liability) + ", expected " + fmt(liability[fq.quarter]))
        if fq.deposit != deposit[fq.quarter]:
            add("futa", "error", where, "deposit_required stated " + str(fq.deposit).lower() + ", expected " + str(deposit[fq.quarter]).lower() + " (undeposited liability must exceed 500.00)")
        if fq.reduction is not None and fq.quarter < 4 and fq.reduction != 0:
            add("futa", "warning", where, "credit reduction " + fmt(fq.reduction) + " booked in Q" + str(fq.quarter) + "; it is due with the Q4 deposit")
        if fq.reduction is not None and fq.quarter == 4 and fq.reduction != expected_total:
            add("futa", "error", where, "credit_reduction stated " + fmt(fq.reduction) + ", expected " + fmt(expected_total))
    seen = set()
    for form in reg.forms:
        q = form.quarter
        seen.add(q)
        s = sums.get(q, {"a": ZERO, "c": ZERO, "d": ZERO, "w": ZERO})
        ln = form.lines
        where = "Q" + str(q)
        want = form_lines(rt, ln["l5a_c1"], ln["l5c_c1"], ln["l5d_c1"], s["w"])
        want["l5a_c1"], want["l5c_c1"], want["l5d_c1"] = s["a"], s["c"], s["d"]
        want["l5e"] = ln["l5a_c2"] + ln["l5c_c2"] + ln["l5d_c2"]
        want_lines = [(k, want[k]) for k in FORM_KEYS]
        for key, exp in want_lines:
            if ln[key] != exp:
                add("form941", "error", where, key + " stated " + fmt(ln[key]) + ", expected " + fmt(exp))
    for q in sorted(sums):
        if q not in seen and reg.forms:
            add("form941", "warning", "Q" + str(q), "no Form 941 line for Q" + str(q) + " although it has paychecks")
    return found
