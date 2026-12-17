"""Read-only workflow suggestions. Never copy a prompt or authorize a tool call."""

import hashlib
import json
import re
import unicodedata
from pathlib import Path

# Milestones are observable actions. A skill may cover several of them.
ROUTES = {
    "discuss": ("discuss",),
    "plan": ("scope", "plan"),
    "review": ("scope", "review"),
    "handoff": ("scope", "handoff"),
    "bootstrap": ("scope", "instructions"),
    "new-ui": ("requirements", "options", "choice", "prototype", "prototype-ui", "reference",
               "implement"),
    "ui-edit": ("reuse", "edit"),
    "docs-edit": ("edit",),
    "fix": ("reproduce", "fix", "regression"),
    "feature": ("requirements", "plan", "test", "implement"),
}
READ_ONLY = {"discuss", "plan", "review", "handoff"}
UI = {"new-ui", "ui-edit"}
SKILL = {
    "discuss": "workflow-architect", "scope": "workflow-architect",
    "instructions": "bootstrap-agents-md", "handoff": "session-handoff",
    "requirements": "spec-interview", "options": "frontend-design",
    "prototype": "plan-tdd", "prototype-ui": "verify-ui", "ui-check": "verify-ui",
    "test": "plan-tdd", "implement": "plan-tdd",
    "reproduce": "systematic-debug", "spec-read": "diff-review", "spec-review": "diff-review",
    "review": "diff-review",
}


def disjoint(root, files, parts):
    """Only propose separate named files. Semantic independence still needs review."""
    seen = set()
    scope = set(files)
    if len(parts) < 2:
        return False
    for group in parts:
        if not group:
            return False
        for name in group:
            rel = Path(name)
            if (name not in scope or not rel.parts or rel.is_absolute() or ".." in rel.parts
                    or rel.as_posix() != name or "\\" in name or ":" in name or ".git" in rel.parts):
                return False
            path = root / rel
            key = unicodedata.normalize("NFC", name).casefold()
            try:
                if (path.resolve() != path or (path.exists()
                        and (not path.is_file() or path.stat().st_nlink != 1))):
                    return False
            except (OSError, RuntimeError):
                return False
            if any(key == old or key.startswith(old + "/") or old.startswith(key + "/") for old in seen):
                return False
            seen.add(key)
    return True


def plan(intent, *, ui=False, high=False, root=None, files=(), parts=()):
    """Intent supplements path-based risk. Only the host can delegate."""
    steps = list(ROUTES[intent])
    edits = intent not in READ_ONLY
    if edits:
        if high:
            first_edit = next(i for i, step in enumerate(steps)
                              if step in {"prototype", "edit", "fix", "test", "instructions"})
            steps[first_edit:first_edit] = ["spec-read", "spec-review"]
        steps.append("checks")
        if ui or intent in UI:
            steps.append("ui-check")
        steps.append("review")
        if high:
            steps.append("independent")
    # Planning a feature starts plan-tdd before draft review. A request for advice stays read-only.
    by_step = {**SKILL, "plan": "plan-tdd"} if intent == "feature" else SKILL
    skills = list(dict.fromkeys(by_step[s] for s in steps if s in by_step))
    candidate = (intent in {"feature", "new-ui"} and not high and parts
                 and disjoint(root, files, parts))
    reviewer = "independent" if high else "self"
    team = dict(owner="lead", reviewer=reviewer if edits or intent == "review" else "not-required",
                parallel="candidate" if candidate else "single",
                requires=["assigned-task", "agreed-contracts", "first-working-slice",
                          "independent-work", "lead-integration-and-checks"])
    if candidate:
        team["parts"] = parts
    return dict(intent=intent, edits=edits, steps=steps, skills=skills, delegated=False, team=team)


def summary(route):
    return " → ".join(route["steps"]) + ". Skills: " + ", ".join(route["skills"])


def selection(skills, required, allowed):
    """Compare first uses. Repeated actions belong in the observations list."""
    if not isinstance(skills, list) or not all(isinstance(s, str) for s in skills):
        raise ValueError("Expected an ordered skill list")
    return set(required) <= set(skills) and skills == [s for s in allowed if s in skills]


