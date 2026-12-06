import copy
import json
import sys
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

from .checks import expected_rows, form_lines, futa_plan, quarter_of
from .model import NL, STATED_KEYS, fmt, load_year

Patch = Dict[Tuple[int, int], Dict[str, str]]
ZERO = Decimal(0)


def biweekly(first: date, count: int) -> List[date]:
    return [first + timedelta(days=14 * n) for n in range(count)]


def register(year: int, people: List[Dict[str, Any]], patch: Optional[Patch] = None, reduction_total: Optional[str] = None, extra: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    rt = load_year(year)
    patch = patch or {}
    employees: List[Dict[str, Any]] = []
    sums: Dict[int, Dict[str, Decimal]] = {}
    wages: Dict[int, Decimal] = {}
    total = ZERO
    reductions = rt.reductions or {}
    for i, p in enumerate(people):
        prior = {k: Decimal(p.get("prior", {}).get(k, "0")) for k in ("oasdi", "medicare", "futa")}
        days = p["days"]
        grosses = [Decimal(g) for g in p["gross"]]
        rows = expected_rows(rt, prior, list(zip(days, grosses)))
        checks: List[Dict[str, Any]] = []
        emp_futa = ZERO
        for n, (d, g, ex) in enumerate(zip(days, grosses, rows)):
            stated = {k: fmt(ex[k]) for k in STATED_KEYS}
            stated.update(patch.get((i, n), {}))
            checks.append({"pay_date": d.isoformat(), "gross": fmt(g), "stated": stated})
            q = quarter_of(d)
            s = sums.setdefault(q, {"a": ZERO, "c": ZERO, "d": ZERO, "w": ZERO})
            s["a"] += Decimal(stated["oasdi_wages"])
            s["c"] += g
            s["d"] += Decimal(stated["addl_medicare_wages"])
            s["w"] += Decimal(stated["oasdi_ee"]) + Decimal(stated["medicare_ee"]) + Decimal(stated["addl_medicare_ee"])
            wages[q] = wages.get(q, ZERO) + ex["futa_wages"]
            emp_futa += ex["futa_wages"]
        total += emp_futa * reductions.get(p["state"], ZERO)
        e: Dict[str, Any] = {"id": p["id"], "suta_state": p["state"], "checks": checks}
        if p.get("prior"):
            e["prior_wages"] = p["prior"]
        if p.get("credit_reduction"):
            e["credit_reduction"] = p["credit_reduction"]
        employees.append(e)
    forms = []
    for q in sorted(sums):
        s = sums[q]
        lines = {k: fmt(v) for k, v in form_lines(rt, s["a"], s["c"], s["d"], s["w"]).items()}
        forms.append(dict(lines, quarter=q))
    liability, deposit = futa_plan(rt, wages, total)
    quarters = [{"quarter": q, "liability": fmt(liability[q]), "deposit_required": deposit[q]} for q in (1, 2, 3, 4)]
    out: Dict[str, Any] = {"year": year, "employees": employees, "forms_941": forms, "futa_quarters": quarters}
    if reduction_total is not None:
        out["credit_reduction_total"] = reduction_total
    out.update(extra or {})
    return out


def valid() -> Dict[str, Any]:
    days = biweekly(date(2026, 1, 9), 26)
    people = [
        {"id": "A", "state": "CA", "days": days, "gross": ["10000.00"] * 26},
        {"id": "B", "state": "CA", "days": days, "gross": ["3076.93"] * 26},
        {"id": "C", "state": "CA", "days": days, "gross": ["1234.57"] * 26},
    ]
    return register(2026, people, None, "315.00")


def small(year: int = 2026, state: str = "CA") -> List[Dict[str, Any]]:
    days = [date(year, 1, 9), date(year, 1, 23), date(year, 2, 6)]
    prior = {"oasdi": "175000.00", "medicare": "195000.00"}
    return [{"id": "A", "state": state, "prior": prior, "days": days, "gross": ["10000.00"] * 3}]


def failing() -> List[Dict[str, Any]]:
    wide = {"oasdi_wages": "10000.00", "oasdi_ee": "620.00", "oasdi_er": "620.00"}
    cases: List[Tuple[str, Dict[str, Any]]] = []
    cases.append(("oasdi-after-base", register(2026, small(), {(0, 1): wide})))
    cases.append(("oasdi-crossing-full-gross", register(2026, small(), {(0, 0): wide})))
    cases.append(("addl-employer-share", register(2026, small(), {(0, 1): {"addl_medicare_er": "90.00"}})))
    cases.append(("medicare-capped", register(2026, small(), {(0, 1): {"medicare_ee": "0.00", "medicare_er": "0.00"}})))
    cases.append(("futa-after-base", register(2026, small(), {(0, 1): {"futa_wages": "7000.00"}})))
    base = register(2026, small())
    base["futa_quarters"][0]["deposit_required"] = True
    cases.append(("futa-deposit-flag", base))
    people = small(2026, "VI")
    people[0]["credit_reduction"] = "105.00"
    cases.append(("credit-reduction-unlisted-state", register(2026, people)))
    cases.append(("credit-reduction-no-list", register(2027, small(2027))))
    for name, key, bad in (("form941-c2", "l5a_c2", "1.00"), ("form941-c1", "l5a_c1", "1.00"), ("form941-l7", "l7", "0.00")):
        reg = register(2026, small())
        reg["forms_941"][0][key] = bad
        if key == "l5a_c2":
            f = reg["forms_941"][0]
            f["l5e"] = fmt(Decimal(f["l5a_c2"]) + Decimal(f["l5c_c2"]) + Decimal(f["l5d_c2"]))
        cases.append((name, reg))
    out = []
    for name, reg in cases:
        item = copy.deepcopy(reg)
        item["case"] = name
        out.append(item)
    return out


def text(name: str) -> str:
    data: Any = valid() if name == "valid" else failing()
    return json.dumps(data, separators=(",", ":")) + NL


def main(argv: List[str]) -> int:
    if len(argv) != 1 or argv[0] not in ("valid", "fail"):
        sys.stderr.write("error: expected valid or fail" + NL)
        return 2
    sys.stdout.write(text(argv[0]))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
