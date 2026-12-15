"""One local client journal per checkout. A saved decision never grants external access."""
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import secrets

from hook_state import update_state
from scenarios import read_local, unique_keys

BASE = Path(".local/state/vibecode-harness/agency")
LIMIT = 2 * 1024 * 1024
ACTIONS = {"setup": "start", "discovery": "propose", "approval": "owner_scope", "build": "coordinate",
           "ready": "owner_pilot", "pilot": "employee_check", "measurement": "measure",
           "assessed": "owner_decision", "closed": "finished", "cancelled": "stopped"}
REPLIES = {"approval": ("утверждаю план внедрения", "build"),
           "ready": ("разрешаю пилот", "pilot"), "assessed": ("заверши внедрение", "closed")}


def require(ok, message="Проверь поля и текущий этап внедрения"):
    if not ok:
        raise ValueError(message)


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def workspace(root):
    return hashlib.sha256(os.fsencode(root)).hexdigest()


def safe_path(root, key):
    path = Path.home() / BASE / (key + ".json")
    for p in (path, path.with_name(path.name + ".lock")):
        require(p.is_absolute() and not p.is_relative_to(root) and p.resolve() == p
                and (not p.exists() or (p.is_file() and p.stat().st_nlink == 1)), "Небезопасный путь карточки")
    return path


def validate(data, key):
    require(set(data) == {"schema", "workspace", "root_id", "revision", "cases", "notes", "promises"}
            and data["schema"] == 1 and data["workspace"] == key
            and type(data["revision"]) is int and data["revision"] > 0
            and isinstance(data["cases"], list) and data["cases"] and isinstance(data["notes"], list)
            and isinstance(data["promises"], list),
            "Повреждён журнал внедрения")
    for case in data["cases"]:
        require(case["stage"] in ACTIONS and re.fullmatch("[a-f0-9]{64}", case["actor"]))
        if case["stage"] not in ("setup", "discovery", "approval", "cancelled"):
            require(case["approved"] == signature(case["plan"]), "Условия изменились после согласования")


def signature(plan):
    return hashlib.sha256(json.dumps(plan, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def identity(root):
    info = root.stat()
    return [info.st_dev, info.st_ino]


def read(root):
    key = workspace(root)
    path = safe_path(root, key)
    if not path.exists():
        return None
    data = json.loads(read_local(path, LIMIT), object_pairs_hook=unique_keys)
    validate(data, key)
    require(data["root_id"] == identity(root), "Изменилась рабочая копия")
    return data


@contextmanager
def edit(root, expected=None):
    key = workspace(root)
    path = safe_path(root, key)
    with update_state("agency", default=path, strict=True) as stored:
        if path.exists():
            require(read(root) == stored)
        data = deepcopy(stored) if stored else dict(schema=1, workspace=key, root_id=identity(root),
                                                   revision=0, cases=[], notes=[], promises=[])
        require(expected is None or expected == data["revision"], "Карточка обновлена. Перечитай состояние")
        yield data
        if data != stored:
            data["revision"] += 1
            validate(data, key)
            require(len(json.dumps(data)) <= LIMIT, "Журнал заполнен")
            stored.update(data)


def reply(case):
    if case["stage"] in REPLIES:
        return REPLIES[case["stage"]][0] + " " + case["code"]


def advance(case, stage):
    case.update(stage=stage, code=secrets.token_hex(3), updated=now())


def intake(data, actor):
    prior = data["cases"][-1] if data["cases"] else {}
    require(not prior or prior["stage"] in ("closed", "cancelled"))
    case = dict(actor=actor, previous=[], decisions=[], pending={}, completed={}, attempts=[], failures={},
                project=prior.get("project"), process=None, created=now())
    advance(case, "setup")
    data["cases"].append(case)
    return case


def withdrawal(item):
    if "thread" not in item:
        return "сними резерв " + item["request"][-8:]


def on_prompt(root, actor, raw, stamp):
    data = read(root)
    text = raw.strip().lower().rstrip(".!")
    if text in ("начни внедрение", "начни клиентское внедрение") and (
            not data or data["cases"][-1]["stage"] in ("closed", "cancelled")):
        with edit(root, data["revision"] if data else 0) as data:
            intake(data, actor)
    if not data:
        if re.match(r"^(?:начни|запусти|подготовь) (?:клиентское )?внедрение\b", raw.lower().strip()):
            return ("Для внедрения используй workflow-architect, business-analyst и agency.md. "
                    "Сначала уточни границы. Workflow session " + actor)
        return ""
    case = data["cases"][-1]
    if case["stage"] in ("closed", "cancelled"):
        return ""
    resume = text == "продолжи внедрение " + case["code"]
    if actor != case["actor"] and not resume:
        return "Есть активное внедрение. Сверь agency.md перед продолжением." if "внедрени" in text else ""
    cancel = text == "отмени внедрение " + case["code"]
    drop = [key for key, item in case["pending"].items() if text == withdrawal(item)]
    if resume or cancel or text == reply(case) or drop:
        with edit(root, data["revision"]) as data:
            case = data["cases"][-1]
            if resume:
                if case["actor"] != actor:
                    case["previous"].append(case["actor"])
                    case["actor"] = actor
                    advance(case, case["stage"])
            elif drop:
                require(len(drop) == 1)
                item = case["pending"].pop(drop[0])
                case["attempts"].append(dict(id=drop[0], request=item["request"], status="withdrawn", at=now()))
            elif cancel:
                require(not case.get("pending"), "Сначала сверь активные поручения")
                advance(case, "cancelled")
            else:
                stage = case["stage"]
                if stage == "approval":
                    case["approved"] = signature(case["plan"])
                    case["origin"] = stamp(root)
                if stage == "ready" and case["technical"]["version"] != stamp(root):
                    case.pop("technical")
                    advance(case, "build")
                    return "Версия изменилась. Перепроверь техническую готовность до пилота."
                case["decisions"].append(dict(step=stage, at=now(), revision=data["revision"]))
                advance(case, REPLIES[stage][1])
    follow = " Сначала сверь незавершённые попытки с T3." if case["pending"] else ""
    if case["stage"] == "build" and case["failures"]:
        follow += " До повторной выдачи разбери причины сбоев."
    return ("Внедрение " + case["stage"] + ". Следующий шаг " + ACTIONS[case["stage"]]
            + ". Сверь tools/agency.py status и agency.md. Без автоматического выпуска и отправки. "
            + "Workflow session " + actor + follow)


def waiting(root, actor):
    data = read(root)
    if not data:
        return False
    case = data["cases"][-1]
    if case["stage"] in ("closed", "cancelled"):
        return False
    if case["actor"] != actor:
        return actor in case["previous"]
    return case["stage"] != "build"
