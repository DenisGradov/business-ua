"""Контрольні ворота: без свіжої звірки з джерелом відповідальна дія не дозволяється.

  python gate.py check  --action pay --tax esv --subject "ЄСВ 4 кв. 2026" --year 2026 --log business/fop/verifications.json
  python gate.py record --key amount --year 2026 --subject "ЄСВ 4 кв. 2026" --value 5707.02 \\
         --url https://cabinet.tax.gov.ua --note "підтвердив користувач" --log business/fop/verifications.json
  python gate.py approve --action pay --tax esv --subject "ЄСВ 4 кв. 2026" --year 2026 --log business/fop/verifications.json
  python gate.py list

--subject має бути однаковим у всіх командах про одну справу. У record його можна вказати кілька разів.
Коди виходу: 0 - можна готувати дію (або запис збережено), 1 - помилка вводу, 2 - ЗУПИНКА.
Скрипт не ходить в інтернет: він змушує назвати джерело, але не доводить, що його прочитано.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import urlparse

from fop_core import FopError, amount, params, raw_params, utf8_stdout

# ключ: (що звірити, скільки днів звірка чинна, чи лише офіційне джерело)
KEYS = {
    "budget": ("МЗП і прожитковий мінімум: закон про бюджет ПІДПИСАНО, дата набрання чинності", 7, True),
    "budget_next": ("Бюджет НАСТУПНОГО року: проєкт, ухвалений чи підписаний; нові МЗП, ПМ, ліміти", 7, True),
    "tax_changes": ("Нові закони й законопроєкти, що змінюють саме цю дію; з якої дати діють", 7, True),
    "amount": ("Сума: перерахувати скриптом і порівняти з електронним кабінетом", 0, False),
    "requisites": ("Рахунок (IBAN), отримувач, код платежу: кабінет або сайт ДПС, СЬОГОДНІ", 0, True),
    "deadline": ("Строк, вихідні й перенесення, воєнні особливості", 7, True),
    "form": ("Чинна версія форми та її код в електронному кабінеті", 1, True),
    "income": ("Дохід звірено: виписка + готівка/ПРРО + комісії - повернення", 1, False),
    "debt": ("Відсутність боргу: «Стан розрахунків з бюджетом», зокрема як фізособи", 1, True),
    "esv": ("Обов'язок і база ЄСВ або підстава для звільнення", 7, True),
    "local_rate": ("Ставка ЄП 1-2 групи в рішенні вашої громади", 30, True),
    "group_rules": ("Умови групи: клієнти, працівники, заборони, ліміт (ст. 291 ПКУ)", 7, True),
    "kved": ("Чинний класифікатор (КВЕД-2010 / NACE 2.1-UA), код в ЄДР і в реєстрі ЄП", 1, True),
    "prro_rules": ("Чи потрібен чек для цього способу оплати; чинні штрафи", 7, True),
    "vat_rules": ("ПДВ: поріг, період, строки накладних", 7, True),
    "labour_rules": ("Трудові норми й воєнні особливості, повідомлення про прийняття", 7, True),
    "closure": ("Порядок припинення: ПРРО, працівники, рахунки, остання звітність", 7, True),
}

ACTIONS = {
    "pay": ("Сплата податку чи внеску", ["budget", "tax_changes", "deadline", "amount", "requisites"]),
    "report": ("Подання декларації чи звіту", ["budget", "tax_changes", "deadline", "form", "income", "amount"]),
    "register": ("Реєстрація ФОП", ["budget", "tax_changes", "group_rules", "kved", "debt"]),
    "change_group": ("Обрання або зміна групи чи системи", ["budget", "budget_next", "tax_changes", "deadline", "group_rules", "kved", "debt", "income", "form"]),
    "kved": ("Зміна КВЕД", ["tax_changes", "kved", "group_rules", "deadline"]),
    "prro": ("Відкриття, зміна або робота без ПРРО", ["tax_changes", "prro_rules"]),
    "vat": ("Реєстрація платником ПДВ, зміна ставки чи періоду", ["tax_changes", "vat_rules", "deadline", "form"]),
    "hire": ("Прийняття або звільнення працівника", ["budget", "tax_changes", "labour_rules", "form"]),
    "exemption": ("Застосування пільги (ЄСВ, відпустка, мобілізація, території)", ["tax_changes", "esv", "form"]),
    "audit": ("Відповідь на запит, акт чи рішення ДПС", ["tax_changes", "deadline"]),
    "close": ("Закриття ФОП", ["budget", "tax_changes", "closure", "debt", "form", "deadline"]),
    "new_year": ("Перехід на новий рік", ["budget", "tax_changes", "deadline", "local_rate", "form", "kved"]),
}

# Спільні для всіх справ року. Решта звірок чинна лише для тієї справи, для якої її зробили.
SHARED = {"budget", "budget_next", "local_rate", "debt"}

# Для сплати й звіту податок називають явно: з тексту справи вгадувати небезпечно
TAXES = {
    "ep12": ("ЄП, 1-2 група", ["local_rate"], ["local_rate", "kved", "group_rules"]),
    "ep3": ("ЄП, 3 група", [], ["kved", "group_rules"]),
    "vz": ("Військовий збір", [], []),
    "esv": ("ЄСВ за себе", ["esv"], ["esv"]),
    "pdfo": ("ПДФО за себе", [], ["esv"]),
    "vat": ("ПДВ", ["vat_rules"], ["vat_rules"]),
    "staff": ("Податки й звіт за працівників", ["labour_rules"], ["labour_rules"]),
    "other": ("Інше", [], []),
}


# За якими словами впізнати податок у тексті справи: лише щоб зловити суперечність із --tax
WORDS = {"esv": r"\b[єе]св\b|соціальн|социальн", "ep": r"\b(єп|ен|еп)\b|єдин\w* подат|един\w* налог", "vat": r"\b(пдв|ндс)\b",
         "pdfo": r"\b(пдфо|ндфл)\b", "vz": r"\bвз\b|військов\w* зб|военн\w* сбор"}
STAFF = r"працівник|найман|зарплат|сотрудник|персонал|работник"


def check_tax(subject: str, tax: str, action: str) -> set:
    """Повертає згадані податки; зупиняє, якщо вони суперечать --tax."""
    text = norm(subject)
    named = {k for k, rx in WORDS.items() if re.search(rx, text)}
    if tax == "staff":
        if not re.search(STAFF, text):
            raise FopError("--tax staff лише для виплат працівникам: напишіть це в --subject")
        return set()
    own = "ep" if tax in ("ep12", "ep3") else tax
    allowed = {own, "vz"} if own in ("ep", "pdfo") else {own}
    if action == "report" and named & {own}:
        return named
    if named - allowed or (named and own not in named):
        raise FopError(f"--tax {tax} не відповідає справі «{subject}». Один податок = одна справа")
    return named


def required(action: str, tax: str | None) -> list:
    keys = list(ACTIONS[action][1])
    if action in ("pay", "report"):
        if tax not in TAXES:
            raise FopError(f"Для {action} вкажіть --tax: " + ", ".join(f"{k} ({v[0]})" for k, v in TAXES.items()))
        keys += TAXES[tax][1 if action == "pay" else 2]
    return list(dict.fromkeys(keys))


def check_year(subject: str, year: int, must: bool) -> None:
    years = {int(x) for x in re.findall(r"(?<!\d)20\d\d(?!\d)", subject)}
    if must and len(years) > 1:
        raise FopError("У --subject має бути один рік: період, ЗА який платять. Дату сплати не пишіть")
    if years and year not in years:
        raise FopError(f"У справі вказано {sorted(years)}, а --year {year}. Потрібен рік, ЗА який платять чи звітують")
    if must and not years:
        raise FopError("Додайте в --subject період із роком, наприклад «ЄСВ 4 кв. 2026»")


def check_value(key: str, value: str) -> None:
    if not value.strip():
        raise FopError("--value порожнє: запишіть, що саме знайдено в джерелі")
    if key == "amount" and amount(value, "сума") < 0:
        raise FopError("Сума не може бути від'ємною")
    if key == "requisites" and not re.search(r"UA\d{27}|(…|\.\.\.|\*+)\s?\d{4}(?!\d)", value):
        raise FopError("Для requisites запишіть останні 4 цифри IBAN так: …1234")


def is_official(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    return host == "gov.ua" or host.endswith(".gov.ua")


def load(path: Path) -> list:
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise FopError(f"Журнал {path} пошкоджено ({e}). Не перезаписую його автоматично.") from None
    if not isinstance(data, list):
        raise FopError(f"Журнал {path} має бути списком записів")
    return data


def save(path: Path, log: list) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(log, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def norm(s: str) -> str:
    return " ".join((s or "").lower().split())


def evaluate(action: str, subject: str, year: int, log: list, today: date, tax: str | None = None) -> dict:
    if action not in ACTIONS:
        raise FopError(f"Невідома дія «{action}». Доступні: {', '.join(ACTIONS)}")
    if not norm(subject):
        raise FopError("Вкажіть --subject: яку саме справу перевіряємо (наприклад, «ЄСВ 4 кв. 2026»)")
    check_year(subject, year, action in ("pay", "report"))
    keys = required(action, tax)
    if action in ("pay", "report"):
        if "esv" in check_tax(subject, tax, action) and "esv" not in keys:
            keys.append("esv")
    ok, missing = [], []
    for key in keys:
        what, ttl, official = KEYS[key]
        hits = [r for r in log if r.get("type") == "verification" and r["key"] == key and r["year"] == year
                and (key in SHARED or norm(r.get("subject", "")) == norm(subject))]
        # останній запис за датою, а в межах дня - за порядком у журналі
        last = max(enumerate(hits), key=lambda x: (x[1]["checked_on"], x[0]), default=(0, None))[1]
        if last is None:
            missing.append({"key": key, "що": what, "чому": "не звірено"})
            continue
        age = (today - date.fromisoformat(last["checked_on"])).days
        if age < 0:
            missing.append({"key": key, "що": what, "чому": "дата звірки в майбутньому"})
        elif age > ttl:
            missing.append({"key": key, "що": what, "чому": f"звірка застаріла: {age} дн., дозволено {ttl}"})
        elif last["result"] != "confirmed":
            missing.append({"key": key, "що": what, "чому": f"результат звірки: {last['result']}. {last.get('note', '')}".strip()})
        else:
            ok.append({"key": key, "значення": last["value"], "джерело": last["url"], "дата": last["checked_on"]})
    warnings = []
    if tax == "other":
        warnings.append("Податок не названо: ворота не знають його особливих правил. Знайдіть норму самостійно.")
    if action == "pay":
        warnings.append("Реквізити зі старого платежу не використовуйте: рахунки змінюються, найчастіше з 1 січня і 1 липня.")
    if today >= date(today.year, 9, 15):
        try:
            params(today.year + 1)
        except FopError:
            warnings.append(f"Уже може існувати проєкт бюджету на {today.year + 1} рік. Перевірте статус; числа проєкту не застосовувати.")
    snap = date.fromisoformat(raw_params()["snapshot_date"])
    if today - snap > timedelta(90):
        warnings.append(f"Знімок правил скіла від {snap}: понад 90 днів. Звіряйте й текст довідників, не лише числа.")
    return {"дія": ACTIONS[action][0], "податок": TAXES[tax][0] if tax in TAXES else None, "справа": subject, "рік": year,
            "статус": "ЗУПИНКА" if missing else "ЗВІРЕНО", "підтверджено": ok, "бракує": missing, "попередження": warnings}


def budget_mismatch(year: int, value: str) -> str | None:
    """Якщо у value є 'mzp=…;pm=…', порівнює з params.json."""
    pairs = dict(x.split("=", 1) for x in value.replace(" ", "").split(";") if "=" in x)
    if not {"mzp", "pm"} <= pairs.keys():
        raise FopError("Для budget вкажіть обидва числа: --value \"mzp=9546;pm=3691\"")
    p = params(year)
    bad = [f"{n}: джерело {pairs[k]}, params.json {have}" for k, n, have in
           (("mzp", "МЗП", p.min_wage), ("pm", "ПМ", p.subsistence)) if amount(pairs[k], n) != have]
    return "; ".join(bad) or None


def main(argv=None, today=None) -> int:
    utf8_stdout()
    ap = argparse.ArgumentParser(description="Звірка перед відповідальною дією")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    for name in ("check", "approve"):
        s = sub.add_parser(name)
        s.add_argument("--action", required=True, choices=list(ACTIONS))
        s.add_argument("--tax", choices=list(TAXES), help="обов'язково для pay і report")
        s.add_argument("--subject", required=True)
        s.add_argument("--year", type=int, required=True, help="рік, ЗА який платимо чи звітуємо")
        s.add_argument("--log", type=Path, default=None, help="за замовчуванням fop/verifications.json у теці даних (home.py)")
    r = sub.add_parser("record")
    r.add_argument("--key", required=True, choices=list(KEYS))
    r.add_argument("--year", type=int, required=True)
    r.add_argument("--subject", action="append", default=[], help="можна повторити для кількох справ")
    r.add_argument("--value", required=True, help="що саме знайдено в джерелі")
    r.add_argument("--url", required=True, help="адреса сторінки або local:<файл> для власних даних")
    r.add_argument("--result", choices=["confirmed", "changed", "unclear"], default="confirmed")
    r.add_argument("--note", default="")
    r.add_argument("--log", type=Path, default=None, help="за замовчуванням fop/verifications.json у теці даних (home.py)")
    a = ap.parse_args(argv)
    if a.cmd != "list" and a.log is None:
        import home
        a.log = home.data_file("fop/verifications.json")

    try:
        if a.cmd == "list":
            for k, (title, keys) in ACTIONS.items():
                print(f"{k:13} {title}\n" + "\n".join(f"    - {x}: {KEYS[x][0]}" for x in keys))
            print("\n--tax для pay і report додає:")
            for k, (title, pay, rep) in TAXES.items():
                print(f"{k:6} {title}: сплата +{pay}, звіт +{rep}")
            return 0
        today, log = today or date.today(), load(a.log)
        if a.cmd == "record":
            check_value(a.key, a.value)
            subjects = [x for x in a.subject if norm(x)]
            for x in subjects:
                check_year(x, a.year, False)
            if a.key not in SHARED and not subjects:
                raise FopError(f"Для «{a.key}» потрібен --subject: ця звірка чинна лише для однієї справи")
            if KEYS[a.key][2] and not is_official(a.url):
                raise FopError(f"Для «{a.key}» потрібне офіційне джерело на *.gov.ua, а не {a.url}")
            if not a.url.startswith(("http://", "https://", "local:")):
                raise FopError("--url має бути посиланням або local:<файл>")
            note, result = a.note, a.result
            if a.key == "budget":
                diff = budget_mismatch(a.year, a.value)
                if diff:
                    note, result = f"РОЗБІЖНІСТЬ: {diff}. {note}".strip(), "changed"
            for x in subjects or [""]:
                log.append({"type": "verification", "key": a.key, "year": a.year, "subject": x, "value": a.value,
                            "url": a.url, "result": result, "note": note, "checked_on": today.isoformat()})
            save(a.log, log)
            print(f"Записано: {a.key} -> {result}. {note}".strip())
            if result != "confirmed":
                print("Дію заблоковано, доки не з'явиться підтверджена звірка.")
            return 2 if result != a.result else 0
        res = evaluate(a.action, a.subject, a.year, log, today, a.tax)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        if res["бракує"]:
            return 2
        if a.cmd == "approve":
            log.append({"type": "approval", "action": a.action, "tax": a.tax, "subject": a.subject, "year": a.year, "checked_on": today.isoformat()})
            save(a.log, log)
            print("Схвалення людини записано. Підпис і оплату виконує людина.")
        return 0
    except (FopError, OSError) as e:
        print(f"ПОМИЛКА: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
