"""Спільне ядро: параметри року, податкові формули, календар строків.

Лише стандартна бібліотека. Гроші рахуються в Decimal, щоб копійки не «пливли».
"""
from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "data" / "params.json"
CENT = Decimal("0.01")
OK_STATUSES = {"signed", "in_force"}


class FopError(ValueError):
    """Помилка вхідних даних, яку треба показати людині, а не ховати."""


def utf8_stdout() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")


def money(x) -> Decimal:
    return Decimal(str(x)).quantize(CENT, ROUND_HALF_UP)


def amount(x, name="сума") -> Decimal:
    try:
        value = Decimal(str(x).replace(" ", "").replace("\u00a0", "").replace(",", "."))
    except ArithmeticError:
        raise FopError(f"{name}: «{x}» не є числом") from None
    if not value.is_finite():
        raise FopError(f"{name}: «{x}» не є числом")
    return value


def non_negative(x, name="сума") -> Decimal:
    value = amount(x, name)
    if value < 0:
        raise FopError(f"{name} не може бути від'ємною: {x}")
    return value


# ---------------------------------------------------------------- параметри

def raw_params() -> dict:
    return json.loads(DATA.read_text(encoding="utf-8"))


@dataclass(frozen=True)
class Params:
    year: int
    status: str
    law: str
    min_wage: Decimal
    subsistence: Decimal
    ep1_max: Decimal
    ep2_max: Decimal
    vz_fixed: Decimal
    esv_min: Decimal
    esv_max_base: Decimal
    esv_max: Decimal
    limits: dict
    rules: dict

    def limit(self, group: int) -> Decimal:
        return self.limits[int(group)]


def params(year: int) -> Params:
    data = raw_params()
    y = data["years"].get(str(year))
    if not y:
        known = ", ".join(sorted(data["years"]))
        raise FopError(
            f"Для {year} року немає показників (є: {known}). Не підставляйте торішні: "
            "знайдіть підписаний закон про бюджет і додайте рік у data/params.json."
        )
    if y["status"] not in OK_STATUSES:
        raise FopError(f"Показники {year} року мають статус «{y['status']}», а не підписаний закон. Розрахунок зупинено.")
    if "rules" not in y:
        raise FopError(f"Для {year} року немає блоку rules: ставки теж треба звірити й записати")
    r = y["rules"]
    mw, sub = Decimal(y["min_wage"]), Decimal(y["subsistence_able_bodied"])
    max_base = mw * r["esv_max_base_in_min_wages"]
    return Params(
        year=int(year), status=y["status"], law=y["law"], min_wage=mw, subsistence=sub,
        ep1_max=money(sub * Decimal(r["ep1_max_share_of_subsistence"])),
        ep2_max=money(mw * Decimal(r["ep2_max_share_of_min_wage"])),
        vz_fixed=money(mw * Decimal(r["vz_fixed_share_of_min_wage"])),
        esv_min=money(mw * Decimal(r["esv_rate"])),
        esv_max_base=max_base, esv_max=money(max_base * Decimal(r["esv_rate"])),
        limits={int(k): mw * v for k, v in r["limit_min_wages"].items()}, rules=r,
    )


# ---------------------------------------------------------------- розрахунки

def single_fixed(year: int, group: int, months: int = 12, ep_monthly=None, esv_exempt=False) -> dict:
    """1-2 група: фіксовані платежі. ep_monthly - фактична ставка громади."""
    if group not in (1, 2):
        raise FopError("Фіксовані платежі має лише 1 або 2 група")
    if not 0 <= months <= 12:
        raise FopError("Місяців має бути від 0 до 12")
    p = params(year)
    ceiling = p.ep1_max if group == 1 else p.ep2_max
    ep = ceiling if ep_monthly is None else money(non_negative(ep_monthly, "ставка ЄП"))
    if ep > ceiling:
        raise FopError(f"Ставка ЄП {ep} більша за граничну {ceiling} для {group} групи у {year} році")
    esv = Decimal(0) if esv_exempt else p.esv_min
    monthly = ep + p.vz_fixed + esv
    return {
        "рік": year, "група": group, "місяців": months,
        "ЄП на місяць": ep, "ВЗ на місяць": p.vz_fixed, "ЄСВ на місяць": esv,
        "разом на місяць": monthly, "разом за період": money(monthly * months),
        "ліміт доходу": p.limit(group),
        "увага": "Взято граничну ставку ЄП; перевірте рішення своєї громади" if ep_monthly is None else "Ставка ЄП вказана користувачем",
    }


