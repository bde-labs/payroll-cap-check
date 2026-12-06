import json
import os
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Dict, List, Optional

NL = chr(10)
MAX_BYTES = 1000000
CHECKS = ("oasdi", "medicare", "futa", "form941")
STATED_KEYS = (
    "oasdi_wages",
    "oasdi_ee",
    "oasdi_er",
    "medicare_ee",
    "medicare_er",
    "addl_medicare_wages",
    "addl_medicare_ee",
    "addl_medicare_er",
    "futa_wages",
)
FORM_KEYS = ("l5a_c1", "l5a_c2", "l5c_c1", "l5c_c2", "l5d_c1", "l5d_c2", "l5e", "l7")
CENT = Decimal("0.01")
RATES_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "rates.json")


class InputError(Exception):
    pass


def q2(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def fmt(value: Decimal) -> str:
    return format(q2(value), "f")


@dataclass
class YearRates:
    year: int
    oasdi_base: Decimal
    oasdi: Decimal
    medicare: Decimal
    addl: Decimal
    addl_threshold: Decimal
    futa_base: Decimal
    futa_net: Decimal
    reductions: Optional[Dict[str, Decimal]]


def load_year(year: int) -> YearRates:
    with open(RATES_PATH, "r", encoding="utf-8") as fh:
        table = json.load(fh)["years"]
    row = table.get(str(year))
    if row is None:
        raise InputError("year " + str(year) + " is not in rates.json")
    red = row["credit_reduction"]
    return YearRates(
        year,
        Decimal(row["oasdi_base"]),
        Decimal(row["oasdi"]),
        Decimal(row["medicare"]),
        Decimal(row["addl"]),
        Decimal(row["addl_threshold"]),
        Decimal(row["futa_base"]),
        Decimal(row["futa_gross"]) - Decimal(row["futa_max_credit"]),
        None if red is None else {k: Decimal(v) for k, v in red.items()},
    )


@dataclass
class Paycheck:
    day: date
    gross: Decimal
    stated: Dict[str, Decimal]


@dataclass
class Employee:
    ident: str
    state: str
    prior: Dict[str, Decimal]
    checks: List[Paycheck]
    stated_reduction: Optional[Decimal]


@dataclass
class Form941:
    quarter: int
    lines: Dict[str, Decimal]


@dataclass
class FutaQuarter:
    quarter: int
    liability: Decimal
    deposit: bool
    reduction: Optional[Decimal]


@dataclass
class Register:
    label: str
    rates: YearRates
    employees: List[Employee]
    forms: List[Form941]
    futa: List[FutaQuarter]
    reduction_total: Optional[Decimal]
    declared: Optional[Dict[str, Decimal]]


@dataclass
class Finding:
    check: str
    severity: str
    where: str
    message: str
