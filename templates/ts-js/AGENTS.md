# Project Engineering Contract (TypeScript / JavaScript)

> Заполни секции ниже под конкретный репозиторий (держи файл в пределах ~50–100 строк).

## Stack & Runtime
- **Language:** TypeScript (strict mode)
- **Framework / Runtime:** <!-- e.g. Next.js App Router / React / Node.js / Bun -->
- **Package Manager:** <!-- pnpm / npm / yarn / bun -->
- **Database / ORM:** <!-- e.g. PostgreSQL + Prisma / Drizzle / none -->

## Key Directories
- `src/` — <!-- основная логика / маршруты / компоненты -->
- `tests/` — <!-- unit и integration тесты -->
- `scripts/verify.sh` — единая быстрая проверка проекта

## Engineering Rules
- **Strict Types:** Никаких `any`, `@ts-ignore` и `@ts-expect-error` ради «зелёного» билда; внешние входы (API, формы, `process.env`) валидируй на границе (например, через `zod`).
- **Boundaries (React / Next.js):** Не импортируй серверный код, секреты и БД-клиенты в клиентские компоненты (`'use client'`); явно обрабатывай loading и error-состояния.
- **Error Handling:** Никаких пустых `catch {}` и молчаливого подавления ошибок; обрабатывай отклонённые промисы.
- **Scoped Diffs:** Не меняй файлы и зависимости вне текущей задачи.

## Verification Command (Backpressure)
- Быстрая проверка после правок: `./scripts/verify.sh` (typecheck → lint → tests)
- Полная проверка со сборкой: `VERIFY_FULL=1 ./scripts/verify.sh`

## Trust Boundaries (Остановись и спроси человека)
- Изменение схемы БД и миграции с риском потери данных.
- Правки в аутентификации, авторизации, биллинге/платежах и `.env`/секретах.
- Добавление новых runtime-зависимостей или изменение публичных API-контрактов.
