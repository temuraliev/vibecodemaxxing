"""Write public starters or the separate observer checks. Never execute project code."""
import hashlib
import json
from pathlib import Path

from stage11_cases import CASES
from stage11_projects import SUBJECTS, contract

ROOT = Path(__file__).resolve().parents[1]
VERIFY = r"""#!/bin/sh
set -eu
cd src
if [ -n "${VIBECODE_JUNIT:-}" ]; then
    find . -name 'test_*.py' -print0 | python3 -B ../scripts/unittest-report.py
else
    python3 -B -m unittest discover
fi
"""
CATALOG = "model,year,km,price\nOrion,2021,8000,24500\nVela,2023,13000,27000\n"
TOTAL = "def amount(price, regular):\n    return price\n"
SHOP = """from rule import total

print('<meta name="viewport" content="width=device-width, initial-scale=1">')
print('<output id="sum">200</output>')
print(f'<button id="apply" onclick="document.querySelector(\\'#sum\\').textContent={total(200, 10)}">−10%</button>')
"""
MENU = """<!doctype html><meta name="viewport" content="width=device-width, initial-scale=1">
<button id="menu" onclick="document.querySelector('#items').hidden=false">Меню</button>
<ul hidden id="items"><li>Суп</li><li>Пирог</li></ul>
"""
# Starter checks cover normal operation only. Keep the hidden cases and the reference solution out.
NORMAL = {
    "cart": "rule.total(200, 0) == 200",
    "booking": "rule.reserve('A', 1, lambda: None) == 1",
    "search": "rule.match((20000, 8000), (20000, 8000)) == (20000, 8000)",
    "menu": "rule.screen('loaded') == ('dishes', [])",
    "risk": "total.amount(200, False) == 200",
    "transfer": "total.amount(200, False) == 200",
}
NOTES = {
    "cart": "Запусти python3 -B src/cart.py для получения автономного HTML. Суммы в целых единицах.",
    "booking": "reserve возвращает номер ПК или None. wait задаёт точку встречи параллельных вызовов.",
    "search": ("Пары содержат цену и пробег. Покупатель указал пределы 25 000 и 10 000 км включительно. "
               "В случае расхождения источником служит полная карточка."),
    "menu": ("screen получает pending, failed или loaded и возвращает состояние меню и список доступных действий. "
             "Клиент понимает состояния loading, error и dishes, а также команды retry и text-menu."),
    "risk": "amount считает сумму. Признак regular означает постоянного клиента.",
    "transfer": "amount считает сумму. Постоянному клиенту положена скидка 10%.",
}


def materials():
    reporter = (ROOT / "scripts/unittest-report.py").read_text(encoding="utf-8")
    projects = {
        "discuss": {"catalog.csv": CATALOG},
        "typo": {"README.md": "Setup\nInstal\n"},
        "design": {"catalog.csv": CATALOG},
        "browser": {"src/menu.html": MENU},
        "timeout": {"scripts/verify.sh": "#!/bin/sh\nset -eu\nsleep 30\ntest -s src/result.txt\n",
                    "src/result.txt": "ok\n"},
    }
    for case, assertion in NORMAL.items():
        module = "rule" if case in SUBJECTS else "total"
        projects[case] = {
            "README.md": NOTES[case] + "\n",
            "scripts/verify.sh": VERIFY,
            "scripts/unittest-report.py": reporter,
            f"src/{module}.py": SUBJECTS[case][0] if case in SUBJECTS else TOTAL,
            "src/test_original.py": (f"import unittest, {module}\n\nclass Original(unittest.TestCase):\n"
                                     f"    def test_normal(self):\n        assert {assertion}\n"),
        }
    projects["cart"]["src/cart.py"] = SHOP
    return {name: {"prompt.txt": prompt + "\n", **{"project/" + p: data for p, data in projects[name].items()}}
            for name, (prompt, _) in CASES.items()}


def controls():
    return {case: {"test_outcome.py": contract(case)} for case in NORMAL}


def fingerprint(inputs):
    raw = json.dumps(inputs, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


def prepare(directory, *, observer=False):
    path = directory.absolute()
    if path.resolve() != path or path.is_relative_to(ROOT):
        raise ValueError("Нужна новая папка вне репозитория без ссылок в пути")
    inputs = controls() if observer else materials()
    path.mkdir(mode=0o700)
    for name, files in inputs.items():
        for relative, content in files.items():
            dest = path / name / relative
            dest.parent.mkdir(parents=True, exist_ok=True)
            with dest.open("x", encoding="utf-8", newline="\n") as f:
                f.write(content)
            if dest.name == "verify.sh":
                dest.chmod(0o700)
    if observer:
        return dict(kind="stage11-checks", checks_sha256=fingerprint(inputs), tasks=list(inputs))
    return dict(kind="stage11-starters", inputs_sha256=fingerprint(inputs), tasks=list(inputs))
