"""Створює робочу Excel-книгу ФОП на рік. Потрібен openpyxl.

  python workbook.py --year 2027 --profile business/fop/profile.json --out business/fop/fop-2027.xlsx

Наявний файл не перезаписується: у ньому ваш облік.
"""
from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

import fop_core as c
from fop import load_profile

try:
    from openpyxl import Workbook
    from openpyxl.formatting.rule import FormulaRule
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.datavalidation import DataValidation
except ImportError:
    sys.exit("ПОМИЛКА: потрібен openpyxl. Встановіть: python -m pip install openpyxl")

LAST = 2000  # останній рядок журналів
UAH = '#,##0.00;[Red]-#,##0.00;"-"'
DAY = "dd.mm.yyyy"
F = "Arial"
HEAD, INPUT, NOTE = PatternFill("solid", fgColor="1F4E78"), PatternFill("solid", fgColor="FFF9DB"), PatternFill("solid", fgColor="EEF3F8")
thin = Side(style="thin", color="D0D7DE")
MONTHS = ["Січень", "Лютий", "Березень", "Квітень", "Травень", "Червень", "Липень", "Серпень", "Вересень", "Жовтень", "Листопад", "Грудень"]


def title(ws, text, sub=""):
    ws["A1"], ws["A2"] = text, sub
    ws["A1"].font, ws["A2"].font = Font(name=F, size=15, bold=True, color="1F4E78"), Font(name=F, size=9, italic=True, color="57606A")
    ws.sheet_view.showGridLines = False


def header(ws, row, names, widths=None):
    for i, n in enumerate(names, 1):
        x = ws.cell(row, i, n)
        x.font, x.fill = Font(name=F, bold=True, color="FFFFFF", size=10), HEAD
        x.alignment = Alignment(wrap_text=True, vertical="center", horizontal="center")
        if widths:
            ws.column_dimensions[get_column_letter(i)].width = widths[i - 1]
    ws.row_dimensions[row].height = 34


def put(ws, ref, value, fmt=None, bold=False, inp=False, wrap=False):
    x = ws[ref]
    x.value, x.font = value, Font(name=F, size=10, bold=bold, color="0000FF" if inp else "000000")
    if fmt:
        x.number_format = fmt
    if inp:
        x.fill = INPUT
    if wrap:
        x.alignment = Alignment(wrap_text=True, vertical="top")
    x.border = Border(bottom=thin)
    return x


def listing(ws, rng, options):
    dv = DataValidation(type="list", formula1='"' + ",".join(options) + '"', allow_blank=True)
    dv.error, dv.errorTitle, dv.showErrorMessage = "Оберіть значення зі списку", "Невірне значення", True
    ws.add_data_validation(dv)
    dv.add(rng)


def year_dates(ws, rng, year):
    dv = DataValidation(type="date", operator="between", formula1=f"DATE({year},1,1)", formula2=f"DATE({year},12,31)", allow_blank=True)
    dv.error, dv.errorTitle, dv.showErrorMessage = f"Дата має бути в {year} році", "Невірна дата", True
    ws.add_data_validation(dv)
    dv.add(rng)


def journal(ws, first, columns, formula_cols=()):
    """Форматує рядки журналу; columns: {літера: формат|None}."""
    for r in range(first, LAST + 1):
        for col, fmt in columns.items():
            x = ws[f"{col}{r}"]
            x.font = Font(name=F, size=10, color="000000" if col in formula_cols else "0000FF")
            if fmt:
                x.number_format = fmt
            if col not in formula_cols:
                x.fill = INPUT


def describe(r) -> str:
    if r is None:
        return "до початку ЄП"
    if r["system"] == "general":
        return "загальна система" + (" з ПДВ" if r["vat"] else "")
    return f"ЄП, {r['group']} група" + (" з ПДВ" if r["vat"] else "")


