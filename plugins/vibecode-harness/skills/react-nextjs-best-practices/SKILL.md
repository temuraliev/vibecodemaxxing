---
name: react-nextjs-best-practices
description: Use when building, reviewing, or optimizing React or Next.js (App Router) components, data fetching, Server Actions, caching, or bundle performance. Do NOT use for non-React projects or pure CSS styling.
---

# React & Next.js Performance & Architecture

Impact-prioritized production rules for Next.js App Router and React applications.

## 1. Eliminate Async Waterfalls (Critical)
- Run independent async operations concurrently (`Promise.all` / `Promise.allSettled`) instead of sequential `await` chains.
- Run cheap synchronous or auth/validation checks *before* starting heavy database or network fetches.
- Wrap slow independent data regions in `<Suspense>` boundaries so fast shell/UI streams immediately.

## 2. Keep Client Bundles Lean (Critical)
- Default to **React Server Components**. Push `'use client'` down to the smallest interactive leaf component.
- Avoid importing from bulky barrel files (`index.ts`) that drag unused modules into client bundles; import directly from specific paths.
- Lazy-load heavy client-only widgets (charts, rich-text editors, maps, heavy modals) with `next/dynamic` or `React.lazy`.

## 3. Server Performance & Serialization Boundaries
- Use `React.cache()` for per-request deduplication of shared server queries/auth lookups.
- Pass only minimal, serializable plain fields across the Server → Client boundary — never full ORM entities, large blobs, or server secrets.

## 4. Server Actions, Validation & Live API Docs
- Validate every input (`zod` or equivalent) and enforce authentication + authorization *inside* every Server Action and Route Handler (never rely solely on UI hiding or middleware).
- Query **Context7** for exact version-specific Next.js and React APIs (async `params`/`searchParams`, caching directives, `useActionState`, etc.) instead of guessing from stale memory.

## 5. Rendering & Core Web Vitals
- Use `next/image` with explicit dimensions/`sizes` (and `priority` for above-the-fold hero media) to protect LCP and prevent CLS.
- Use `next/font` for zero-layout-shift font loading.
- Avoid `useEffect` data-fetching chains where Server Components or dedicated data hooks belong.