def observation_gap(expected, events, folder):
    """Check a trusted observer's ordered milestones. Never grant approval from this report."""
    if not isinstance(events, list):
        raise ValueError("Expected an observation list")
    seen = set()
    for i, step in enumerate(expected):
        if i >= len(events):
            return "Нет наблюдения для " + step
        event = events[i]
        if not isinstance(event, dict) or event.get("step") != step:
            return f"Шаг {i + 1} должен быть {step}"
        name = event.get("file")
        if (not folder or not isinstance(name, str)
                or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,119}", name)):
            return "Нет локального материала для " + step
        path = folder / name
        try:
            if path.resolve() != path or not path.is_file() or path.stat().st_nlink != 1:
                return "Проверь файл для " + step
            with path.open("rb") as stream:
                data = stream.read(1024 * 1024 + 1)
        except (OSError, RuntimeError):
            return "Файл недоступен для " + step
        digest = hashlib.sha256(data).hexdigest()
        if (not data.strip() or len(data) > 1024 * 1024 or event.get("sha256") != digest
                or digest in seen):
            return "Изменён, пуст или повторён материал для " + step
        seen.add(digest)
    if len(events) != len(expected):
        return "Лишний шаг после " + expected[-1]
    return None


def inspect_record(root, filename, route, target):
    """A read-only supplement to the review brief, separate from stage 6 receipts."""
    from scenarios import read_local, unique_keys

    path = Path(filename).absolute()
    if path.is_relative_to(root):
        raise ValueError("Keep observations outside the project")
    try:
        raw = json.loads(read_local(path, 65536), object_pairs_hook=unique_keys)
    except RuntimeError as exc:
        raise ValueError("Invalid observations file") from exc
    if (not isinstance(raw, dict) or raw.get("target") != target
            or raw.get("intent") != route["intent"]):
        raise ValueError("Observation target or intent changed")
    gap = observation_gap(route["steps"], raw.get("observations", []), path.parent)
    expected = route["skills"]
    # Interview only for unresolved decisions. The requirements milestone still applies.
    required = [s for s in expected if s != "spec-interview"]
    allowed = expected if "workflow-architect" in expected else ["workflow-architect", *expected]
    routed = selection(raw.get("skills"), required, allowed)
    return dict(routed=routed, documented=gap is None, gap=gap)


SURFACE = (
    r"(?:сайт(?:-визитк[ау])?|веб[- ]?сайт|страниц[ау]|лендинг|экран|интерфейс|"
    r"(?:telegram |телеграм )?(?:mini[- ]?app|мини[- ]?(?:апп|приложение))|"
    r"web[- ]?site|site|landing page|page|screen|interface|dashboard|ui)"
)
VISUAL = re.compile(
    rf"\b(?:{SURFACE}|сайт\w*|ux|button|cart|title|heading|layout|меню|menu|"
    r"экран\w*|интерфейс\w*|корзин\w*|страниц\w*|кноп\w*|заголов\w*|"
    r"лендинг\w*|форм[аыуе]|сообщени\w*|надпис\w*|дизайн\w*|редизайн\w*|redesign|в[её]рстк\w*)\b"
)
RISK = re.compile(
    r"\b(?:скид\w*|промокод\w*|цен[аыуе]|плат[её]ж\w*|оплат\w*|парол\w*|доступ(?!ност[ьи])\w*|"
    r"авторизаци\w*|миграци\w*|прав[ао]|ху[кч]\w*|discount|price|coupon|payment|auth|"
    r"permissions?|credentials?|billing|migration|hooks?)\b"
)
DISCUSSION = re.compile(
    r"\b(?:обсуд\w*|поговорим|давай подумаем|объясни|расскажи|что думаешь|как лучше|как бы (?:ты|вы)|"
    r"без (?:изменений|правок|кода)|только (?:чтение|идея|анализ|обсуждение)|"
    r"не (?:надо|нужно|требуется|делай|пиши|меняй|исправляй|реализуй|создавай|трогай|вноси)\b|"
    r"не (?:начинай|приступай|запускай|сейчас|делать|начинать|трогать)|отмени|отложи|"
    r"discuss|explain|brainstorm|read[- ]only|no (?:changes|edits|code)|do not|don't|not yet)\b"
)
SYMPTOM = re.compile(r"^(?:неправильно|неверно|некорректно|не работает|пропадает|обрезается)\b")
QUOTED = re.compile(
    r'^\s*>[^\n]*|«[^»]*»|„[^“”]*[“”]|“[^”]*”|"[^"]*"|‘[^’]*’|'
    r"(?<!\w)'[^']*'(?!\w)|\x60[^\x60]*\x60", re.MULTILINE
)
PREFIX = r"(?:(?:давай|пожалуйста|please)[, ]+)?"
FIX = r"(?:исправь|почини|устрани|пофикси|fix|debug)"
CREATE = r"(?:сделай|создай|добавь|реализуй|спроектируй|разработай|build|create|design|add|implement|make)"
CHANGE = rf"(?:{CREATE}|обнови|поменяй|измени|замени|переименуй|redesign|change|update|rename|replace)"
# Look at the requested object before interpreting words in its description.
# A page with a button and a button on a page have different workflows.
CREATE_SURFACE = re.compile(
    PREFIX + CREATE + r" (?:(?:мне|нам|me|us) )?"
    r"(?:(?:a|an|the|new|booking|mobile|web|responsive|новый|новую|новое|мобильн(?:ый|ую|ое)|"
    r"адаптивн(?:ый|ую|ое)|отдельн(?:ый|ую|ое)|главную|тестов(?:ый|ую|ое)) ){0,4}"
    + SURFACE + r"\b(?! (?:быстрее|удобнее|ярче|красивее|адаптивн\w*|доступн\w*|faster|accessible|responsive)\b)"
)
LOCAL_CHANGE = re.compile(
    PREFIX + CHANGE + r" (?:(?:a|an|the|new|нов\w+) ){0,2}"
    r"(?:кнопк\w*|цвет\w*|опечатк\w*|заголов\w*|текст\w*|отступ\w*|надпис\w*|"
    r"button|color|heading|title|typo|label)\b"
)
DOC = r"(?:инструкции(?: по запуску(?: проекта)?)?|документации|readme(?:\.md)?)"
TYPO = r"(?:исправь|поправь) (?:только )?опечатк[уи]"
DOC_TYPO = re.compile(PREFIX + rf"(?:{TYPO} в {DOC}|в {DOC} {TYPO}|"
                     r"fix (?:a |the )?typos? in (?:the )?(?:readme(?:\.md)?|docs))[.!]?")
