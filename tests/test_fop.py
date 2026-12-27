import json
import sys
from datetime import date, timedelta
from decimal import Decimal as D
from pathlib import Path

import pytest

SKILL = Path(__file__).resolve().parent.parent / "skills" / "business-ua"
sys.path.insert(0, str(SKILL / "scripts"))

import fop  # noqa: E402
import fop_core as c  # noqa: E402
import gate  # noqa: E402


# ---------- показники: звірено з опублікованими значеннями
@pytest.mark.parametrize("year,ep1,ep2,vz,esv,esvmax,limits", [
    (2026, "332.80", "1729.40", "864.70", "1902.34", "38046.80", (1444049, 7211598, 10091049)),
    (2027, "369.10", "1909.20", "954.60", "2100.12", "42002.40", (1594182, 7961364, 11140182)),
])
def test_params(year, ep1, ep2, vz, esv, esvmax, limits):
    p = c.params(year)
    assert (p.ep1_max, p.ep2_max, p.vz_fixed, p.esv_min, p.esv_max) == tuple(map(D, (ep1, ep2, vz, esv, esvmax)))
    assert tuple(p.limits.values()) == limits


def test_unknown_or_draft_year_refused(monkeypatch):
    with pytest.raises(c.FopError):
        c.params(2028)
    data = c.raw_params()
    data["years"]["2028"] = {**data["years"]["2027"], "status": "draft"}
    monkeypatch.setattr(c, "raw_params", lambda: data)
    with pytest.raises(c.FopError, match="draft"):
        c.params(2028)


# ---------- розрахунки
def test_fixed_totals_match_published():
    assert c.single_fixed(2027, 1)["разом на місяць"] == D("3423.82")
    assert c.single_fixed(2027, 2)["разом на місяць"] == D("4963.92")
    assert c.single_fixed(2026, 2)["разом за період"] == D("53957.28")
    with pytest.raises(c.FopError):
        c.single_fixed(2027, 2, ep_monthly="1909.21")


@pytest.mark.parametrize("ytd,prev,ep,vz", [
    (37000, 0, "1850", "370"), (174830, 37000, "6891.50", "1378.30"),
    (506618, 174830, "16589.40", "3317.88"), (618951, 506618, "5616.65", "1123.33"),
])
def test_g3_quarters(ytd, prev, ep, vz):
    r = c.single_g3(2026, ytd, prev)
    assert (r["ЄП до сплати"], r["ВЗ до сплати"]) == (D(ep), D(vz))


def test_g3_over_limit_and_guards():
    lim = c.params(2027).limit(3)
    r = c.single_g3(2027, lim + 1000, lim - 1000)
    assert r["ЄП до сплати"] == D("50.00") and r["ЄП 15% з перевищення"] == D("150.00")
    for bad in ((100, 200), (-1, 0), ("abc", 0), ("NaN", 0)):
        with pytest.raises(c.FopError):
            c.single_g3(2027, *bad)


def test_general_bounds():
    r = c.general(2026, [1000, 300000, -5000, 0, 50000])
    assert r["ЄСВ помісячно"] == [D("1902.34"), D("38046.80"), D(0), D(0), D("11000.00")]
    assert r["ПДФО 18%"] == D("62280.00") and r["ВЗ 5%"] == D("17300.00")
    assert c.general(2026, [-5000])["разом"] == 0


def test_compare_flags_vat_and_limits():
    rows = {r["система"]: r for r in c.compare(2027, 2_000_000, 500_000, group2_ok=True, group1_ok=True)}
    assert rows["ЄП 1 група"]["податки"] is None
    assert rows["ЄП 2 група"]["податки"] == D("59567.04")
    assert rows["ЄП 3 група 5%"]["податки"] == D("145201.44")
    assert "ПДВ" in rows["Загальна"]["примітка"]


def test_payroll():
    r = c.payroll(2027, 20000)
    assert (r["на руки"], r["ЄСВ роботодавця"], r["повна вартість для ФОП"]) == (D("15400"), D("4400"), D("24400"))
    assert c.payroll(2027, 5000)["ЄСВ роботодавця"] == D("2100.12")
    assert c.payroll(2027, 5000, main_job=False)["ЄСВ роботодавця"] == D("1100.00")
    assert c.payroll(2027, 5000, full_month=False)["ЄСВ роботодавця"] == D("1100.00")


def test_penalty():
    assert c.esv_penalty("5707.02", 10)["разом санкцій"] == D("1198.47")
    assert c.esv_penalty(100, 0)["разом санкцій"] == 0


# ---------- календар
def find(items, title, period=None):
    return [x for x in items if title in x.title and (period is None or x.period == period)]


