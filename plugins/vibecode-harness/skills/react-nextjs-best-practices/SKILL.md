---
name: react-nextjs-best-practices
description: Use for React web or Next.js implementation and review involving component boundaries, state, rendering, data fetching, caching, Server Functions or measured performance. Check the installed stack and router. Skip pure styling and unrelated backends.
---

# React and Next.js

## Locate the execution boundary

Read the relevant package manifest, resolved versions, scripts, local docs and one nearby working feature. Identify the actual entry point, renderer and routing model for this change. A repository can mix routers. Check version-sensitive APIs in the installed docs first. External lookups require the applicable permission.

- **React in the browser** — follow the existing router, query layer or API. Keep server dependencies behind the project's API. Assume client rendering unless the project provides another runtime.
- **Next.js Pages Router** — follow the page's actual static, request-time or client fetching model. Check which props reach the browser. Preserve routing and data contracts during a local fix.
- **Next.js App Router** — use Server Components for server reads and keep the interactive client boundary small. Trace imports through shared helpers and re-exports. Pass only needed serializable values to the client. A separate module with a top-level `'use server'` exposes Server Functions. Confirm authorization and validation inside the operation. Check Route Handlers separately.

## Follow one interaction

1. Find the authoritative data and business rule. Derive display values where possible. Keep transient UI state close to its owner. Extract composable parts when actual callers need independent control. Reuse an existing component API where it already fits.
2. Trace the initial read, update and next read. Check cache key, user or tenant scope, freshness requirement and invalidation on success. Distinguish request deduplication from persistent storage. Verify a refresh and back navigation after a mutation.
3. Exercise the most likely error. Consider slow or out-of-order responses, double submission and partial success. Confirm what the user sees, how an optimistic change recovers and what actually persisted. Validate untrusted inputs and enforce access on the server for protected operations.
4. For a shared rule or contract, use the [architecture walkthrough](../diff-review/references/architecture.md). Keep the same decision across the web app, bots and other callers.

## Optimize a demonstrated problem

- For slow loads, inspect the request sequence. Parallelize independent reads when access and failure handling allow it. Keep dependent writes ordered. Stream independent regions where supported.
- For a large client bundle, trace imports before changing them. Load heavy optional widgets on demand when the measured benefit justifies the extra loading state.
- For slow rendering, profile the actual interaction with representative data. Check effects that duplicate derived state. Preserve behavior, keyboard access, search and item count. For example, a faster catalog showing only 20 of the required 500 items changes the product.
- For images, reserve space and check the rendered size and loading order. Choose loading hints for the installed version and measured loading bottleneck. Use the project's supported animation APIs.

Run the relevant existing tests and build when a runtime boundary changes. Use `verify-ui` for visible effects. Record the observed result and any missing evidence. Claim a speedup only with comparable before and after measurements.
