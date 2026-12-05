# Vibecode Harness

Личный инженерный харнесс для **Google Antigravity** по схеме **80 / 20**:
- **80% — глобальный плагин (`plugins/vibecode-harness`)**, подключённый в `~/.gemini/config/plugins/vibecode-harness` и активный во всех проектах.
- **20% — лёгкий проектный адаптер (`templates/ts-js`)**, который за секунду ставится в любой TypeScript/JavaScript репозиторий (Node.js, Next.js, React).

---

## Что внутри

### 1. Глобальный плагин (`plugins/vibecode-harness/`)
- **Правила (`rules/AGENTS.md`)** — базовый контракт работы: решения до кода, обязательная верификация, минимальные root-cause правки и границы доверия.
- **4 боевых скилла (`skills/*/SKILL.md`):**
  - `spec-interview` — интервью (3–6 точных вопросов) и фиксация `SPEC.md` до написания кода.
  - `plan-tdd` — декомпозиция `SPEC.md` в `PLAN.md` и цикл Red → Green → Refactor.
  - `systematic-debug` — детерминированный поиск первопричины бага + регрессионный тест (без `@ts-ignore` и глушения ошибок).
  - `diff-review` — скептическое ревью `git diff` против `SPEC.md` и типовых ошибок TS/JS/React перед коммитом.
- **2 нативных хука (`hooks.json`):**
  - `safety-guard.py` (`PreToolUse` для `run_command`) — жёстко блокирует катастрофические команды (`rm -rf /`, `mkfs`, `dd of=/dev/`, утечку `.env`) и требует явного подтверждения (`force_ask`) для `git push --force`, `git reset --hard`, `DROP/TRUNCATE TABLE`, `prisma migrate reset`, `npm/pnpm/yarn/bun publish`.
  - `verify-on-stop.py` (`Stop`) — если в git-репозитории есть изменения и исполняемый `./scripts/verify.sh`, автоматически запускает его перед завершением хода агента. При ошибке возвращает агента на исправление (максимум 2 авто-итерации на ход; при повторении той же ошибки по SHA-256 сразу останавливает цикл). Для временного отключения установи `VIBECODE_VERIFY_ON_STOP=0`.

---

## Подключение нового TS/JS проекта (1 команда)

```bash
/Users/timuraliev/Documents/Vibecodemaxxing/scripts/init-project.sh /path/to/your-project
```

Скрипт установит в целевой репозиторий:
- `AGENTS.md` — шаблон правил проекта (заполни стек и ключевые директории);
- `scripts/verify.sh` — быстрая fail-fast проверка (`typecheck` → `lint` → `test`, а при `VERIFY_FULL=1` ещё и `build`) с автоопределением `pnpm` / `yarn` / `bun` / `npm` и коротким выводом последних 50 строк при падении.

Перезапись существующих файлов без флага не делается (используй `--force`, если нужно обновить).

---

## Тонкий оркестратор в изолированном `git worktree`

Для автономного запуска задачи в отдельной ветке и отдельной рабочей копии:

```bash
# Проверка цикла без вызова агента:
./scripts/harness-run.sh --repo /path/to/project --spec /path/to/SPEC.md --dry-run

# Боевой запуск через headless CLI-агента:
./scripts/harness-run.sh \
  --repo /path/to/project \
  --spec /path/to/SPEC.md \
  --max-retries 4 \
  --agent-cmd 'claude -p'
```

Оркестратор поднимает `git worktree`, передаёт спеку (и на повторах — последние 50 строк ошибки `verify.sh`), останавливается сразу, если одна и та же ошибка повторилась дважды, и в конце печатает `git diff --stat` и команду очистки worktree.

---

## Проверка самого харнесса

```bash
./scripts/test-hooks.sh
```