def test_calendar_group3_2027():
    it = c.calendar(2027, {"group": 3, "registered_on": "2025-01-10"})
    assert [x.safe for x in find(it, "Декларація платника ЄП 3")] == ["2027-02-09", "2027-05-10", "2027-08-09", "2027-11-09"]
    assert [x.safe for x in find(it, "3 групи") if x.kind == "сплата"] == ["2027-02-19", "2027-05-20", "2027-08-19", "2027-11-19"]
    esv = find(it, "ЄСВ за себе")
    assert [x.safe for x in esv] == ["2027-01-19", "2027-04-19", "2027-07-19", "2027-10-19"]
    assert [x.amount for x in esv] == ["5707.02"] + ["6300.36"] * 3  # 4 кв. 2026 за ставками 2026


def test_calendar_group2_weekends():
    it = c.calendar(2027, {"group": 2, "registered_on": "2024-01-10"})
    pay = [x.safe for x in find(it, "Єдиний податок")]
    assert len(pay) == 12 and {"2027-02-19", "2027-03-19", "2027-06-18", "2027-11-19"} <= set(pay)
    assert find(it, "Річна декларація")[0].safe == "2027-03-01"


def test_calendar_new_fop():
    it = c.calendar(2027, {"group": 2, "registered_on": "2027-02-18"})
    assert find(it, "Єдиний податок")[0].period == "03.2027"
    assert find(it, "ЄСВ за себе")[0].amount == "4200.24"  # лютий і березень
    assert not find(it, "Річна декларація")
    it = c.calendar(2027, {"group": 3, "registered_on": "2027-05-05", "single_since": "2027-05-05"})
    assert find(it, "Декларація платника")[0].period == "2 кв. 2027"


def test_calendar_general_staff_vat():
    it = c.calendar(2027, {"system": "general", "employees": 8, "vat": True, "vat_period": "quarter", "registered_on": "2020-01-01"})
    assert find(it, "майновий стан")[0].safe == "2027-04-30"
    assert [x.safe for x in find(it, "Аванс ПДФО")] == ["2027-04-19", "2027-07-19", "2027-10-19"]
    assert len(find(it, "Податковий розрахунок")) == 4 and find(it, "інвалідністю")
    assert [x.period for x in find(it, "Декларація з ПДВ")] == ["12.2026", "1 кв. 2027", "2 кв. 2027", "3 кв. 2027"]


@pytest.mark.parametrize("group", [1, 2, 3])
def test_safe_date_never_late_never_weekend(group):
    for year in (2026, 2027):
        for x in c.calendar(year, {"group": group}):
            d = date.fromisoformat(x.safe)
            assert d.weekday() < 5 and x.safe <= x.legal


@pytest.mark.parametrize("bad", [{"group": 1, "employees": 1}, {"group": 2, "employees": 11}, {"group": 2, "vat": True}, {"group": 4}, {"system": "x"}, {"registered_on": "10.03.2025"}])
def test_bad_profiles(bad):
    with pytest.raises(c.FopError):
        c.check_profile(bad)


def test_ics():
    text = fop.ics(c.calendar(2027, {"group": 3}))
    assert text.count("BEGIN:VEVENT") == text.count("END:VEVENT") > 10
    assert all(len(x.encode()) <= 75 for x in text.split("\r\n"))


# ---------- зміна системи, групи, року
def names(items):
    return {(x.title.split(" (")[0], x.period) for x in items}


def test_general_to_g3_midyear():
    it = c.calendar(2027, {"registered_on": "2020-01-01", "periods": [
        {"from": "2020-01-01", "system": "general"}, {"from": "2027-04-01", "system": "single", "group": 3}]}, tail=True)
    n = names(it)
    assert ("Аванс ПДФО і ВЗ", "1 кв. 2027") in n and ("Аванс ПДФО і ВЗ", "2 кв. 2027") not in n
    assert ("Декларація про майновий стан і доходи", "2026") in n and ("Декларація про майновий стан і доходи", "2027") in n
    assert ("Декларація платника ЄП 3 групи", "1 кв. 2027") not in n and ("Декларація платника ЄП 3 групи", "2 кв. 2027") in n
    assert [x.amount for x in find(it, "ЄСВ за себе")][:3] == ["", "", "6300.36"]


def test_g3_to_general_from_january():
    it = c.calendar(2027, {"registered_on": "2020-01-01", "periods": [{"from": "2020-01-01", "group": 3}, {"from": "2027-01-01", "system": "general"}]})
    assert find(it, "3 групи", "4 кв. 2026") and not find(it, "3 групи", "1 кв. 2027")


