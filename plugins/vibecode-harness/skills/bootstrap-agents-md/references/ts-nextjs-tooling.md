# TS / Next.js Startup Tooling Checklist (Opt-In for New Projects)

Offer this concise stack when initializing a **new** TypeScript / Next.js / React project (or when a repo lacks a fast `verify` gate):

## 1. Fast Deterministic Backpressure (`devDependencies` + `package.json`)
- **`@biomejs/biome` (Biome 2.0):** Single Rust linter + formatter (or `oxlint` on legacy ESLint repos).
- **`knip`:** Catches unused files, exports, types, and dangling `package.json` dependencies left after refactors.
- **Typecheck:** `tsc --noEmit` (or `tsgo` / `@typescript/native-preview` when compatible with project config).
- **Single Verify Script:** Reuse the project's aggregate check. For a project with these tools and an existing non-interactive test suite, an example is `"verify": "tsc --noEmit && biome check . && knip && npm test"`. Keep longer release builds separate.

## 2. Testing & Architecture Guardrails (As App Grows)
- **`vitest`** (plus `@vitest/browser-playwright` for real-browser React component tests instead of JSDOM).
- **`dependency-cruiser`:** Enforce module boundaries and forbid circular imports on medium/large apps.

## 3. Localhost Visual QA Helper (React / Next.js UI)
- **`agentation`** or **`react-grab`:** Dev-only point-and-click element/selector picker on `localhost` for fast UI polish handoffs.

## 4. Per-Project MCPs / Security (Only When Stack Matches)
- **`vercel/next-devtools-mcp`** on Next.js 16+ apps (`/_next/mcp` live diagnostics).
- **`shadcn/ui` MCP + skill** (`npx shadcn@latest mcp` / `npx skills add shadcn-ui/ui`) when using `shadcn/ui`.
- **`Socket MCP` (`socket-mcp`)** or **`Semgrep` CLI** when vetting new npm packages or auditing API/auth routes.

## 5. Optional Global Mac CLIs (Install Once Outside Repo)
- **`rtk`** (`rtk-ai/rtk`): Compresses noisy CLI output (`git`, `tsc`, `vitest`) by 60–90%.
- **`ast-grep`**: Structural AST search and safe cross-file TS/React codemods.
