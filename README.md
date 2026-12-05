# Vibecode Harness

Минималистичный личный харнесс для **Google Antigravity** (10 непересекающихся скиллов + субагент-маршрутизатор `workflow-architect` + 3 нативных хука).

```text
plugins/vibecode-harness/
├── plugin.json                        # Манифест плагина (подключён глобально)
├── rules/AGENTS.md                    # Короткие правила под фронтир-модели + лимит # LESSONS
├── agents/
│   └── workflow_architect.md          # Read-only субагент оценки сложности и подбора инструментов
├── hooks.json                         # Нативные хуки Antigravity
├── hooks/
│   ├── safety-guard.py                # PreToolUse защита опасных shell-команд
│   ├── session-guard.py               # PreInvocation напоминание о session-handoff при длинной сессии
│   └── verify-on-stop.py              # Zero-config автопроверка + анти-testwashing при завершении хода
└── skills/
    ├── bootstrap-agents-md/           # Сборка/сжатие проектного AGENTS.md (30–60 строк)
    ├── spec-interview/                # Интервью до кода → SPEC.md
    ├── frontend-design/               # DESIGN.md, токены, анти-AI-slop, UX-аудит
    ├── react-nextjs-best-practices/   # Производительность и архитектура React / Next.js
    ├── plan-tdd/                      # Атомарный PLAN.md + Red → Green → Refactor
    ├── systematic-debug/              # Поиск первопричины бага + регрессионный тест
    ├── verify-ui/                     # Живая проверка UI в браузере (консоль, сеть, desktop/mobile)
    ├── diff-review/                   # Скептическое ревью git diff против SPEC.md
    ├── session-handoff/               # Сброс состояния длинной сессии в HANDOFF.md
    └── skill-creator/                 # Создание новых доменных скиллов без skill shadowing
docs/
└── code-workflow.md                   # Полный гайд: 6 этапов, оркестрирование, команды и Git
scripts/
└── test-hooks.sh                      # Автотесты хуков
```

---

## Шпаргалки Workflow

* **Вкладка-Диспетчер (`workflow-architect`):** открой отдельный закреплённый чат и напиши `«Прогони через workflow-architect: <сырая идея или задача>»` — субагент на фронтир-модели оценит сложность, подберёт инструменты (включая `catalog/skills/`) и выдаст **улучшенный промпт**, готовый к копированию в чистый рабочий чат.
* **Код, оркестрирование (EGM), `/`‑команды и Git:** [docs/code-workflow.md](./docs/code-workflow.md)
* **UI/UX-дизайн (референсы, `DESIGN.md`, `21st.dev`, полировка):** [ui-workflow.md](./plugins/vibecode-harness/skills/frontend-design/references/ui-workflow.md) + [craft-motion-stress.md](./plugins/vibecode-harness/skills/frontend-design/references/craft-motion-stress.md)

---

## Workflow разработки (с UI/UX-этапом)

```text
0. Constitution (1 раз)  → bootstrap-agents-md → AGENTS.md (30–60 строк)
1. Research              → Evidence-First + Context7 → RESEARCH.md
2. Specify & Clarify     → spec-interview / /grill-me → SPEC.md (+ EGM Goldfish review)
2.5. Design Contract     → frontend-design → DESIGN.md (токены, типографика, анти-slop)
3. Plan & Slice          → /plan + plan-tdd → PLAN.md (задачи по 1–3 файла)
4. Implement + Checks    → plan-tdd + react-nextjs-best-practices + safety-guard + verify-on-stop
5. Independent Review    → verify-ui + diff-review (свежий взгляд) → Merge
6. Handoff & Lessons     → session-handoff (HANDOFF.md) + ≤10 строк в # LESSONS
```

---

## Глобальные правила (`rules/AGENTS.md`)

1. **Surface Assumptions** — не додумывать молча; останавливаться и спрашивать при двусмысленности.
2. **Research Before Deciding (Evidence-First)** — перед нетривиальными решениями проверять актуальную документацию, исследования и практики топ-инженеров, а не отвечать «по памяти».
3. **Simplicity First** — никаких спекулятивных абстракций и лишних слоёв.
4. **Surgical Diffs** — трогать только строки, нужные для задачи.
5. **Goal-Driven Verification** — переводить задачи в проверяемые критерии и всегда запускать команды неинтерактивно (`CI=true`, `--run`).
6. **Trust Boundaries** — обязательное подтверждение перед деструктивными миграциями, `push --force`, изменениями auth/платежей/секретов и деплоем.
7. **Compounding Lessons (`# LESSONS`)** — максимум **10 строк**; всё, что можно автоматизировать линтером, тестом, хуком или вынести в `SKILL.md`, переносится туда и удаляется из списка.

---

## Хуки

* **`safety-guard.py` (`PreToolUse`)** — блокирует опасные команды (`rm -rf /`, `mkfs`, `dd of=/dev/`, утечку `.env`) и просит подтверждение (`force_ask`) для `git push --force`, `git reset --hard`, `DROP/TRUNCATE TABLE`, `prisma migrate reset`, `publish`.
* **`session-guard.py` (`PreInvocation`)** — срабатывает **1 раз за сессию**, если `initialNumSteps >= 70` или размер транскрипта `>= 300 KB`, и подсказывает сделать `session-handoff` (`HANDOFF.md`) или `/compact`. Пороги задаются через `VIBECODE_HANDOFF_MIN_STEPS`, `VIBECODE_HANDOFF_MIN_BYTES`, отключение — `VIBECODE_SESSION_GUARD=0`.
* **`verify-on-stop.py` (`Stop`)** — проверяет добавленные строки diff на `@ts-ignore`, `@ts-expect-error`, `eslint-disable`, `.skip(`, `.only(` (исключение: `// vibecode-allow: <причина>` или `VIBECODE_ALLOW_SUPPRESSIONS=1`), затем запускает `./scripts/verify.sh` или `verify`/`typecheck`/`check` из `package.json` (`VIBECODE_VERIFY_ON_STOP=0` для отключения).

---

## Проверка хуков

```bash
./scripts/test-hooks.sh
```