def single_g3(year: int, income_ytd, income_prev=0, vat=False) -> dict:
    """3 група: до сплати за квартал із наростаючого доходу (без ПДВ у сумі доходу)."""
    p = params(year)
    ytd, prev = non_negative(income_ytd, "дохід"), non_negative(income_prev, "дохід попередніх періодів")
    if prev > ytd:
        raise FopError("Дохід попередніх періодів більший за наростаючий: перевірте повернення і період")
    rate = Decimal(p.rules["ep3_rate_vat" if vat else "ep3_rate_no_vat"])
    vz_rate, over_rate, limit = Decimal(p.rules["vz3_rate"]), Decimal(p.rules["ep_excess_rate"]), p.limit(3)

    def total(inc):
        within, over = min(inc, limit), max(inc - limit, Decimal(0))
        return money(within * rate), money(over * over_rate), money(inc * vz_rate)

    now, before = total(ytd), total(prev)
    over = max(ytd - limit, Decimal(0))
    out = {
        "рік": year, "ставка ЄП": rate, "дохід наростаючим": money(ytd), "дохід попередніх періодів": money(prev),
        "ЄП до сплати": now[0] - before[0], "ЄП 15% з перевищення": now[1] - before[1],
        "ВЗ до сплати": now[2] - before[2],
        "разом": sum(now) - sum(before),
        "ліміт доходу": limit, "використано ліміту, %": money(ytd / limit * 100), "перевищення": money(over),
    }
    if over:
        out["увага"] = ("Ліміт перевищено: 15% з перевищення і перехід на загальну систему; заява до 20 числа місяця "
                        "після кварталу (п. 293.8 ПКУ). ВЗ з перевищення порахований як 1% усього доходу: звірте з формою декларації.")
    return out


def fixed_excess(year: int, group: int, income) -> dict:
    """1-2 група: контроль ліміту і 15% з перевищення."""
    if group not in (1, 2):
        raise FopError("Для 3 групи використовуйте розрахунок g3")
    p, inc = params(year), non_negative(income, "дохід")
    over = max(inc - p.limit(group), Decimal(0))
    return {"ліміт доходу": p.limit(group), "дохід": money(inc), "використано ліміту, %": money(inc / p.limit(group) * 100),
            "перевищення": money(over), "ЄП 15%": money(over * Decimal(p.rules["ep_excess_rate"])),
            "що далі": ("Декларація за цей квартал протягом 40 днів після нього (пп. 296.5.1 ПКУ), сплата 15% ще за 10 днів; "
                        "заява на іншу групу або загальну систему до 20 числа місяця після кварталу (п. 293.8)") if over else "Ліміт не перевищено"}


