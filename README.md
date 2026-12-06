# payroll-cap-check

Check payroll tax caps and quarterly totals in local JSON files.

[![Checks](https://github.com/bde-labs/payroll-cap-check/actions/workflows/checks.yml/badge.svg)](https://github.com/bde-labs/payroll-cap-check/actions/workflows/checks.yml) ![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-blue) ![Dependencies](https://img.shields.io/badge/dependencies-zero-brightgreen) ![License](https://img.shields.io/badge/license-MIT-blue)

## Quickstart

From a checkout, run the sample:

```sh
python3 -B -m payroll_cap_check samples/valid.json
```

The final output line is:

```text
files: 1, registers: 1, errors: 0, warnings: 0
```

Run against your own file with:

```sh
uvx --from git+https://github.com/bde-labs/payroll-cap-check payroll-cap-check FILE.json
pipx install git+https://github.com/bde-labs/payroll-cap-check
payroll-cap-check FILE.json
```

## Contributing

Report issues at https://github.com/bde-labs/payroll-cap-check/issues and discuss changes at https://github.com/bde-labs/payroll-cap-check/discussions.

An offline checker for made-up pay registers. It rechecks the 2026 federal payroll-tax caps check by check (Social Security, Medicare and the employee-only Additional Medicare Tax, FUTA with its California credit reduction) and the employer's stated quarterly Form 941 lines. It only reads files.

This is an engineering demo on made-up data. It is not tax advice. `gross` is taken as already FICA and FUTA taxable: pre-tax deductions, fringe benefits and exempt pay are inputs and are not judged. Tips, sick pay, group-term life, section 3121(q), state taxes, income-tax withholding and Schedule B are out of scope.

## Run

```
python3 -B -m payroll_cap_check [--json] FILE...
bash check
```

A file is JSON: one register `{"year", "employees", "forms_941", "futa_quarters"}` or a non-empty list of registers, each with an optional `"case"` name.

- `employees`: `id`, `suta_state` (two capitals), optional `prior_wages` (`oasdi`, `medicare`, `futa`; a successor employer's carry-in, default 0), optional stated `credit_reduction`, and `checks`: `pay_date`, `gross` and `stated` with the nine keys `oasdi_wages`, `oasdi_ee`, `oasdi_er`, `medicare_ee`, `medicare_er`, `addl_medicare_wages`, `addl_medicare_ee`, `addl_medicare_er`, `futa_wages`.
- `forms_941` (optional): `quarter`, `l5a_c1`, `l5a_c2`, `l5c_c1`, `l5c_c2`, `l5d_c1`, `l5d_c2`, `l5e`, `l7`.
- `futa_quarters` (optional): `quarter`, `liability`, `deposit_required`, and an optional `credit_reduction` booked in that quarter.
- optional `credit_reduction_total` (the stated annual amount) and `declared_credit_reduction` (a state-to-rate map, used only for a year whose list in `payroll_cap_check/rates.json` is null).

`payroll_cap_check/rates.json` holds the rates and caps for 2026 and 2027 and the source links. The 2027 credit-reduction list is not final until 2027-11-10, so a 2027 register needs `declared_credit_reduction`.

Output: `<file>:<where> <check-id> <severity>: <message>` per finding, then a totals line. `where` is `<employee>:<pay_date>`, `Q<n>` or the year, with `<case>/` in front for list files. Exit 0: no `error`. Exit 1: an `error`. Exit 2: invalid input (one `error:` line on stderr and nothing on stdout).

## Checks

- `oasdi`: the employee's running total of taxable wages starts at `prior_wages.oasdi`; wages are min(gross, base minus that total), and the employee and employer tax are 6.2 percent of the wages, rounded half up to the cent. Tax after the base, or on the full gross of the crossing check, is an error.
- `medicare`: 1.45 percent each on all gross, never capped. Additional Medicare wages are the part of the running gross (starting at `prior_wages.medicare`) above 200,000; the 0.9 percent is the employee's only, so any `addl_medicare_er` other than zero is an error.
- `futa`: wages are the first 7,000 per employee (starting at `prior_wages.futa`); the quarter liability is wages times 0.6 percent. `deposit_required` must be true exactly when the undeposited liability (carried over from earlier quarters) is more than 500.00. The credit reduction is each employee's FUTA wages times the state's rate in the year's list, due with the Q4 deposit (a warning when a quarter before Q4 books it); a state not on the list that is charged, or a year with no list and no declared reduction, is an error.
- `form941`: per quarter of pay date, `l5a_c1`, `l5c_c1` and `l5d_c1` must equal the sums of the stated oasdi wages, the gross and the stated Additional Medicare wages; the tax columns are those lines times 0.124, 0.029 and 0.009; `l5e` is the sum of the three stated tax columns; `l7` is the stated employee withholding minus the exact employee share (6.2, 1.45 and 0.9 percent of the stated lines), rounded to the cent. Any difference is an error.

`python3 -B -m payroll_cap_check.samples valid` and `fail` print the two committed sample files.