def test_g2_to_g3_needs_quarterly_declaration():
    it = c.calendar(2027, {"registered_on": "2020-01-01", "periods": [{"from": "2020-01-01", "group": 2}, {"from": "2027-04-01", "group": 3}]}, tail=True)
    assert len([x for x in it if x.title == "Єдиний податок"]) == 3
    assert find(it, "через перехід", "1 кв. 2027")[0].safe == "2027-05-10"
    assert find(it, "Річна декларація платника", "2026") and not find(it, "Річна декларація платника", "2027")


def test_tail_shows_q4_of_requested_year():
    it = c.calendar(2026, {"group": 3, "registered_on": "2026-10-01", "single_since": "2026-10-01"}, tail=True)
    assert [(x.safe, x.amount) for x in find(it, "", "4 кв. 2026")] == [("2027-01-19", "5707.02"), ("2027-02-09", ""), ("2027-02-19", "")]


def test_newcomer_month_before_single_tax():
    it = c.calendar(2027, {"group": 2, "registered_on": "2026-12-20"})
    assert find(it, "до початку ЄП")[0].safe == "2027-04-30"


@pytest.mark.parametrize("bad", [
    {"group": 3, "registered_on": "2020-01-01", "single_since": "2027-04-01"},
    {"registered_on": "2020-01-01", "periods": [{"from": "2020-01-01", "group": 2}, {"from": "2027-05-01", "group": 3}]},
    {"registered_on": "2020-01-01", "periods": [{"from": "2020-01-01", "group": 2}, {"from": "2019-01-01", "group": 3}]},
    {"esv_exempt": "false"}, {"vat": "false"}, {"group": 2, "employees": "2"}, {"group": 2, "ep_monthly": "1729.40"},
])
def test_ambiguous_profiles_refused(bad):
    with pytest.raises(c.FopError):
        c.check_profile(bad)


def test_community_rate_bound_to_year():
    pr = {"group": 2, "ep_monthly": {"2026": "1500", "2027": "1909.21"}}
    assert find(c.calendar(2026, pr), "Єдиний податок")[0].amount == "1500.00"
    with pytest.raises(c.FopError):
        c.calendar(2027, pr)
    assert find(c.calendar(2027, {"group": 2, "ep_monthly": {"2026": "1500"}}), "Єдиний податок")[0].amount == "1909.20"


def test_rules_belong_to_year(monkeypatch):
    data = c.raw_params()
    data["years"]["2027"]["rules"]["esv_rate"] = "0.24"
    monkeypatch.setattr(c, "raw_params", lambda: data)
    esv = find(c.calendar(2027, {"group": 3}), "ЄСВ за себе")
    assert esv[0].amount == "5707.02" and esv[1].amount == "6873.12"


def test_compare_small_income_not_zero():
    row = c.compare(2027, 25000, 0)[-1]
    assert row["податки"] >= D("25201.44")


def test_cli_negative_first_month(capsys):
    assert fop.main(["general", "--year", "2027", "--profits", "-3000,40000"]) == 0


def test_payer_without_staff_reports():
    assert find(c.calendar(2027, {"group": 3, "pays_individuals": True}), "Податковий розрахунок")


def test_tails_after_status_change():
    it = c.calendar(2027, {"group": 3, "registered_on": "2020-01-01", "esv_exempt": True, "esv_exempt_from": "2027-02-10", "employees": 0, "employees_until": "2026-12-20"})
    assert [(x.period, x.amount) for x in find(it, "ЄСВ за себе")] == [("4 кв. 2026", "5707.02"), ("1 кв. 2027", "4200.24")]
    assert [x.period for x in find(it, "Податковий розрахунок")] == ["4 кв. 2026"]
    for bad in ({"esv_exempt": True}, {"periods": [{"from": "2027-04-01", "group": 3}]},
                {"registered_on": "2027-05-18", "periods": [{"from": "2027-05-18", "group": 2}]}):
        with pytest.raises(c.FopError):
            c.check_profile(bad)


def test_payments_follow_transition_reports():
    it = c.calendar(2027, {"registered_on": "2020-01-01", "periods": [{"from": "2020-01-01", "group": 2}, {"from": "2027-04-01", "system": "general"}]})
    assert find(it, "15%", "1 кв. 2027")[0].safe == "2027-05-20"
    it = c.calendar(2027, {"group": 2, "registered_on": "2027-05-18"}, tail=True)
    assert find(it, "за місяць до початку ЄП, якщо")[0].safe == "2028-05-10"