def general(year: int, monthly_profit: list, esv_exempt=False, pay_min_on_zero=False) -> dict:
    """Загальна система за місячними чистими доходами (дохід мінус витрати, може бути від'ємним)."""
    if not 1 <= len(monthly_profit) <= 12:
        raise FopError("Потрібно від 1 до 12 місячних сум")
    p = params(year)
    profits = [amount(m, "чистий дохід") for m in monthly_profit]
    net = max(sum(profits), Decimal(0))
    bases = []
    for m in profits:
        if esv_exempt or (m <= 0 and not pay_min_on_zero):
            bases.append(Decimal(0))
        else:
            bases.append(min(max(m, p.min_wage), p.esv_max_base))
    esv = [money(b * Decimal(p.rules["esv_rate"])) for b in bases]
    pdfo, vz = money(net * Decimal(p.rules["pdfo_rate"])), money(net * Decimal(p.rules["vz_general_rate"]))
    out = {"рік": year, "чистий дохід": money(sum(profits)), "ПДФО 18%": pdfo, "ВЗ 5%": vz,
           "ЄСВ помісячно": esv, "ЄСВ разом": sum(esv), "разом": pdfo + vz + sum(esv)}
    if any(m <= 0 for m in profits) and not esv_exempt and not pay_min_on_zero:
        out["увага"] = "За місяці без прибутку ЄСВ не нараховано: ці місяці не йдуть у страховий стаж"
    return out


def compare(year: int, income, expenses, group2_ok=False, group1_ok=False) -> list:
    """Річне порівняння систем. Рівномірний дохід, повний рік, ЄСВ за себе сплачується, без ПДВ."""
    p = params(year)
    inc, exp = non_negative(income, "дохід"), non_negative(expenses, "витрати")
    rows = []
    for g, allowed in ((1, group1_ok), (2, group2_ok)):
        if not allowed:
            continue
        if inc > p.limit(g):
            rows.append({"система": f"ЄП {g} група", "податки": None, "примітка": "дохід вище ліміту"})
        else:
            rows.append({"система": f"ЄП {g} група", "податки": single_fixed(year, g)["разом за період"], "примітка": "гранична ставка ЄП"})
    if inc > p.limit(3):
        rows.append({"система": "ЄП 3 група 5%", "податки": None, "примітка": "дохід вище ліміту"})
    else:
        rows.append({"система": "ЄП 3 група 5%", "податки": single_g3(year, inc)["разом"] + p.esv_min * 12, "примітка": "ЄП 5% + ВЗ 1% + мін. ЄСВ"})
    # ЄСВ за себе сам є витратою (пп. 177.4.3): e = ставка * (прибуток - e), у межах мінімуму й максимуму
    monthly, rate = (inc - exp) / 12, Decimal(p.rules["esv_rate"])
    esv = Decimal(0) if monthly <= 0 else min(max(money(monthly * rate / (1 + rate)), p.esv_min), p.esv_max)
    net = max(inc - exp - esv * 12, Decimal(0))
    total = money(net * Decimal(p.rules["pdfo_rate"])) + money(net * Decimal(p.rules["vz_general_rate"])) + esv * 12
    note = "лише підтверджені витрати з переліку п. 177.4"
    if inc > Decimal(p.rules["vat_threshold"]):
        note += "; дохід понад 1 млн: обов'язкова реєстрація ПДВ, у сумі не враховано"
    rows.append({"система": "Загальна", "податки": total, "примітка": note})
    for r in rows:
        r["лишається"] = None if r["податки"] is None else money(inc - exp - r["податки"])
    return rows


def payroll(year: int, gross, main_job=True, disability=False, full_month=True) -> dict:
    """Один працівник за місяць. Без податкової соціальної пільги."""
    p, g = params(year), non_negative(gross, "нарахована зарплата")
    rate = Decimal("0.0841") if disability else Decimal(p.rules["esv_rate"])
    base = min(g, p.esv_max_base)
    topped = main_job and full_month and not disability and 0 < g < p.min_wage
    if topped:
        base = p.min_wage
    pdfo, vz, esv = money(g * Decimal(p.rules["pdfo_rate"])), money(g * Decimal(p.rules["vz_salary_rate"])), money(base * rate)
    out = {"нараховано": money(g), "ПДФО 18%": pdfo, "ВЗ 5%": vz, "на руки": money(g) - pdfo - vz,
           "ЄСВ роботодавця": esv, "повна вартість для ФОП": money(g) + esv}
    if topped:
        out["увага"] = "ЄСВ донараховано до мінімальної бази. Зарплата за повний місяць нижча за мінімальну: перевірте норму часу"
    return out


