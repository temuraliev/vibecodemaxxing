"""Prepare bounded, separate T3 briefs from a curated plan. No delivery or storage."""

import argparse
import json
import re
import sys

CLIENTS = {"codex": "$", "antigravity": "/", "claude": "/vibecode-harness:"}


def profile(agent, label, skill, focus, editable=False, dialogue="architect"):
    return dict(agent=agent, label=label, skill=skill, focus=focus, editable=editable, dialogue=dialogue)


def search_profile(label, skill, focus):
    return profile("seo_geo", label, skill, focus, dialogue="owner")


ROLES = {
    "business": profile("workflow-architect", "Бизнес-анализ", "business-analyst", "Разбери одну операцию, исходный замер, варианты и критерий пилота."),
    "product": profile("workflow-architect", "Продукт", "spec-interview", "Уточни сценарий, границы и критерии приёмки."),
    "design": profile("ui_ux_designer", "Дизайн", "frontend-design", "Сохрани решения владельца. Для нового UI дождись выбора композиции до кода и одобрения эталона до остальных экранов.", True, "owner"),
    "engineering": profile("software_engineer", "Разработка", "plan-tdd", "Проследи действие до результата. Проверь основной сценарий и отказ.", True),
    "react": profile("software_engineer", "React и Next.js", "react-nextjs-best-practices", "Проверь границы компонентов, состояние и загрузку данных. Для реализации примени также plan-tdd.", True),
    "debug": profile("software_engineer", "Диагностика", "systematic-debug", "Воспроизведи сбой и проверь причину до исправления.", True),
    "architecture": profile("software_engineer", "Архитектура", "diff-review", "Проследи одно действие через модули, хранилище и обработку сбоя."),
    "qa": profile("qa_engineer", "Проверка сценария", "diff-review", "Сверь сценарий сотрудника, повтор, частичный отказ и состояние данных с критериями приёмки. Отметь непроверенное."),
    "ops": profile("qa_engineer", "Эксплуатация", "diff-review", "Проверь готовность к пилоту, наблюдаемые сбои, ручной режим, восстановление и ответственного. Без выпуска."),
    "review": profile("qa_engineer", "Ревью", "diff-review", "Проверь весь объём изменений, риски и пропуски в доказательствах."),
    "ui": profile("qa_engineer", "Приёмка UI", "verify-ui", "Сверь поведение с эталоном. Отделяй наблюдения от предположений."),
    "search": search_profile("SEO и GEO", "search-specialist", "Дай единый приоритет по фактам, видимости и обращениям."),
    "page": search_profile("SEO страницы", "on-page-seo", "Проверь заголовки, содержание и путь по сайту до действия."),
    "backlinks": search_profile("Обратные ссылки", "backlink-audit", "Сверь источники, целевые страницы и потерянные переходы."),
    "maps": search_profile("Карты", "local-seo", "Сверь доступные сведения о точке и карточки по источникам."),
    "geo": search_profile("Видимость в ответах ИИ", "geo-visibility", "Проверь упоминания, цитаты и достоверность ответов."),
    "analytics": search_profile("Аналитика поиска", "search-analytics", "Проследи путь от источника до обращения и укажи пропуски."),
    "bootstrap": profile("software_engineer", "Правила проекта", "bootstrap-agents-md", "Проверь команды и исключения проекта.", True),
    "skills": profile("software_engineer", "Скилы", "skill-creator", "Определи условия применения и проверь примеры с контрольным случаем.", True),
}


def require(condition, reason="проверь состав и типы полей"):
    if not condition:
        raise ValueError(reason)


def line(value):
    require(isinstance(value, str) and value.strip() and value.isprintable())
    require(".vibe-private" not in value.casefold(), "нельзя передавать личную память")
    return value.strip()


def engagement_holds(plan):
    """Keep local evidence references out of briefs. The architect verifies their content."""
    if "engagement" not in plan and not any(
        isinstance(step, dict) and step.get("role") == "business" for step in plan["steps"]
    ):
        return {}
    evidence = plan.get("engagement", {})
    require(isinstance(evidence, dict) and evidence.keys() <= {
        "scope_ref", "measure_ref", "new_ui", "choice_ref", "reference_ref"
    })
    for key, value in evidence.items():
        if key == "new_ui":
            require(isinstance(value, bool))
        else:
            line(value)
    if "choice_ref" in evidence or "reference_ref" in evidence:
        require(evidence.get("new_ui") is True)
    require("reference_ref" not in evidence or "choice_ref" in evidence)

    for field, reason in (
        ("scope_ref", "Нужны согласованные границы пилота"),
        ("measure_ref", "Нужен исходный замер или план измерения"),
        ("new_ui", "Уточни, нужен ли новый экран"),
    ):
        if field not in evidence:
            return {"edit": reason}
    if evidence["new_ui"]:
        if "choice_ref" not in evidence:
            return {"edit": "Ждём выбора композиции владельцем"}
        if "reference_ref" not in evidence:
            return {"implementation": "Ждём утверждения проверенного экрана владельцем"}
    return {}