def test_last_quarterly_vat_return_kept():
    it = c.calendar(2027, {"registered_on": "2020-01-01", "vat_period": "quarter", "periods": [
        {"from": "2020-01-01", "group": 3, "vat": True}, {"from": "2027-06-01", "group": 3}]})
    assert find(it, "квартальна", "2 кв. 2027") and not find(it, "квартальна", "3 кв. 2027")


# ---------- контрольні ворота
T = date(2027, 1, 18)
SUBJ = "ЄСВ 4 кв. 2026"
GOV = "https://tax.gov.ua/x"
VALUES = {"amount": "5707.02", "requisites": "…1234"}


def rec(log, key, value=None, url=GOV, day=T, subject=SUBJ, year=2026, *more):
    value = VALUES.get(key, "так") if value is None else value
    return gate.main(["record", "--key", key, "--year", str(year), "--subject", subject, "--value", value, "--url", url, "--log", str(log), *more], today=day)


def chk(log, day=T, subject=SUBJ, cmd="check", action="pay", tax="esv", year=2026):
    return gate.main([cmd, "--action", action, *(["--tax", tax] if tax else []), "--subject", subject, "--year", str(year), "--log", str(log)], today=day)


def fill(log):
    assert rec(log, "budget", "mzp=8647;pm=3328") == 0
    for k in ("tax_changes", "deadline", "amount", "requisites", "esv"):
        assert rec(log, k) == 0


def test_gate_blocks_until_everything_checked(tmp_path):
    log = tmp_path / "v.json"
    assert chk(log) == 2
    assert chk(log, cmd="approve") == 2 and not log.exists()
    fill(log)
    assert chk(log) == 0
    assert chk(log, cmd="approve") == 0
    assert json.loads(log.read_text("utf-8"))[-1]["type"] == "approval"


def test_gate_expiry_and_subject(tmp_path):
    log = tmp_path / "v.json"
    fill(log)
    assert chk(log, T + timedelta(1)) == 2                 # реквізити лише на сьогодні
    assert chk(log, subject="ЄСВ за себе 4 кв. 2026") == 2  # інша справа


def test_gate_year_and_tax_must_be_explicit(tmp_path):
    log = tmp_path / "v.json"
    fill(log)
    assert chk(log, subject="ЄСВ 1 кв. 2027") == 1  # рік не збігається
    assert chk(log, subject="ЄСВ") == 1
    assert chk(log, tax=None) == 1
    assert "local_rate" in gate.required("pay", "ep12") and "kved" in gate.required("report", "ep3")


def test_gate_tax_must_match_subject(tmp_path):
    log = tmp_path / "v.json"
    fill(log)
    for tax in ("other", "vz", "ep12", "staff"):
        assert chk(log, tax=tax) == 1
    assert chk(log, subject="ЄСВ 4 кв. 2026, сплата 19.01.2027", year=2027) == 1
    for tax, subj in (("ep12", "Единый налог январь 2026"), ("ep3", "ЄП і ВЗ 4 кв. 2026"), ("vat", "НДС декабрь 2026"), ("staff", "ЄСВ за працівників 12.2026")):
        assert chk(log, tax=tax, subject=subj) == 2
    r = gate.evaluate("report", "Декларація ЄП з додатком ЄСВ 2026", 2026, [], T, "ep3")
    assert "esv" in [x["key"] for x in r["бракує"]]


def test_gate_does_not_reuse_other_case(tmp_path):
    log = tmp_path / "v.json"
    for k in gate.required("change_group", None):
        v = "mzp=9546;pm=3691" if k == "budget" else "так"
        assert rec(log, k, v, year=2027, subject="Перехід на 3 групу") == 0
    assert chk(log, action="change_group", tax=None, year=2027, subject="Перехід на 3 групу") == 0
    assert chk(log, action="change_group", tax=None, year=2027, subject="Перехід на 2 групу") == 2


def test_gate_rejects_weak_evidence(tmp_path):
    log = tmp_path / "v.json"
    for url in ("https://blog.example.com", "https://tax.gov.ua.evil.com/x", "https://evilgov.ua"):
        assert rec(log, "requisites", url=url) == 1
    assert rec(log, "deadline", " ") == 1 and rec(log, "amount", "десь 5 тисяч") == 1 and rec(log, "requisites", "перевірено 27.12.2026") == 1
    assert rec(log, "budget", "mzp=9000;pm=3328") == 2
    assert rec(log, "budget", "8647") == 1
    log.unlink()
    fill(log)
    assert chk(log) == 0
    assert rec(log, "deadline", "змінилося", GOV, T, SUBJ, 2026, "--result", "changed") == 0
    assert chk(log) == 2  # остання негативна звірка важливіша за попередню позитивну