def esv_penalty(debt, days: int) -> dict:
    """Прострочений ЄСВ: штраф 20% + пеня 0,1% за день (ст. 25 Закону 2464-VI)."""
    d = non_negative(debt, "борг")
    if days < 0:
        raise FopError("Кількість днів не може бути від'ємною")
    if days == 0:
        return {"штраф 20%": money(0), "пеня": money(0), "разом санкцій": money(0)}
    fine, pen = money(d * Decimal("0.2")), money(d * Decimal("0.001") * days)
    return {"штраф 20%": fine, "пеня": pen, "разом санкцій": fine + pen}


# ---------------------------------------------------------------- календар

def next_workday(d: date) -> date:
    while d.weekday() >= 5:
        d += timedelta(1)
    return d


def prev_workday(d: date) -> date:
    while d.weekday() >= 5:
        d -= timedelta(1)
    return d


@dataclass
class Deadline:
    safe: str       # коли зробити: робочий день не пізніше граничного
    legal: str      # граничний день за нормою (без перенесення для сплат)
    kind: str       # сплата | звіт | контроль
    title: str
    period: str
    amount: str     # сума або "" якщо залежить від доходу
    basis: str
    action: str     # ключ для gate.py


def _d(due: date, kind, title, period, basis, action, sum_=None) -> Deadline:
    legal = next_workday(due) if kind == "звіт" else due
    return Deadline(prev_workday(due).isoformat(), legal.isoformat(), kind, title, period,
                    "" if sum_ is None else str(money(sum_)), basis, action)


def _date(value, name) -> date:
    try:
        return date.fromisoformat(value)
    except (ValueError, TypeError):
        raise FopError(f"{name}: дата має бути у форматі РРРР-ММ-ДД") from None


