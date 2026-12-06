import json
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional

from .model import (
    FORM_KEYS,
    STATED_KEYS,
    Employee,
    Form941,
    FutaQuarter,
    InputError,
    Paycheck,
    Register,
    load_year,
)


def read_text(raw: bytes, limit: int) -> str:
    if len(raw) > limit:
        raise InputError("larger than " + str(limit) + " bytes")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        raise InputError("not valid UTF-8")


def obj(value: Any, what: str) -> Dict[str, Any]:
    if not isinstance(value, dict):
        raise InputError(what + " must be an object")
    return value


def items(data: Dict[str, Any], key: str, what: str, required: bool) -> List[Any]:
    value = data.get(key)
    if value is None and not required:
        return []
    if not isinstance(value, list) or (required and not value):
        raise InputError(what + "." + key + (" must be a non-empty list" if required else " must be a list"))
    return value


def dec(value: Any, what: str) -> Decimal:
    if isinstance(value, str):
        if value == "" or value.strip() != value or "_" in value or not value.isascii():
            raise InputError(what + " is not a number")
        try:
            value = Decimal(value)
        except InvalidOperation:
            raise InputError(what + " is not a number")
    if isinstance(value, bool) or not isinstance(value, (Decimal, int)):
        raise InputError(what + " must be a number")
    value = Decimal(value)
    if not value.is_finite():
        raise InputError(what + " must be finite")
    if value != 0 and (value.adjusted() > 12 or value.adjusted() < -9):
        raise InputError(what + " is out of range")
    return value


def need(data: Dict[str, Any], key: str, what: str) -> Any:
    if data.get(key) is None:
        raise InputError(what + " is missing " + key)
    return data[key]


def money(data: Dict[str, Any], key: str, what: str) -> Decimal:
    d = dec(need(data, key, what), what + "." + key)
    if d < 0:
        raise InputError(what + "." + key + " must not be negative")
    return d


def day(value: Any, what: str) -> date:
    ok = isinstance(value, str) and len(value) == 10 and value[4] == "-" and value[7] == "-" and value.isascii()
    if ok and value.replace("-", "").isdigit():
        try:
            return date.fromisoformat(value)
        except ValueError:
            pass
    raise InputError(what + " is not a date (YYYY-MM-DD)")


def quarter(value: Any, what: str) -> int:
    d = dec(value, what + ".quarter")
    if d not in (1, 2, 3, 4):
        raise InputError(what + ".quarter must be 1, 2, 3 or 4")
    return int(d)


def rate_map(value: Any, what: str) -> Dict[str, Decimal]:
    out: Dict[str, Decimal] = {}
    for k, v in obj(value, what).items():
        r = dec(v, what + "." + str(k))
        if r < 0 or r > 1:
            raise InputError(what + "." + str(k) + " must be from 0 to 1")
        out[str(k)] = r
    return out


def parse_employee(raw: Any, year: int, n: int) -> Employee:
    e = obj(raw, "employee " + str(n))
    ident = need(e, "id", "employee " + str(n))
    if not isinstance(ident, str) or ident == "" or not ident.isascii() or ":" in ident or "/" in ident:
        raise InputError("employee " + str(n) + " id must be a plain ASCII string")
    what = "employee " + ident
    state = need(e, "suta_state", what)
    if not isinstance(state, str) or len(state) != 2 or not state.isalpha() or not state.isupper() or not state.isascii():
        raise InputError(what + ".suta_state must be two capital letters")
    prior = {"oasdi": Decimal(0), "medicare": Decimal(0), "futa": Decimal(0)}
    if e.get("prior_wages") is not None:
        p = obj(e["prior_wages"], what + ".prior_wages")
        for k in prior:
            if p.get(k) is not None:
                prior[k] = money(p, k, what + ".prior_wages")
    checks: List[Paycheck] = []
    for i, c in enumerate(items(e, "checks", what, True), 1):
        cw = what + " check " + str(i)
        cd = obj(c, cw)
        d = day(need(cd, "pay_date", cw), cw + ".pay_date")
        if d.year != year:
            raise InputError(cw + ".pay_date is outside year " + str(year))
        st = obj(need(cd, "stated", cw), cw + ".stated")
        checks.append(Paycheck(d, money(cd, "gross", cw), {k: money(st, k, cw + ".stated") for k in STATED_KEYS}))
    checks.sort(key=lambda c: c.day)
    red = None if e.get("credit_reduction") is None else money(e, "credit_reduction", what)
    return Employee(ident, state, prior, checks, red)


def parse_register(raw: Any, label: str) -> Register:
    r = obj(raw, "register")
    y = dec(need(r, "year", "register"), "register.year")
    if y != y.to_integral_value():
        raise InputError("register.year must be a whole number")
    rates = load_year(int(y))
    employees = [parse_employee(e, rates.year, n) for n, e in enumerate(items(r, "employees", "register", True), 1)]
    forms: List[Form941] = []
    for n, f in enumerate(items(r, "forms_941", "register", False), 1):
        fd = obj(f, "form " + str(n))
        lines = {k: dec(need(fd, k, "form " + str(n)), "form " + str(n) + "." + k) for k in FORM_KEYS}
        forms.append(Form941(quarter(need(fd, "quarter", "form " + str(n)), "form " + str(n)), lines))
    futa: List[FutaQuarter] = []
    for n, f in enumerate(items(r, "futa_quarters", "register", False), 1):
        fd = obj(f, "futa quarter " + str(n))
        flag = need(fd, "deposit_required", "futa quarter " + str(n))
        if not isinstance(flag, bool):
            raise InputError("futa quarter " + str(n) + ".deposit_required must be true or false")
        booked = None if fd.get("credit_reduction") is None else money(fd, "credit_reduction", "futa quarter " + str(n))
        futa.append(FutaQuarter(quarter(need(fd, "quarter", "futa quarter " + str(n)), "futa quarter " + str(n)), money(fd, "liability", "futa quarter " + str(n)), flag, booked))
    total = None if r.get("credit_reduction_total") is None else money(r, "credit_reduction_total", "register")
    declared = None if r.get("declared_credit_reduction") is None else rate_map(r["declared_credit_reduction"], "register.declared_credit_reduction")
    return Register(label, rates, employees, forms, futa, total, declared)


def load_registers(text: str) -> List[Register]:
    try:
        data = json.loads(text, parse_float=Decimal)
    except (ValueError, RecursionError):
        raise InputError("invalid JSON")
    if isinstance(data, list):
        if not data:
            raise InputError("file must hold an object or a non-empty list of objects")
        out: List[Register] = []
        for n, item in enumerate(data, 1):
            label = obj(item, "register " + str(n)).get("case")
            if label is not None and (not isinstance(label, str) or label == "" or not label.isascii() or "/" in label):
                raise InputError("case must be a plain ASCII string")
            out.append(parse_register(item, label or "case-" + str(n)))
        return out
    return [parse_register(data, "")]