def brief(plan, step, client):
    role = ROLES[step["role"]]
    access = step.get("access", "read")
    require(access == "read" or (access == "edit" and role["editable"]), "недопустимый режим работы")
    inputs = step.get("inputs", [])
    require(isinstance(inputs, list))
    dialogue = step.get("dialogue", role["dialogue"])
    require(dialogue in ("architect", "owner"))
    require(client in CLIENTS, "неизвестный клиент")
    skill = CLIENTS[client] + role["skill"]
    title = f'{line(plan["topic"])} · {role["label"]}'
    # Only the trusted catalog can select the recipient. The skill creator in Codex is a system skill.
    agent = role["agent"]
    filename = agent.replace("-", "_")
    if client == "claude":
        agent = "vibecode-harness:" + agent
    anchor = "plan-tdd" if role["skill"] == "skill-creator" else role["skill"]
    message = "\n".join([
        f'{line(plan["project"])} · {title}. Цель — {line(plan["goal"])}',
        f"В этом чате ты {agent}. Прочитай agents/{filename}.md от физического корня плагина "
        f"скила {anchor}. Выполни только этот этап сам. Если профиль недоступен, сообщи об этом.",
        f'{skill} · {role["focus"]}',
        f'Задание — {line(step["task"])}',
        *("Материал — " + line(item) for item in inputs),
        f'Приёмка — {line(step["accept"])}',
        "Только чтение. Ничего не меняй." if access == "read" else
        "Правки только в согласованных границах. До правок проверь исходную ревизию и обязательные этапы.",
        "Следуй инструкциям проекта. При отсутствии скила сообщи об этом.",
        "Веди этот этап напрямую с владельцем." if dialogue == "owner" else
        "Оставь вывод для архитектора здесь. Выдели решения владельца с последствиями и рекомендацией.",
        "Без запуска других чатов и агентов, внешних действий, публикаций и изменения доступов.",
        "В конце кратко укажи результат, доказательство или путь, открытый вопрос и следующий шаг.",
    ])
    require(len(title) <= 100 and len(message) <= 1800, "сократи задание, оставь ссылки на материалы")
    return dict(id=step["id"], agent=agent, title=title, access=access, dialogue=dialogue, message=message)


def prepare(plan, client):
    require(isinstance(plan, dict) and plan.keys() - {"engagement"} == {"project", "topic", "goal", "steps"})
    steps = plan["steps"]
    require(isinstance(steps, list) and steps)
    holds = engagement_holds(plan)
    states, candidates, waiting = {}, [], {}
    busy_roles = set()
    writing = False
    prototype_listed = False
    for step in steps:
        required = {"id", "role", "task", "accept"}
        allowed = required | {"access", "inputs", "after", "hold", "state", "ref", "dialogue"}
        require(isinstance(step, dict) and required <= step.keys() <= allowed)
        key = step["id"]
        require(isinstance(key, str) and re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,47}", key) and key not in states,
                "нужен уникальный идентификатор шага")
        require(isinstance(step["role"], str) and step["role"] in ROLES, "неизвестная роль")
        item = brief(plan, step, client)
        state = step.get("state", "todo")
        require(state in ("todo", "active", "done"))
        require(state != "todo" or "ref" not in step, "сверь статус уже переданного этапа")
        after = step.get("after", [])
        require(isinstance(after, list) and all(isinstance(k, str) and k in states for k in after),
                "укажи зависимости в порядке выполнения")
        pending = [k for k in after if states[k] != "done"]
        blocked = None
        if item["access"] == "edit":
            blocked = holds.get("edit")
            if step["role"] == "design" and not prototype_listed:
                prototype_listed = True
            else:
                blocked = blocked or holds.get("implementation")
        states[key] = state
        if state != "todo":
            require(not pending and not blocked and "hold" not in step and line(step.get("ref")),
                    "проверь зависимости и ссылку на результат или чат")
            if state == "active":
                busy_roles.add(step["role"])
                if item["access"] == "edit":
                    require(not writing, "несколько исполнителей меняют одну рабочую копию")
                    writing = True
        elif "hold" in step:
            waiting[key] = line(step["hold"])
        elif pending:
            waiting[key] = "Ждём " + ", ".join(pending)
        elif blocked:
            waiting[key] = blocked
        else:
            candidates.append((step["role"], item))

    ready = []
    for role, item in candidates:
        if role in busy_roles:
            waiting[item["id"]] = "У специалиста уже есть задание по этой теме"
            continue
        if item["access"] == "edit":
            if writing:
                waiting[item["id"]] = "Рабочую копию меняет другой исполнитель"
                continue
            writing = True
        busy_roles.add(role)
        ready.append(item)
    return dict(ready=ready, waiting=waiting)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--list", action="store_true")
    mode.add_argument("--client", choices=CLIENTS)
    args = parser.parse_args()
    try:
        output = ROLES if args.list else prepare(json.load(sys.stdin), args.client)
        if not args.list:
            output.update(preview_only=True, authorizes_actions=False)
    except (json.JSONDecodeError, UnicodeError, RecursionError):
        parser.error("ожидается план в формате JSON")
    except ValueError as error:
        parser.error(str(error))
    print(json.dumps(output, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