def next_month(d: date) -> date:
    return date(d.year + d.month // 12, d.month % 12 + 1, 1)


def _check_period(x: dict, i: int) -> dict:
    q = {"system": "single", "group": 3, "vat": False, "ep_monthly": None, **x}
    where = f"periods[{i}]"
    if q["system"] not in ("single", "general"):
        raise FopError(f"{where}: system має бути single або general")
    if type(q["vat"]) is not bool:
        raise FopError(f"{where}: vat має бути true або false без лапок")
    if q["system"] == "general":
        q["group"] = None
    elif type(q["group"]) is not int or q["group"] not in (1, 2, 3):
        raise FopError(f"{where}: group має бути 1, 2 або 3 (4 група не підтримується)")
    elif q["vat"] and q["group"] != 3:
        raise FopError("На 1-2 групі ФОП не може бути платником ПДВ")
    ep = q["ep_monthly"]
    if ep is not None and not isinstance(ep, dict):
        raise FopError('ep_monthly записуйте з роком, бо ставка змінюється щороку: {"2027": "1500.00"}')
    q["from"] = _date(q.get("from"), f"{where}.from")
    if q["group"] in (1, 2) and q["from"].day != 1:
        raise FopError(f"{where}: ЄП 1-2 групи діє з 1 числа місяця (для нового ФОП з наступного після реєстрації)")
    return q


def check_profile(pr: dict) -> dict:
    """Перевіряє профіль і зводить його до списку periods (системи й групи в часі).

    Короткий запис (system, group, single_since) годиться, лише якщо від реєстрації нічого не змінювалося.
    """
    p = {"vat_period": "month", "employees": 0, "pays_individuals": False, "esv_exempt": False, "esv_exempt_reason": "",
         "esv_exempt_from": None, "employees_from": None, "employees_until": None,
         "registered_on": None, "single_since": None, "periods": None, "kveds_in_ep_registry": [], **pr}
    for k in ("esv_exempt", "pays_individuals"):
        if type(p[k]) is not bool:
            raise FopError(f"{k} має бути true або false без лапок")
    if type(p["employees"]) is not int or p["employees"] < 0:
        raise FopError("employees має бути цілим числом від 0")
    if p["vat_period"] not in ("month", "quarter"):
        raise FopError("vat_period має бути month або quarter")
    for k in ("esv_exempt_from", "employees_from", "employees_until"):
        p[k] = _date(p[k], k) if p[k] else None
    if p["esv_exempt"] and not p["esv_exempt_from"]:
        raise FopError("Вкажіть esv_exempt_from: з якої дати діє звільнення від ЄСВ. Платежі за попередні місяці лишаються")
    if p["periods"] and not p["registered_on"]:
        raise FopError("До periods потрібна registered_on: без неї календар вигадає строки за минуле")
    start = _date(p["registered_on"], "registered_on") if p["registered_on"] else date(1991, 1, 1)
    p["start"] = start
    if not p["periods"]:
        flat = {k: p[k] for k in ("system", "group", "vat", "ep_monthly") if k in p}
        low = flat.get("system", "single") == "single" and flat.get("group", 3) in (1, 2)
        latest = next_month(start) if low else start + timedelta(31)
        since = _date(p["single_since"], "single_since") if p["single_since"] else (next_month(start) if low and p["registered_on"] else start)
        if since > latest:
            raise FopError("ЄП діє не від реєстрації, отже раніше була інша система. Опишіть усе в periods: "
                           '[{"from": "2020-01-01", "system": "general"}, {"from": "2027-04-01", "system": "single", "group": 3}]')
        flat["from"] = since.isoformat()
        p["periods"] = [flat]
    pers = [_check_period(x, i) for i, x in enumerate(p["periods"])]
    if pers[0]["from"] < start:
        raise FopError("Перший період починається раніше за реєстрацію")
    if pers[0]["from"] > next_month(start) and p["registered_on"]:
        raise FopError("Між реєстрацією і першим періодом прогалина: додайте період загальної системи")
    for a, b in zip(pers, pers[1:]):
        if b["from"] <= a["from"]:
            raise FopError("periods мають іти за датою")
        if (a["system"], a["group"]) != (b["system"], b["group"]) and (b["from"].day != 1 or b["from"].month % 3 != 1):
            raise FopError(f"Зміна системи чи групи діє з першого дня кварталу, а вказано {b['from']}")
    last = pers[-1]
    cap = {1: 0, 2: 10}.get(last["group"])
    if cap is not None and p["employees"] > cap:
        raise FopError(f"{last['group']} група дозволяє не більше {cap} працівників, а вказано {p['employees']}")
    p["periods"] = pers
    return p


def regime(pr: dict, d: date) -> dict | None:
    """Система на дату d; None - ще не зареєстрований або перший місяць до початку ЄП."""
    found = None
    for x in pr["periods"]:
        if x["from"] <= d:
            found = x
    return found


def pays_own_esv(pr: dict, first_day: date) -> bool:
    """Чи є ЄСВ за себе за місяць. Місяць, у якому звільнення почалося не з 1 числа, рахуємо платним."""
    alive = month_end(first_day.year, first_day.month) >= pr["start"]
    return alive and not (pr["esv_exempt"] and pr["esv_exempt_from"] <= first_day)


def has_staff(pr: dict, a: date, b: date) -> bool:
    """Чи були працівники в проміжку a..b."""
    if not pr["employees"] and not pr["employees_until"]:
        return False
    return (pr["employees_from"] or pr["start"]) <= b and (pr["employees_until"] or b) >= a


def month_end(year: int, m: int) -> date:
    return next_month(date(year, m, 1)) - timedelta(1)


def ep_rate(per: dict, p: Params) -> tuple:
    """(місячна ставка ЄП 1-2 групи, чи відома ставка громади)."""
    ceiling = p.ep1_max if per["group"] == 1 else p.ep2_max
    own = (per["ep_monthly"] or {}).get(str(p.year))
    if own is None:
        return ceiling, False
    rate = money(non_negative(own, "ставка ЄП"))
    if rate > ceiling:
        raise FopError(f"Ставка ЄП {rate} більша за граничну {ceiling} для {per['group']} групи у {p.year} році")
    return rate, True


def _try_params(year):
    try:
        return params(year)
    except FopError:
        return None


def calendar(year: int, profile: dict, tail: bool = False) -> list:
    """Строки, що настають у році year. tail=True додає строки наступного року за періоди year (IV квартал, річні звіти)."""
    pr = check_profile(profile)
    params(year)
    out = _deadlines(year, pr)
    if tail:
        out += [x for x in _deadlines(year + 1, pr) if x.period.endswith(str(year))]
    return sorted(out, key=lambda x: (x.safe, x.kind, x.title))


def _deadlines(year: int, pr: dict) -> list:
    cur, prev, start = _try_params(year), _try_params(year - 1), pr["start"]
    first = pr["periods"][0]
    out: list[Deadline] = []

    for m in range(1, 13):
        r = regime(pr, month_end(year, m))
        if r and r["group"] in (1, 2):
            per = f"{m:02d}.{year}"
            out.append(_d(date(year, m, 20), "сплата", "Єдиний податок", per, "п. 295.1 ПКУ", "pay", ep_rate(r, cur)[0] if cur else None))
            out.append(_d(date(year, m, 20), "сплата", "Військовий збір", per, "пп. 1.11 п. 16-1 підр. 10 р. XX ПКУ", "pay", cur.vz_fixed if cur else None))

    dec = regime(pr, date(year - 1, 12, 31))
    after = regime(pr, date(year, 1, 1))
    if dec and dec["group"] in (1, 2) and after["group"] == dec["group"]:
        out.append(_d(date(year - 1, 12, 31) + timedelta(60), "звіт", "Річна декларація платника ЄП з додатком 1 (ЄСВ)", str(year - 1), "п. 296.2, пп. 49.18.3 ПКУ", "report"))

    for q, (y, end) in enumerate([(year - 1, date(year - 1, 12, 31)), (year, date(year, 3, 31)), (year, date(year, 6, 30)), (year, date(year, 9, 30))]):
        if start > end:
            continue
        qn = 4 if q == 0 else q
        yp, r, nxt = prev if q == 0 else cur, regime(pr, end), regime(pr, end + timedelta(1))
        qstart, per, filing = date(y, qn * 3 - 2, 1), f"{qn} кв. {y}", end + timedelta(40)
        single = (r or first)["system"] == "single"
        qmonths = [date(y, m, 1) for m in range(qn * 3 - 2, qn * 3 + 1)]
        staff = has_staff(pr, qstart, end)
        months = sum(pays_own_esv(pr, x) for x in qmonths)
        if months:
            out.append(_d(end + timedelta(19), "сплата", "ЄСВ за себе", per, "ч. 8 ст. 9 Закону 2464-VI («до 20 числа»)", "pay", yp.esv_min * months if single and yp else None))
        if r and r["group"] == 3:
            extra = " з додатком 1 (ЄСВ)" if qn == 4 else ""
            out.append(_d(filing, "звіт", f"Декларація платника ЄП 3 групи{extra}", per, "п. 296.3, пп. 49.18.2 ПКУ", "report"))
            out.append(_d(filing + timedelta(10), "сплата", "Єдиний податок і військовий збір 3 групи", per, "п. 295.3; пп. 1.11 п. 16-1 підр. 10 р. XX ПКУ", "pay"))
        if r and r["group"] in (1, 2) and nxt["group"] != r["group"]:
            out.append(_d(filing, "звіт", f"Декларація платника ЄП {r['group']} групи через перехід (замість річної)", per, "пп. 296.5.1 ПКУ", "report"))
            out.append(_d(filing + timedelta(10), "сплата", "ЄП 15% з перевищення ліміту, якщо воно було", per, "п. 293.4, п. 57.1 ПКУ", "pay"))
        if r and r["system"] == "general" and q:
            out.append(_d(end + timedelta(19), "сплата", "Аванс ПДФО і ВЗ", per, "пп. 177.5.1 ПКУ («до 20 числа»)", "pay"))
        if staff or pr["pays_individuals"]:
            out.append(_d(filing, "звіт", "Податковий розрахунок ПДФО, ВЗ, ЄСВ за виплатами людям", per, "пп. «б» п. 176.2, пп. 49.18.2 ПКУ", "report"))
        if staff and pr["employees"] >= (yp or cur or prev).rules["disability_quota_min_staff"]:
            out.append(_d(filing, "звіт", "Звіт про внесок на працевлаштування осіб з інвалідністю", per, "перевірити: наказ Мінфіну 453 від 25.08.2026", "report"))
            out.append(_d(filing + timedelta(10), "сплата", "Внесок на працевлаштування осіб з інвалідністю", per, "перевірити актуальну норму", "pay"))
        if any((regime(pr, month_end(x.year, x.month)) or {}).get("vat") for x in qmonths) and pr["vat_period"] == "quarter" and end >= date(2027, 3, 31):
            out.append(_d(filing, "звіт", "Декларація з ПДВ (квартальна)", per, "Закон 5064-IX", "report"))
            out.append(_d(filing + timedelta(10), "сплата", "ПДВ", per, "п. 203.2 ПКУ", "pay"))

    for m in range(1, 13):
        last = date(year, m, 1) - timedelta(1)
        if last < start:
            continue
        per, r = f"{last.month:02d}.{last.year}", regime(pr, last)
        if has_staff(pr, last.replace(day=1), last):
            out.append(_d(date(year, m, 20), "сплата", "ЄСВ за працівників (гранично; зазвичай разом із зарплатою)", per, "ч. 8 ст. 9 Закону 2464-VI", "pay"))
        if r and r["vat"] and not (pr["vat_period"] == "quarter" and last >= date(2027, 1, 1)):
            out.append(_d(last + timedelta(20), "звіт", "Декларація з ПДВ", per, "пп. 49.18.1 ПКУ", "report"))
            out.append(_d(last + timedelta(30), "сплата", "ПДВ", per, "п. 203.2 ПКУ", "pay"))

    was = [regime(pr, month_end(year - 1, m)) for m in range(1, 13)]
    if any(r and r["system"] == "general" for r in was):
        out.append(_d(date(year, 4, 30), "звіт", "Декларація про майновий стан і доходи (Ф2, ЄСВ1)", str(year - 1), "пп. 49.18.4, пп. 177.5.2, п. 177.11 ПКУ («до 1 травня»)", "report"))
        out.append(_d(date(year, 5, 10), "сплата", "ПДФО і ВЗ за рік (різниця з авансами)", str(year - 1), "п. 57.1 ПКУ", "pay"))
    elif start.year == year - 1 and regime(pr, month_end(start.year, start.month)) is None:
        out.append(_d(date(year, 4, 30), "звіт", "Декларація про доходи за місяць до початку ЄП (звірити, чи потрібна без доходу)", str(year - 1), "пп. 49.18.4, пп. 177.5.2 ПКУ", "report"))
        out.append(_d(date(year, 5, 10), "сплата", "ПДФО і ВЗ за місяць до початку ЄП, якщо був дохід", str(year - 1), "п. 57.1 ПКУ", "pay"))

    out.append(_d(date(year, 12, 1), "контроль", "Звірка: чи підписано бюджет і податкові зміни на наступний рік", str(year + 1), "внутрішній контроль", "new_year"))
    return out
