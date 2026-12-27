"""Де лежать дані користувача: одна тека поза проєктами, спільна для всіх репозиторіїв.

  python home.py where                 де дані зараз і звідки це відомо (код 3: ще не налаштовано)
  python home.py set "ШЛЯХ"            обрати теку даних (Документи, Google Диск, будь-яка інша)
  python home.py set --default         обрати теку за замовчуванням: Документи/business-ua
  python home.py use-project           для цього проєкту лишити дані в ./business
  python home.py path fop/profile.json повний шлях до файла в теці даних
  python home.py migrate --from ШЛЯХ   скопіювати старі дані в теку даних; нічого не видаляє й не перезаписує

Вказівник лежить у домашній теці: ~/.business-ua/config.json. Паролів і ключів тут немає.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

NAME = "business-ua"
LOCAL_MARK = ".local"
NOTE = "ВАЖЛИВО-не-видаляти.txt"
NOTE_TEXT = (
    "Це тека даних скіла business-ua: профіль справи, податковий облік, договори, плани.\n"
    "Не видаляйте й не перейменовуйте її. Щоб перенести, скажіть асистенту: «перенеси теку даних».\n"
    "Паролів, ключів КЕП і кодів із SMS тут бути не повинно.\n"
)


def utf8_stdout() -> None:
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8")
        except Exception:
            pass


def config_path() -> Path:
    env = os.environ.get("BUSINESS_UA_CONFIG")
    return Path(env) if env else Path.home() / f".{NAME}" / "config.json"


def read_config() -> dict:
    try:
        d = json.loads(config_path().read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def documents() -> Path:
    if os.name == "nt":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as k:
                return Path(os.path.expandvars(winreg.QueryValueEx(k, "Personal")[0]))
        except Exception:
            pass
    return Path.home() / "Documents"


def default_dir() -> Path:
    return documents() / NAME


def cloud_candidates() -> list[str]:
    """Теки хмарних дисків, які вже є на цьому комп'ютері. Лише підказка для користувача."""
    out: list[Path] = []
    names = ("My Drive", "Мій диск", "Мой диск")
    if os.name == "nt":
        for letter in "DEFGHIJKLMNOPQRSTUVWXYZ":
            for n in names:
                out.append(Path(f"{letter}:/") / n)
    home = Path.home()
    for n in names:
        out.append(home / "Google Drive" / n)
    out.append(home / "Google Drive")
    cs = home / "Library" / "CloudStorage"
    try:
        out += [p / n for p in cs.glob("GoogleDrive-*") for n in names]
    except OSError:
        pass
    out += [home / "OneDrive", home / "Dropbox"]
    found = []
    for p in out:
        try:
            if p.is_dir() and str(p) not in found:
                found.append(str(p))
        except OSError:
            pass
    return found


def _all_copied(src: Path, dst: Path) -> bool:
    """Чи всі файли старої теки вже є в теці даних (за назвою й розміром; швидка перевірка без хешів)."""
    try:
        files = [f for f in src.rglob("*") if f.is_file() and "__pycache__" not in f.parts]
        return bool(files) and all((dst / f.relative_to(src)).is_file()
                                   and (dst / f.relative_to(src)).stat().st_size == f.stat().st_size for f in files)
    except OSError:
        return False


def resolve(project: Path | None = None) -> dict:
    """Порядок: змінна середовища → ./business із позначкою .local → вказівник → ще не налаштовано."""
    project = (project or Path.cwd()).resolve()
    local = project / "business"
    legacy = project / "fop"
    cfg = read_config()
    info = {
        "data_dir": None, "source": "none", "config": str(config_path()),
        "project_business": str(local) if local.is_dir() else None,
        "project_legacy_fop": str(legacy) if legacy.is_dir() and (legacy / "profile.json").exists() else None,
    }
    env = os.environ.get("BUSINESS_UA_DATA")
    if env:
        info.update(data_dir=str(Path(env)), source="env")
    elif (local / LOCAL_MARK).exists():
        info.update(data_dir=str(local), source="project")
    elif cfg.get("data_dir"):
        info.update(data_dir=str(Path(cfg["data_dir"])), source="config")
    if info["data_dir"]:
        d = Path(info["data_dir"])
        info["exists"] = d.is_dir()
        if not info["exists"]:
            info["warning"] = ("Теки даних немає за цим шляхом. Можливо, хмарний диск не підключено або не синхронізовано. "
                               "Не створюй нову порожню: спершу запитай користувача.")
        if info["project_legacy_fop"] and info["exists"]:
            info["project_legacy_fop_copied"] = _all_copied(Path(info["project_legacy_fop"]), d / "fop")
        if info["source"] == "config" and info["project_business"] and Path(info["project_business"]) != d:
            info["note"] = ("У проєкті є власна тека business/. Запитай користувача: працювати зі спільною текою даних, "
                            "перенести ці дані в неї (migrate) чи лишити проєкт окремо (use-project).")
    else:
        info["suggest_default"] = str(default_dir())
        info["cloud_folders_found"] = cloud_candidates()
        info["next"] = ("Запитай користувача один раз, де зберігати дані: Документи (за замовчуванням), тека хмарного диска "
                        "чи лише цей проєкт. Потім: home.py set ШЛЯХ | set --default | use-project.")
    return info