def test_gate_keeps_broken_log(tmp_path):
    log = tmp_path / "v.json"
    log.write_text("{зламано", "utf-8")
    assert rec(log, "esv") == 1 and log.read_text("utf-8") == "{зламано"


def test_every_calendar_action_exists():
    prof = {"system": "general", "employees": 9, "vat": True}
    assert {x.action for x in c.calendar(2027, prof)} | {x.action for x in c.calendar(2027, {"group": 1})} <= set(gate.ACTIONS)
    assert {k for _, ks in gate.ACTIONS.values() for k in ks} <= set(gate.KEYS)


# ---------- Excel
def test_workbook_never_overwrites(tmp_path):
    import workbook
    prof, out = SKILL / "assets" / "profile.example.json", tmp_path / "a.xlsx"
    args = ["--year", "2027", "--profile", str(prof), "--out", str(out)]
    assert workbook.main(args) == 0
    before = out.read_bytes()
    assert workbook.main(args) == 1 and out.read_bytes() == before


# ---------- тека даних: одна на всі проєкти
import home  # noqa: E402


@pytest.fixture
def clean_home(tmp_path, monkeypatch):
    monkeypatch.setenv("BUSINESS_UA_CONFIG", str(tmp_path / "cfg" / "config.json"))
    monkeypatch.delenv("BUSINESS_UA_DATA", raising=False)
    proj = tmp_path / "proj"
    proj.mkdir()
    monkeypatch.chdir(proj)
    return tmp_path


def test_home_not_configured(clean_home):
    r = home.resolve()
    assert r["data_dir"] is None and r["source"] == "none" and "suggest_default" in r
    assert home.data_file("fop/profile.json") == Path("business") / "fop/profile.json"


def test_home_set_and_shared_between_projects(clean_home):
    data = clean_home / "Диск" / "business-ua"
    r = home.cmd_set(data)
    assert r["state"] == "створено нову теку" and (data / home.NOTE).exists()
    other = clean_home / "other"
    other.mkdir()
    for proj in (clean_home / "proj", other):
        got = home.resolve(proj)
        assert got["source"] == "config" and Path(got["data_dir"]) == data and got["exists"]
    assert home.cmd_set(data)["state"] == "знайдено наявні дані, нічого не змінено"
    assert home.data_file("fop/x.json") == data / "fop/x.json"


def test_home_missing_folder_warns(clean_home):
    data = clean_home / "drive" / "business-ua"
    home.cmd_set(data)
    (data / home.NOTE).unlink()
    data.rmdir()
    r = home.resolve()
    assert r["exists"] is False and "warning" in r


def test_home_project_override_and_note(clean_home):
    data = clean_home / "data"
    home.cmd_set(data)
    proj = clean_home / "proj"
    (proj / "business").mkdir()
    assert "note" in home.resolve(proj)
    home.cmd_use_project(proj)
    r = home.resolve(proj)
    assert r["source"] == "project" and Path(r["data_dir"]) == proj / "business"


def test_home_migrate_keeps_originals_and_conflicts(clean_home):
    data = clean_home / "data"
    home.cmd_set(data)
    old = clean_home / "proj" / "fop"
    old.mkdir()
    (old / "profile.json").write_text("{}", encoding="utf-8")
    (old / "book.xlsx").write_bytes(b"abc")
    (data / "fop").mkdir()
    (data / "fop" / "book.xlsx").write_bytes(b"other")
    r = home.cmd_migrate(old, data, "fop")
    assert r["copied"] == ["profile.json"] and r["conflicts_not_copied"] == ["book.xlsx"]
    assert (old / "profile.json").exists() and (data / "fop" / "book.xlsx").read_bytes() == b"other"
    assert home.cmd_migrate(old, data, "fop")["already_same"] == ["profile.json"]
    assert home.resolve(clean_home / "proj")["project_legacy_fop_copied"] is False
    (data / "fop" / "book.xlsx").write_bytes(b"abc")
    assert home.resolve(clean_home / "proj")["project_legacy_fop_copied"] is True
    with pytest.raises(SystemExit):
        home.cmd_migrate(data / "fop", data)


def test_gate_log_goes_to_data_dir(clean_home, capsys):
    data = clean_home / "data"
    home.cmd_set(data)
    code = gate.main(["record", "--key", "budget", "--year", "2027", "--subject", "x", "--value", "mzp=9546;pm=3691", "--url", "https://zakon.rada.gov.ua/x"])
    assert code == 0 and (data / "fop" / "verifications.json").exists()