MORE_SCREENS = re.compile(
    PREFIX + CREATE + r" (?:(?:два|две|три|[2-9]|несколько|two|three|multiple) "
    r"(?:экрана?|экранов|страниц[ы]?|screens|pages)|"
    rf"(?:(?:нов\w+|the|a|new) )?(?:{SURFACE}|каталог|список|catalog|list)"
    r"(?: [\w-]+){0,5} (?:и (?:новую |новый )?(?:страницу|экран)|"
    r"and (?:(?:a|the|new) ){0,2}(?:page|screen)))\b"
)


def multiple_screens(data):
    return bool(MORE_SCREENS.match(" ".join(QUOTED.sub(" ", prompt_text(data)).lower().split())))


def continues_design(data):
    """Only an explicit reference to the same scope can reuse the selected design."""
    text = " ".join(prompt_text(data).lower().split())
    return bool(not QUOTED.search(text) and not RISK.search(text) and infer(text) == "new-ui"
                and len(re.findall(rf"\b(?:{CHANGE}|{FIX})\b", text)) == 1
                and not re.search(r"[.!?;:]\s|\b(?:не|но|друг\w*|отдельн\w*|нов\w* задач\w*|"
                                  r"not|but|different|another|separate|new task)\b", text)
                and re.search(r"\b(?:из этой же задачи|в рамках (?:этой|текущей) задачи|"
                              r"из текущей задачи|(?:in|from) (?:this|the same) task)\b", text)
                and re.search(r"\b(?:по утвержд[её]нному эталону|using the approved reference)\b", text))


