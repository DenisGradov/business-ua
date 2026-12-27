"""Калькулятор і календар ФОП.

  python fop.py params   --year 2027
  python fop.py fixed    --year 2027 --group 2 [--months 12] [--ep-monthly 1500] [--income 500000]
  python fop.py g3       --year 2027 --income 250000 [--prev 100000] [--vat]
  python fop.py general  --year 2027 --profits "40000,25000,-3000"   (по місяцях)
  python fop.py compare  --year 2027 --income 1200000 --expenses 300000 [--group2-ok]
  python fop.py payroll  --year 2027 --gross 20000
  python fop.py penalty  --debt 6300.36 --days 45
  python fop.py calendar --year 2027 --profile business/fop/profile.json [--ics business/fop/calendar.ics]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from dataclasses import asdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import fop_core as c


def show(x) -> None:
    print(json.dumps(x, ensure_ascii=False, indent=2, default=str))


def load_profile(path: Path) -> dict:
    try:
        profile = json.loads(path.read_text(encoding="utf-8"))
        c.check_profile(profile)
        return profile
    except json.JSONDecodeError as e:
        raise c.FopError(f"{path}: некоректний JSON ({e})") from None


def _esc(s: str) -> str:
    return s.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _fold(line: str) -> str:
    """RFC 5545: рядок не довший за 75 байтів."""
    out, cur = [], ""
    for ch in line:
        if len((cur + ch).encode()) > 74:
            out.append(cur)
            cur = " "
        cur += ch
    return "\r\n".join(out + [cur])


def ics(items: list) -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//skill-for-fop//UA", "CALSCALE:GREGORIAN"]
    for d in items:
        day = date.fromisoformat(d.safe)
        desc = f"Гранична дата за нормою: {d.legal}. Підстава: {d.basis}. Перед дією звірити суму, реквізити й норму."
        if d.amount:
            desc += f" Орієнтовна сума: {d.amount} грн."
        lines += ["BEGIN:VEVENT", f"UID:{hashlib.sha256((d.title + d.period).encode()).hexdigest()[:24]}@skill-for-fop", f"DTSTAMP:{stamp}",
                  f"DTSTART;VALUE=DATE:{day:%Y%m%d}", f"DTEND;VALUE=DATE:{day + timedelta(1):%Y%m%d}",
                  _fold("SUMMARY:" + _esc(f"ФОП, {d.kind}: {d.title} ({d.period})")), _fold("DESCRIPTION:" + _esc(desc))]
        for trig in ("-P7D", "-P1D"):
            lines += ["BEGIN:VALARM", "ACTION:DISPLAY", _fold("DESCRIPTION:" + _esc(d.title)), f"TRIGGER:{trig}", "END:VALARM"]
        lines.append("END:VEVENT")
    return "\r\n".join(lines + ["END:VCALENDAR", ""])


def main(argv=None) -> int:
    c.utf8_stdout()
    ap = argparse.ArgumentParser(description="Калькулятор і календар ФОП")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def cmd(name):
        s = sub.add_parser(name)
        s.add_argument("--year", type=int, required=True)
        return s

    cmd("params")
    s = cmd("fixed")
    s.add_argument("--group", type=int, choices=[1, 2], required=True)
    s.add_argument("--months", type=int, default=12)
    s.add_argument("--ep-monthly")
    s.add_argument("--esv-exempt", action="store_true")
    s.add_argument("--income", help="дохід з початку року для контролю ліміту")
    s = cmd("g3")
    s.add_argument("--income", required=True, help="наростаючий дохід з початку року")
    s.add_argument("--prev", default="0", help="наростаючий дохід за попередні квартали")
    s.add_argument("--vat", action="store_true")
    s = cmd("general")
    s.add_argument("--profits", required=True, help="чисті доходи по місяцях через кому, крапка для копійок")
    s.add_argument("--esv-exempt", action="store_true")
    s.add_argument("--pay-min-on-zero", action="store_true")
    s = cmd("compare")
    s.add_argument("--income", required=True)
    s.add_argument("--expenses", required=True)
    s.add_argument("--group1-ok", action="store_true")
    s.add_argument("--group2-ok", action="store_true")
    s = cmd("payroll")
    s.add_argument("--gross", required=True)
    s.add_argument("--second-job", action="store_true")
    s.add_argument("--disability", action="store_true")
    s.add_argument("--partial-month", action="store_true", help="прийнятий або звільнений посеред місяця")
    s = sub.add_parser("penalty")
    s.add_argument("--debt", required=True)
    s.add_argument("--days", type=int, required=True)
    s = cmd("calendar")
    s.add_argument("--profile", type=Path, required=True)
    s.add_argument("--ics", type=Path)
    argv = list(sys.argv[1:] if argv is None else argv)
    for i, x in enumerate(argv[:-1]):  # "-3000,40000" argparse приймає за ключ
        if x == "--profits":
            argv[i:i + 2] = [f"--profits={argv[i + 1]}"]
            break
    a = ap.parse_args(argv)

    try:
        if a.cmd == "params":
            show(asdict(c.params(a.year)))
        elif a.cmd == "fixed":
            res = c.single_fixed(a.year, a.group, a.months, a.ep_monthly, a.esv_exempt)
            if a.income:
                res["контроль ліміту"] = c.fixed_excess(a.year, a.group, a.income)
            show(res)
        elif a.cmd == "g3":
            show(c.single_g3(a.year, a.income, a.prev, a.vat))
        elif a.cmd == "general":
            show(c.general(a.year, a.profits.split(","), a.esv_exempt, a.pay_min_on_zero))
        elif a.cmd == "compare":
            show(c.compare(a.year, a.income, a.expenses, a.group2_ok, a.group1_ok))
        elif a.cmd == "payroll":
            show(c.payroll(a.year, a.gross, not a.second_job, a.disability, not a.partial_month))
        elif a.cmd == "penalty":
            show(c.esv_penalty(a.debt, a.days))
        else:
            profile = load_profile(a.profile)
            items = c.calendar(a.year, profile, tail=True)
            if not profile.get("periods"):
                print("УВАГА: якщо систему, групу або ПДВ змінювали цього чи минулого року, опишіть це в periods.", file=sys.stderr)
            if a.ics:
                a.ics.parent.mkdir(parents=True, exist_ok=True)
                a.ics.write_text(ics(items), encoding="utf-8", newline="")
                print(f"Створено {a.ics}: {len(items)} подій")
            else:
                show([asdict(x) for x in items])
        return 0
    except (c.FopError, OSError) as e:
        print(f"ПОМИЛКА: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
