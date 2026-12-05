# Vibecode Harness

Минималистичный личный харнесс для **Google Antigravity**, очищенный от лишних шаблонов и обёрток.

```text
plugins/vibecode-harness/
├── plugin.json                  # Манифест плагина (подключён глобально)
├── rules/AGENTS.md              # Короткие правила под фронтир-модели
├── hooks.json                   # Нативные хуки Antigravity
├── hooks/
│   ├── safety-guard.py          # PreToolUse защита опасных shell-команд
│   └── verify-on-stop.py        # Zero-config автопроверка + анти-testwashing при завершении хода
└── skills/
    ├── bootstrap-agents-md/     # Сборка/сжатие проектного AGENTS.md (30–60 строк)
    ├── spec-interview/          # Интервью до кода → SPEC.md
    ├── plan-tdd/                # Атомарный PLAN.md + Red → Green → Refactor
    ├── systematic-debug/        # Поиск первопричины бага + регрессионный тест
    ├── diff-review/             # Скептическое ревью git diff против SPEC.md
    ├── verify-ui/               # Живая проверка UI в браузере (консоль, сеть, desktop/mobile)
    └── session-handoff/         # Сброс состояния длинной сессии в HANDOFF.md
scripts/
└── test-hooks.sh                # Автотесты хуков
```

---

## Глобальные правила (`rules/AGENTS.md`)

Заточены только под реальные сбои современных фронтир-моделей (по подходам Карпатого, Бориса Черны, Штайнбергера и исследованию ETH Zurich):
1. **Surface Assumptions** — не додумывать молча; останавливаться и спрашивать при двусмысленности.
2. **Research Before Deciding (Evidence-First)** — перед нетривиальными решениями проверять актуальную документацию, исследования и практики топ-инженеров, а не отвечать «по памяти».
3. **Simplicity First** — никаких спекулятивных абстракций и лишних слоёв.
4. **Surgical Diffs** — трогать только строки, нужные для задачи.
5. **Goal-Driven Verification** — переводить задачи в проверяемые критерии и всегда запускать команды неинтерактивно (`CI=true`, `--run`).
6. **Trust Boundaries** — обязательное подтверждение перед деструктивными миграциями, `push --force`, изменениями auth/платежей/секретов и деплоем.
7. **Compounding Lessons (`# LESSONS`)** — записывать повторяющиеся ошибки проекта по одной строчке в секцию `# LESSONS` проектного `AGENTS.md`.

---

## Как работает в новых проектах

Ничего копировать руками не нужно:
1. **Zero-config автопроверка и анти-testwashing:** при изменениях в git-репо хук `verify-on-stop.py`:
   * сначала проверяет добавленные строки (`+`) в diff JS/TS-файлов на `@ts-ignore`, `@ts-expect-error`, `eslint-disable`, `.skip(` и `.only(` (если реально нужно исключение — добавь комментарий `// vibecode-allow: <причина>`, либо временно выключи через `VIBECODE_ALLOW_SUPPRESSIONS=1`);
   * затем запускает `./scripts/verify.sh`, а если его нет — автоматически подхватывает `verify` / `typecheck` / `check` из `package.json` (определяя `pnpm` / `yarn` / `bun` / `npm` по локфайлу, с `CI=true` и защитой от зацикливания; временно отключается через `VIBECODE_VERIFY_ON_STOP=0`).
2. **Локальный `AGENTS.md` по запросу:** открой проект в Antigravity и попроси *«настрой AGENTS.md для этого проекта»* — скилл `bootstrap-agents-md` вытянет только невыводимые команды и скрытые ограничения в 30–60 строк.

---

## Проверка хуков

```bash
./scripts/test-hooks.sh
```