def infer(text):
    """Conservative hints for common standalone tasks. Ambiguous turns need conversation context."""
    if re.fullmatch(r"(?:(?:пока )?не (?:начинай|приступай|запускай)(?: пока)?|not yet)[ .!…]*", text):
        return None
    if DISCUSSION.search(text) or re.match(r"(?:как|почему|зачем|how|why)\b", text):
        return "discuss"
    if re.search(r"\b(?:подбери процесс|(?:составь|создай|сделай|напиши) план|спланируй|plan)\b", text):
        return "plan"
    if re.match(r"(?:передай (?:задачу|контекст)|сохрани контекст|продолжи задачу|"
                r"session-handoff|handoff|resume)\b", text):
        return "handoff"
    if re.match(r"(?:проверь|оцени|сделай ревью|review|audit)\b", text):
        return "review"
    if "?" in text or re.search(r"\b(?:нет|пример|например|never)\b", text):
        return None
    if DOC_TYPO.fullmatch(text):
        return "docs-edit"
    if re.match(PREFIX + r"(?:обеспечь|восстанови) .+ при (?:сбое|ошибке|отказе)\b", text):
        return "fix"
    visual = VISUAL.search(text)
    if re.fullmatch(PREFIX + f"(?:{FIX}|{CHANGE})" + r"[\s.,!…:;-]*", text):
        return None
    if re.search(r"(?:^|[.!] )" + PREFIX + FIX + r"\b", text):
        if visual and not RISK.search(text) and re.search(
            r"\b(?:заголов\w*|надпис\w*|текст\w*|отступ\w*|опечат\w*|title|heading|typo)\b", text
        ) and not re.search(r"ошиб|обрез|пропад|слома|исчез|\bне\b|bug|broken|truncat", text):
            return "ui-edit"
        return "fix"
    if not re.match(PREFIX + CHANGE + r"\b", text):
        return None
    if "agents.md" in text:
        return "bootstrap"
    if re.search(r"\b(?:редизайн\w*|redesign)\b", text):
        return "new-ui"
    if CREATE_SURFACE.match(text) or MORE_SCREENS.match(text):
        return "new-ui"
    if LOCAL_CHANGE.match(text):
        return "ui-edit"
    if re.match(PREFIX + CHANGE + r" (?:(?:a|an|the|new|нов\w+) ){0,2}"
                r"(?:api|тест\w*|tests?|аналитику|analytics)\b", text):
        return "feature"
    if re.match(PREFIX + r"добавь (?:в|на) .+ аналитику\b", text):
        return "feature"
    # When the first UI term is the destination of another change, "new" can describe either.
    if visual and re.match(PREFIX + CHANGE + r" .+ (?:для|на|в|к|for|on|to|in) ", text[:visual.start()]):
        return "feature"
    if visual and re.search(r"\b(?:заголов\w*|надпис\w*|текст\w*|отступ\w*|опечат\w*|"
                            r"цвет\w*|title|heading|typo|label)\b", text) and not re.search(
                                r"нов\w* (?:экран|страниц|интерфейс)|new (?:page|screen)", text):
        return "ui-edit"
    if visual and re.search(r"\b(?:нов\w*|спроектируй|создай|new|design|create)\b", text):
        return "new-ui"
    return "feature"


def prompt_text(data):
    codex = data.get("hook_event_name") == "UserPromptSubmit"
    if not codex and data.get("hookEventName") != "PreInvocation":
        return ""
    fields = ("prompt",) if codex else ("lastUserInput", "userMessage", "userPrompt", "prompt", "userInput")
    text = next((data[k] for k in fields if isinstance(data.get(k), str) and data[k].strip()), "")
    if not text or len(text) > 4000:
        return ""
    return text


def request(data):
    text = prompt_text(data)
    # Quoted commands, code examples and literal UI copy are not the requested action.
    text = " ".join(QUOTED.sub(" ", text).lower().split())
    # A payment label can be mentioned without changing the calculation or flow.
    if re.fullmatch(PREFIX + r"(?:исправь|поправь) (?:только )?опечатку в (?:заголовке|надписи|тексте)"
                    r"(?: (?:экрана|страницы|кнопки))? (?:оплаты|платежа|авторизации)[.!]?", text):
        return "ui-edit", False, True, False
    intent = infer(text)
    diagnosis = not intent and SYMPTOM.match(text) and "?" not in text
    if diagnosis:
        intent = "fix"
    return intent, bool(RISK.search(text)), bool(VISUAL.search(text)), bool(diagnosis)


def suggest(data):
    intent, high, ui, diagnosis = request(data)
    if not intent:
        return ""
    scope = ("Follow AGENTS.md and the owner's instructions for subagents. "
             "This hint grants no permissions for delegation or external actions.")
    if intent == "new-ui" and continues_design(data):
        return ("Сверь карточку, согласованный объём и утверждённый эталон. "
                "Если это другая задача, начни с выбора трёх композиций. " + scope)
    flags = (" --high-risk" if high else "") + (" --ui-impact" if ui and intent in {"feature", "fix"} else "")
    route = plan(intent, ui=ui, high=high)
    message = (
        "Vibecode suggestion only. Check actual user intent, scope and project rules. "
        f"verification.py --plan --intent {intent}{flags}. " + summary(route) + ". "
    )
    if intent == "new-ui":
        message += "Show three compositions. Wait for the owner's choice before code and approval of one working screen before expansion. "
    if diagnosis:
        message += "Symptom only. Diagnose read-only. Wait for an explicit fix request before changes. "
    if intent in READ_ONLY or diagnosis:
        message += "No project edits. "
    return message + scope