def build(year: int, profile: dict) -> Workbook:
    p, pr = c.params(year), c.check_profile(profile)
    ends = [c.month_end(year, m) for m in range(1, 13)]
    regimes = [c.regime(pr, e) for e in ends]          # None: до реєстрації або місяць до початку ЄП
    alive = [e >= pr["start"] for e in ends]
    if not alive[-1]:
        raise c.FopError(f"ФОП зареєстровано після {year} року")
    last = regimes[-1] or pr["periods"][0]
    single, g = last["system"] == "single", last["group"]
    label = " → ".join(dict.fromkeys(describe(r) for r, a in zip(regimes, alive) if a))
    wb = Workbook()
    dash = wb.active
    dash.title = "Огляд"
    prm, inc, exp, tax, cal, ver = (wb.create_sheet(n) for n in ("Показники", "Доходи", "Витрати", "Податки", "Календар", "Звірки"))

    # ---- Показники
    title(prm, f"Показники {year}", "Жовте з синім шрифтом можна змінювати: решта книги перерахується.")
    header(prm, 4, ["Показник", "Значення", "Звідки"], [48, 18, 78])
    R, ref, rows = p.rules, {}, []

    def add(key, name, value, fmt, src, inp=True):
        rows.append((name, value, fmt, src, inp))
        ref[key] = f"Показники!$B${4 + len(rows)}"

    def loc(key):
        return ref[key].split("!")[1]

    vz_src = "пп. 1.3 п. 16-1 підр. 10 р. XX ПКУ"
    add("mzp", "Мінімальна зарплата на 1 січня, грн", float(p.min_wage), UAH, p.law)
    add("pm", "Прожитковий мінімум для працездатних, грн", float(p.subsistence), UAH, p.law)
    add("esv", "Ставка ЄСВ", float(R["esv_rate"]), "0.00%", "ч. 5 ст. 8 Закону 2464-VI")
    add("esv_x", "Максимальна база ЄСВ, мінімальних зарплат", R["esv_max_base_in_min_wages"], "0", "перевіряти щороку в законі про бюджет")
    add("esv_min", "Мінімальний ЄСВ за місяць, грн", f"=ROUND({loc('mzp')}*{loc('esv')},2)", UAH, "мінімальна зарплата × ставка", False)
    add("esv_max", "Максимальна база ЄСВ за місяць, грн", f"={loc('mzp')}*{loc('esv_x')}", UAH, "", False)
    add("esv_on", "ЄСВ за себе: 1 = за профілем, 0 = не платити", 1, "0", f"звільнення з {pr['esv_exempt_from']:%d.%m.%Y}: {pr['esv_exempt_reason']}" if pr["esv_exempt"] else "ч. 4 і 6 ст. 4 Закону 2464-VI")
    add("ep3n", "Ставка ЄП 3 групи без ПДВ", float(R["ep3_rate_no_vat"]), "0.00%", "п. 293.3 ПКУ")
    add("ep3v", "Ставка ЄП 3 групи з ПДВ", float(R["ep3_rate_vat"]), "0.00%", "п. 293.3 ПКУ")
    add("vz3", "Ставка ВЗ 3 групи", float(R["vz3_rate"]), "0.00%", vz_src)
    add("vz12", "ВЗ 1-2 групи за місяць, грн", f"=ROUND({loc('mzp')}*{float(R['vz_fixed_share_of_min_wage'])},2)", UAH, vz_src, False)
    add("over", "Ставка ЄП з перевищення ліміту", float(R["ep_excess_rate"]), "0.00%", "п. 293.4 ПКУ")
    add("pdfo", "ПДФО (загальна система)", float(R["pdfo_rate"]), "0.00%", "п. 167.1 ПКУ")
    add("vzg", "ВЗ (загальна система)", float(R["vz_general_rate"]), "0.00%", vz_src)
    for n in (1, 2, 3):
        add(f"lim{n}", f"Ліміт доходу {n} групи, грн", f"={loc('mzp')}*{R['limit_min_wages'][str(n)]}", UAH, "п. 291.4 ПКУ", False)
    for n in sorted({r["group"] for r in regimes if r and r["group"] in (1, 2)}):
        rate, known = c.ep_rate([r for r in regimes if r and r["group"] == n][-1], p)
        base, share = ("pm", R["ep1_max_share_of_subsistence"]) if n == 1 else ("mzp", R["ep2_max_share_of_min_wage"])
        add(f"ep{n}", f"ЄП {n} групи за місяць, грн", float(rate) if known else f"=ROUND({loc(base)}*{float(share)},2)", UAH,
            "ставка громади з профілю" if known else "ГРАНИЧНА ставка: замініть на ставку своєї громади")
    for i, (n, v, fmt, src, is_in) in enumerate(rows, 5):
        put(prm, f"A{i}", n)
        put(prm, f"B{i}", v, fmt, inp=is_in)
        put(prm, f"C{i}", src, wrap=True)
    foot = 6 + len(rows)
    prm[f"A{foot}"] = f"Знімок правил: {c.raw_params()['snapshot_date']}. Це не доказ актуальності: див. аркуш «Звірки»."
    prm[f"A{foot}"].font = Font(name=F, size=9, italic=True)
    kveds = [str(x) for x in pr["kveds_in_ep_registry"]] if single else []
    if kveds:
        prm.column_dimensions["E"].width = 24
        header(prm, 4, ["Показник", "Значення", "Звідки", None, "КВЕД у реєстрі ЄП"])
        prm["D4"].fill = PatternFill()
        for i in range(20):
            put(prm, f"E{5 + i}", kveds[i] if i < len(kveds) else None, "@", inp=True)

    # ---- Доходи
    title(inc, f"Доходи {year}", "Заповнюйте жовті клітинки: один рядок на надходження. Повернення: 0 у «Зараховано», сума у «Повернено». Власні гроші: сума і в «Зараховано», і в «Не дохід». Рядок 5 є прикладом.")
    header(inc, 4, ["Дата", "Канал", "Контрагент", "Документ / призначення", "Зараховано, грн", "Утримана комісія, грн", "Повернено покупцю, грн", "Не дохід (транзит, позика, власні), грн",
                    "ПДВ у сумі, грн", "Дохід для обліку, грн", "КВЕД", "Чек ПРРО", "Дохід наростаючим, грн", "Перевірка"],
           [12, 14, 24, 32, 15, 14, 15, 18, 13, 16, 10, 13, 17, 26])
    cols = {"A": DAY, "B": None, "C": None, "D": None, "E": UAH, "F": UAH, "G": UAH, "H": UAH, "I": UAH, "J": UAH, "K": "@", "L": None, "M": UAH, "N": None}
    journal(inc, 6, cols, ("J", "M", "N"))
    sample = [date(year, 1, 15), "Еквайринг", "ПРИКЛАД", "Замовлення 1: товар за 1000, банк утримав 20", 980, 20, 0, 0, 0, 1000, "47.91", "Є", None, "приклад, не враховано"]
    for i, v in enumerate(sample, 1):
        x = inc.cell(5, i, v)
        x.font, x.fill = Font(name=F, size=9, italic=True, color="8B949E"), NOTE
        x.number_format = list(cols.values())[i - 1] or "General"
    for r in range(6, LAST + 1):
        inc[f"J{r}"] = f'=IF(COUNT(E{r}:I{r})=0,"",ROUND(N(E{r})+N(F{r})-N(G{r})-N(H{r})-N(I{r}),2))'
        inc[f"M{r}"] = f'=IF(J{r}="","",ROUND(SUM(J$6:J{r}),2))'
        kv = f'IF(AND(K{r}<>"",COUNTIF(Показники!$E$5:$E$24,K{r}&"")=0),"КВЕД немає в реєстрі ЄП",' if kveds else "("
        inc[f"N{r}"] = (f'=IF(COUNTA(A{r},E{r}:I{r})=0,"",IF(COUNTA(E{r}:I{r})<>COUNT(E{r}:I{r}),"сума записана текстом",IF(COUNT(E{r}:I{r})=0,"немає суми",'
                        f'IF(MIN(E{r}:I{r})<0,"мінус: повернення пишіть у G",IF(NOT(ISNUMBER(A{r})),"немає дати",IF(YEAR(A{r})<>{year},"інший рік",{kv}'
                        f'IF(AND(OR(B{r}="Готівка",B{r}="Термінал"),L{r}<>"Є"),"перевірте чек",IF(OR(L{r}="З\'ясувати",AND(B{r}="Еквайринг",L{r}="")),"з\'ясуйте щодо чека","ок")))))))))')
    listing(inc, f"B6:B{LAST}", ["IBAN", "Готівка", "Термінал", "Еквайринг", "Післяплата", "Валюта", "Інше"])
    listing(inc, f"L6:L{LAST}", ["Є", "Не потрібен", "З'ясувати"])
    year_dates(inc, f"A6:A{LAST}", year)
    inc.conditional_formatting.add(f"N6:N{LAST}", FormulaRule(formula=['AND(N6<>"",N6<>"ок")'], font=Font(color="B42318", bold=True)))

    # ---- Витрати
    title(exp, f"Витрати {year}", "Для загальної системи зменшують базу. На єдиному податку базу НЕ зменшують, але показують реальний прибуток." )
    header(exp, 4, ["Дата визнання", "Постачальник", "Документ (№, дата)", "Оплата підтверджена", "Категорія", "Сума без ПДВ, грн", "Зменшує базу?", "До розрахунку, грн", "Перевірка"], [14, 26, 34, 14, 22, 17, 14, 17, 26])
    ecols = {"A": DAY, "B": None, "C": None, "D": None, "E": None, "F": UAH, "G": None, "H": UAH, "I": None}
    journal(exp, 6, ecols, ("H", "I"))
    for i, v in enumerate([date(year, 1, 20), "ПРИКЛАД", "Акт 7 від 20.01, платіжка 15", "Так", "Інші", 3000, "Так", None, "приклад, не враховано"], 1):
        x = exp.cell(5, i, v)
        x.font, x.fill = Font(name=F, size=9, italic=True, color="8B949E"), NOTE
        x.number_format = list(ecols.values())[i - 1] or "General"
    for r in range(6, LAST + 1):
        exp[f"H{r}"] = f'=IF(NOT(ISNUMBER(F{r})),"",IF(AND(D{r}="Так",G{r}="Так",C{r}<>""),F{r},0))'
        exp[f"I{r}"] = (f'=IF(AND(F{r}="",A{r}=""),"",IF(F{r}="","немає суми",IF(NOT(ISNUMBER(F{r})),"сума записана текстом",IF(NOT(ISNUMBER(A{r})),"немає дати",IF(YEAR(A{r})<>{year},"інший рік",IF(C{r}="","немає документа",IF(D{r}<>"Так","немає оплати",IF(G{r}="","вкажіть, чи зменшує базу","ок"))))))))')
    listing(exp, f"D6:D{LAST}", ["Так", "Ні"])
    listing(exp, f"G6:G{LAST}", ["Так", "Ні"])
    listing(exp, f"E6:E{LAST}", ["Товари і матеріали", "Оплата праці", "Податки і ЄСВ", "Інші", "Амортизація"])
    year_dates(exp, f"A6:A{LAST}", year)
    exp.conditional_formatting.add(f"I6:I{LAST}", FormulaRule(formula=['AND(I6<>"",I6<>"ок")'], font=Font(color="B42318", bold=True)))

    # ---- Податки
    title(tax, f"Податки {year}: {label}", "Аркуш рахує сам. Перед сплатою обов'язково пройдіть звірку і порівняйте з електронним кабінетом.")
    header(tax, 4, ["Місяць", "Дохід, грн", "Витрати, грн", "Прибуток, грн", "Дохід на ЄП наростаючим, грн", "ЄСВ за себе, грн", "ЄП або ПДФО, грн", "ВЗ, грн", "ЄП 15% з перевищення, грн", "Разом податків, грн", "Система"], [22, 16, 16, 16, 19, 16, 17, 15, 18, 18, 24])

    def total(col, idx):
        """Сума місяців idx (0..11) у стовпці; "0", якщо їх немає."""
        return "SUM(" + ",".join(f"{col}{i + 5}" for i in idx) + ")" if idx else "0"

    for i in range(12):
        r, m, reg = i + 5, i + 1, regimes[i]
        put(tax, f"A{r}", MONTHS[i])
        for col, sheet, src in (("B", "Доходи", "J"), ("C", "Витрати", "H")):
            dates = f"{sheet}!$A$6:$A${LAST}"
            put(tax, f"{col}{r}", f'=ROUND(SUMIFS({sheet}!${src}$6:${src}${LAST},{dates},">="&DATE({year},{m},1),{dates},"<"&DATE({year},{m}+1,1)),2)', UAH)
        put(tax, f"D{r}", f"=B{r}-C{r}", UAH)
        singles = [k for k in range(i + 1) if regimes[k] and regimes[k]["system"] == "single"]
        put(tax, f"E{r}", "=" + total("B", singles), UAH)
        put(tax, f"K{r}", describe(reg) if alive[i] else "не зареєстрований")
        cells = dict.fromkeys("FGHI", 0)
        if alive[i] and reg and reg["system"] == "single":
            cells["F"] = f"={ref['esv_min']}*{ref['esv_on']}"
            before = total("B", [k for k in singles if k < i])
            now, lim = f"E{r}", ref[f"lim{reg['group']}"]
            cells["I"] = f"=ROUND((MAX({now}-{lim},0)-MAX({before}-{lim},0))*{ref['over']},2)"
            if reg["group"] == 3:
                key = (3, reg["vat"])
                seg = [k for k in singles if (regimes[k]["group"], regimes[k]["vat"]) == key]
                base = total("B", [k for k in singles if k < seg[0]])
                rate = ref["ep3v" if reg["vat"] else "ep3n"]
                g3 = [k for k in singles if regimes[k]["group"] == 3]
                pre3 = total("B", [k for k in singles if k < g3[0]])

                def due(x):
                    return f"ROUND((MIN({x},{lim})-MIN({base},{lim}))*{rate},2)"
                cells["G"] = f"={due(now)}-{due(before)}" if i != seg[0] else f"={due(now)}"
                vz = f"ROUND(({now}-{pre3})*{ref['vz3']},2)"
                cells["H"] = f"={vz}" if i == g3[0] else f"={vz}-ROUND(({before}-{pre3})*{ref['vz3']},2)"
            else:
                cells["G"], cells["H"] = f"={ref['ep%d' % reg['group']]}", f"={ref['vz12']}"
        elif alive[i]:
            # загальна система; у місяці до початку ЄП показуємо обережний варіант: ЄСВ не менше мінімуму
            gen = [k for k in range(i + 1) if alive[k] and not (regimes[k] and regimes[k]["system"] == "single")]
            calc = f"ROUND(MIN(MAX(D{r},{ref['mzp']}),{ref['esv_max']})*{ref['esv']},2)*{ref['esv_on']}"
            cells["F"] = f"={calc}" if reg is None else f"=IF(D{r}<=0,0,{calc})"
            now, before = total("D", gen), total("D", gen[:-1])
            for col, key in (("G", "pdfo"), ("H", "vzg")):
                cells[col] = f"=ROUND(MAX({now},0)*{ref[key]},2)-ROUND(MAX({before},0)*{ref[key]},2)"
        if not c.pays_own_esv(pr, date(year, m, 1)):
            cells["F"] = 0
        for col, v in cells.items():
            put(tax, f"{col}{r}", v, UAH)
        put(tax, f"J{r}", f"=SUM(F{r}:I{r})", UAH)
    header(tax, 19, ["Квартал", "Дохід, грн", "Витрати, грн", "Прибуток, грн", "Дохід на ЄП наростаючим, грн", "ЄСВ за себе, грн", "ЄП або ПДФО, грн", "ВЗ, грн", "ЄП 15%, грн", "Разом, грн"])
    for q in range(1, 5):
        r, a, b = 19 + q, 2 + q * 3, 4 + q * 3
        put(tax, f"A{r}", f"{q} квартал")
        for col in "BCDFGHIJ":
            put(tax, f"{col}{r}", f"=SUM({col}{a}:{col}{b})", UAH)
        put(tax, f"E{r}", f"=E{b}", UAH)
    put(tax, "A24", "Рік", bold=True)
    for col in "BCDFGHIJ":
        put(tax, f"{col}24", f"=SUM({col}20:{col}23)", UAH, bold=True)
    put(tax, "E24", "=E23", UAH, bold=True)
    kinds = {("general" if r is None or r["system"] == "general" else r["group"]) for r, a in zip(regimes, alive) if a}
    notes = []
    if kinds & {1, 2}:
        notes.append("ЄП і ВЗ 1-2 групи сплачують щомісяця авансом.")
    if 3 in kinds:
        notes.append("ЄП і ВЗ 3 групи сплачують раз на квартал: беріть рядки кварталів.")
    if "general" in kinds:
        notes.append("Загальна система: від'ємна сума зменшує раніше нарахований податок, аванс тоді не платять; за 4 квартал авансу немає. "
                     "ЄСВ за себе вносьте у «Витрати» за датою оплати. За місяць без прибутку ЄСВ не нараховано, стаж за нього не йде.")
    notes.append("ЄСВ показано за повні місяці, починаючи з місяця реєстрації.")
    tax["A26"] = " ".join(notes)
    tax["A26"].font, tax["A26"].alignment = Font(name=F, size=9, italic=True), Alignment(wrap_text=True, vertical="top")
    tax.merge_cells("A26:J28")

    # ---- Календар
    title(cal, f"Календар {year}", "«Зробити до» враховує вихідні. Є й строки наступного року за періоди цього. Минуле, що вже зроблено, позначте «Виконано».")
    header(cal, 4, ["Зробити до", "Граничний день за нормою", "Тип", "Що", "Період", "Орієнтовна сума, грн", "Статус", "Виконано / квитанція", "Стан", "Підстава"], [13, 15, 10, 52, 13, 16, 13, 24, 18, 48])
    items = c.calendar(year, profile, tail=True)
    def live(d):
        """Сума з аркуша «Податки», щоб зміна показника чи доходу оновлювала календар."""
        if not d.period.endswith(str(year)) or d.kind != "сплата":
            return float(d.amount) if d.amount else None
        head = d.period.split(".")[0].split(" ")[0]
        if d.title in ("Єдиний податок", "Військовий збір"):
            return f"=Податки!{'G' if d.title.startswith('Єдиний') else 'H'}{int(head) + 4}"
        q = 19 + int(head) if " кв" in d.period else None
        if q and d.title == "ЄСВ за себе":
            return f"=Податки!F{q}"
        if q and d.title.startswith("Єдиний податок і"):
            return f"=SUM(Податки!G{q}:I{q})"
        if q and d.title.startswith("Аванс ПДФО"):
            # наростаючий податок мінус найбільше з уже сплаченого: збитковий квартал не забувається
            def cum(k):
                return "+".join(f"Податки!G{19 + j}+Податки!H{19 + j}" for j in range(1, k + 1) if regimes[j * 3 - 1] and regimes[j * 3 - 1]["system"] == "general")
            n = q - 19
            paid = ",".join(["0"] + [cum(k) for k in range(1, n) if cum(k)])
            return f"=MAX(0,ROUND({cum(n)}-MAX({paid}),2))"
        if q and d.title.startswith("ЄП 15%"):
            return f"=Податки!I{q}"
        if d.title.startswith("ПДФО і ВЗ за місяць до"):
            row = pr["start"].month + 4
            return f"=Податки!G{row}+Податки!H{row}"
        return "за звітом"

    for i, d in enumerate(items, 5):
        put(cal, f"A{i}", date.fromisoformat(d.safe), DAY)
        put(cal, f"B{i}", date.fromisoformat(d.legal), DAY)
        put(cal, f"C{i}", d.kind)
        put(cal, f"D{i}", d.title, wrap=True)
        put(cal, f"E{i}", d.period, "@")
        put(cal, f"F{i}", live(d), UAH)
        put(cal, f"G{i}", "Очікує", inp=True)
        put(cal, f"H{i}", None, inp=True)
        put(cal, f"I{i}", f'=IF(G{i}="Виконано","виконано",IF(G{i}="Не стосується","не стосується",IF(A{i}<TODAY(),IF(C{i}="контроль","перевірити","ПРОСТРОЧЕНО"),IF(A{i}-TODAY()<=7,"цього тижня","попереду"))))')
        put(cal, f"J{i}", d.basis, wrap=True)
    end = 4 + len(items)
    listing(cal, f"G5:G{end}", ["Очікує", "Виконано", "Не стосується"])
    for text, color in (("ПРОСТРОЧЕНО", "FDE2E1"), ("цього тижня", "FFF1C2"), ("виконано", "DDF4E4")):
        cal.conditional_formatting.add(f"A5:J{end}", FormulaRule(formula=[f'$I5="{text}"'], fill=PatternFill("solid", bgColor=color)))

    # ---- Звірки
    title(ver, "Звірки перед відповідальними діями", "Перед сплатою, поданням чи заявою: офіційне джерело, дата, хто звірив. Це копія для людини; скіл веде власний журнал verifications.json.")
    header(ver, 4, ["Дата звірки", "Дія", "Що звірено", "Значення з джерела", "Посилання", "Результат", "Хто підтвердив"], [13, 26, 40, 26, 52, 16, 20])
    journal_rows = range(5, 205)
    for r in journal_rows:
        for col in "ABCDEFG":
            x = ver[f"{col}{r}"]
            x.fill, x.font = INPUT, Font(name=F, size=10, color="0000FF")
        ver[f"A{r}"].number_format = DAY
    listing(ver, "F5:F204", ["Підтверджено", "Змінилося", "Незрозуміло"])

    # ---- Огляд
    title(dash, f"ФОП: {year} рік, {label}", "Жовті клітинки заповнюєте ви. Решту рахують формули.")
    dash.column_dimensions["A"].width, dash.column_dimensions["B"].width, dash.column_dimensions["C"].width = 44, 22, 74
    lines = [
        ("Дохід з початку року, грн", "=Податки!B24", UAH, "аркуш «Доходи»"),
        ("Ліміт доходу на ЄП, грн", f"={ref['lim%d' % g]}" if single else "немає ліміту", UAH, "порівнюється з доходом, отриманим на ЄП"),
        ("Використано ліміту", "=Податки!E24/B5" if single else "немає ліміту", "0.0%", "80%: час планувати; 100%: 15% з перевищення і зміна групи чи системи" if single else ""),
        ("Залишок ліміту, грн", "=B5-Податки!E24" if single else "немає ліміту", UAH, ""),
        ("Витрати, грн", "=Податки!C24", UAH, "враховано лише підтверджені й позначені «Так»"),
        ("Податків нараховано за рік, грн", "=Податки!J24", UAH, "разом з ЄСВ за всі місяці року, навіть майбутні"),
        ("Прострочено справ", f'=COUNTIF(Календар!I5:I{end},"ПРОСТРОЧЕНО")', "0", "аркуш «Календар»"),
        ("Справ на цей тиждень", f'=COUNTIF(Календар!I5:I{end},"цього тижня")', "0", "аркуш «Календар»"),
        ("Найближча дата", f'=IF(COUNTIFS(Календар!G5:G{end},"Очікує",Календар!A5:A{end},">="&TODAY())=0,"немає",_xlfn.MINIFS(Календар!A5:A{end},Календар!G5:G{end},"Очікує",Календар!A5:A{end},">="&TODAY()))', DAY, "найближча невиконана справа"),
        ("Рядків із зауваженнями", f'=SUMPRODUCT((Доходи!N6:N{LAST}<>"")*(Доходи!N6:N{LAST}<>"ок"))+SUMPRODUCT((Витрати!I6:I{LAST}<>"")*(Витрати!I6:I{LAST}<>"ок"))', "0", "перед сплатою розберіть кожне"),
        ("Записів нижче останнього рядка", f'=COUNTA(Доходи!A{LAST + 1}:I{LAST + 3000})+COUNTA(Витрати!A{LAST + 1}:G{LAST + 3000})', "0", f"має бути 0: формули бачать рядки 6-{LAST}"),
        ("Підтверджених звірок", '=COUNTIF(Звірки!F5:F204,"Підтверджено")', "0", "аркуш «Звірки»"),
    ]
    for i, (n, v, fmt, note) in enumerate(lines, 4):
        put(dash, f"A{i}", n, bold=True)
        put(dash, f"B{i}", v, fmt).alignment = Alignment(horizontal="right")
        put(dash, f"C{i}", note, wrap=True)
    if single:
        dash.conditional_formatting.add("B6", FormulaRule(formula=["B6>=1"], fill=PatternFill("solid", bgColor="F8B4B0")))
        dash.conditional_formatting.add("B6", FormulaRule(formula=["AND(B6>=0.8,B6<1)"], fill=PatternFill("solid", bgColor="FFE08A")))
    dash.conditional_formatting.add("B14", FormulaRule(formula=["B14>0"], fill=PatternFill("solid", bgColor="F8B4B0")))
    dash.conditional_formatting.add("B10", FormulaRule(formula=["B10>0"], fill=PatternFill("solid", bgColor="F8B4B0")))
    how = ["Як користуватися", "1. Раз на тиждень вносьте надходження в «Доходи» і витрати у «Витрати» (вставляйте лише значення).",
           "2. Щомісяця звіряйте суму з банківською випискою і звітом ПРРО.", "3. Перед кожною сплатою або звітом звірте норму й занесіть підсумок у «Звірки» з офіційним посиланням.",
           "4. Реквізити беріть лише з електронного кабінету в день оплати.", "5. Після оплати чи другої квитанції поставте «Виконано» в «Календар»."]
    for i, t in enumerate(how, 18):
        dash[f"A{i}"] = t
        dash[f"A{i}"].font = Font(name=F, size=10, bold=i == 18)

    for ws, pane in ((inc, "A6"), (exp, "A6"), (cal, "A5"), (ver, "A5"), (tax, "B5")):
        ws.freeze_panes = pane
    cal.auto_filter.ref = f"A4:J{end}"
    for ws in wb:
        ws.page_setup.orientation, ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = "landscape", 1, 0
        ws.sheet_properties.pageSetUpPr.fitToPage = True
    wb.calculation.fullCalcOnLoad = True
    return wb


def main(argv=None) -> int:
    c.utf8_stdout()
    ap = argparse.ArgumentParser(description="Excel-книга ФОП на рік")
    ap.add_argument("--year", type=int, required=True)
    ap.add_argument("--profile", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    try:
        if a.out.exists():
            raise c.FopError(f"{a.out} уже існує. У ньому може бути ваш облік: вкажіть інше ім'я.")
        profile = load_profile(a.profile)
        wb = build(a.year, profile)
        if not profile.get("periods"):
            print("УВАГА: якщо систему, групу або ПДВ змінювали цього чи минулого року, опишіть це в periods.", file=sys.stderr)
        a.out.parent.mkdir(parents=True, exist_ok=True)
        wb.save(a.out)
        print(f"Створено {a.out}")
        return 0
    except (c.FopError, OSError) as e:
        print(f"ПОМИЛКА: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