def cmd_set(path: Path) -> dict:
    path = path.expanduser()
    if not path.is_absolute():
        raise SystemExit("Вкажіть повний шлях до теки даних")
    existed = path.is_dir() and any(path.iterdir())
    path.mkdir(parents=True, exist_ok=True)
    note = path / NOTE
    if not note.exists():
        note.write_text(NOTE_TEXT, encoding="utf-8")
    cp = config_path()
    cp.parent.mkdir(parents=True, exist_ok=True)
    cfg = read_config()
    cfg["data_dir"] = str(path)
    cp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"data_dir": str(path), "config": str(cp),
            "state": "знайдено наявні дані, нічого не змінено" if existed else "створено нову теку"}


def cmd_use_project(project: Path) -> dict:
    local = project.resolve() / "business"
    local.mkdir(exist_ok=True)
    (local / LOCAL_MARK).write_text("Дані цього проєкту лишаються тут, а не в спільній теці business-ua.\n", encoding="utf-8")
    return {"data_dir": str(local), "source": "project",
            "note": "Якщо проєкт під git, додай business/ у .gitignore."}


def _digest(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def cmd_migrate(src: Path, dst: Path, sub: str = "") -> dict:
    """Копіює файли, не перезаписує наявні й нічого не видаляє. Перевіряє кожну копію за SHA-256."""
    src = src.resolve()
    if not src.is_dir():
        raise SystemExit(f"Немає теки {src}")
    target = dst / sub if sub else dst
    if src == target.resolve() or target.resolve() in src.parents or src in target.resolve().parents:
        raise SystemExit("Звідки й куди збігаються або вкладені одна в одну")
    copied, same, conflicts = [], [], []
    for f in sorted(p for p in src.rglob("*") if p.is_file()):
        rel = f.relative_to(src)
        if rel.name in (LOCAL_MARK,) or "__pycache__" in rel.parts:
            continue
        t = target / rel
        if t.exists():
            (same if _digest(t) == _digest(f) else conflicts).append(str(rel))
            continue
        t.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(f, t)
        if _digest(t) != _digest(f):
            raise SystemExit(f"Копія {rel} не збігається з оригіналом. Зупинено, оригінали на місці.")
        copied.append(str(rel))
    return {"from": str(src), "to": str(target), "copied": copied, "already_same": same, "conflicts_not_copied": conflicts,
            "next": "Оригінали не видалено. Покажи користувачу список і конфлікти; стару теку він видаляє сам, коли перевірить."}


def data_file(rel: str, project: Path | None = None) -> Path:
    """Шлях до файла в теці даних; якщо її не налаштовано, то ./business (як раніше)."""
    d = resolve(project)["data_dir"]
    return (Path(d) if d else Path("business")) / rel


def main() -> int:
    utf8_stdout()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    w = sub.add_parser("where"); w.add_argument("--project", type=Path, default=None)
    s = sub.add_parser("set"); s.add_argument("path", nargs="?", type=Path); s.add_argument("--default", action="store_true")
    u = sub.add_parser("use-project"); u.add_argument("--project", type=Path, default=Path.cwd())
    p = sub.add_parser("path"); p.add_argument("rel"); p.add_argument("--project", type=Path, default=None)
    m = sub.add_parser("migrate"); m.add_argument("--from", dest="src", type=Path, required=True)
    m.add_argument("--into", default="", help="підтека в теці даних, наприклад fop для старої теки fop/")
    a = ap.parse_args()
    if a.cmd == "where":
        r = resolve(a.project)
        print(json.dumps(r, ensure_ascii=False, indent=2))
        return 0 if r["data_dir"] and r.get("exists") else 3
    if a.cmd == "set":
        if not a.default and not a.path:
            raise SystemExit("Вкажіть шлях або --default")
        r = cmd_set(default_dir() if a.default else a.path)
    elif a.cmd == "use-project":
        r = cmd_use_project(a.project)
    elif a.cmd == "path":
        print(data_file(a.rel, a.project))
        return 0
    else:
        d = resolve()["data_dir"]
        if not d:
            raise SystemExit("Теку даних ще не обрано: спершу home.py set")
        r = cmd_migrate(a.src, Path(d), a.into)
    print(json.dumps(r, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
