# 06 — Frontend and Mobile Audit

## 1. Scope and method

Templates (614 files), the redesigned Teachers & Staff and Academic Hub pages, shared `school_theme.css` tokens and the sidebar/navigation templates were inspected statically. **No browser rendering, screenshot, Lighthouse run or device test was performed for this audit**, so no visual or Core Web Vital claim is made anywhere in this document.

## 2. What is in place

- Server-rendered templates on a shared school-admin theme (`--sa-*` custom properties in `school_theme.css`). The two redesigned pages reuse the Admissions shell (header, underlined tabs, metric cards, filter bar, card table), so the visual language is consistent across school-admin pages.
- `GZipMiddleware`, WhiteNoise and `ConditionalGetMiddleware` are active: compressed transfer and ETag/Last-Modified revalidation for static assets.
- HTML responses are `private, no-store` (`NoStoreHTMLMiddleware`), preventing shared caches from serving one school's page to another.
- The redesigned Teachers & Staff page adds server-side search/role/login/document filters, SQL-computed metric cards, checkbox selection and client-side CSV export (no extra server round-trips).

## 3. Risks identified (static)

| # | Risk | Severity | Notes |
|---|---|---|---|
| F1 | Very large HTML payloads (up to 300 KB) on dashboard pages | MEDIUM | GZip reduces transfer; parse/layout cost on low-end Android remains. Paginate or lazy-load secondary cards |
| F2 | Long tables rendered entirely server-side (no pagination on several views) | MEDIUM | Schools with thousands of learners will produce heavy pages and slow first paint |
| F3 | Inline scripts/styles on legacy pages | LOW | Blocks a strict CSP (see security report) |
| F4 | Chart libraries load on dashboards before data is ready | LOW | Unmeasured; verify with device profiling |
| F5 | Sidebar density on small screens | LOW | Grouping exists; verify at 360 px |

## 4. Mobile-critical workflows

Forms, marks entry, attendance and fee capture are ordinary POST forms with CSRF tokens and server-side validation, and they degrade without JavaScript. This is a **code-level observation, not a tested mobile workflow**.

## 5. Required follow-up

1. Device/browser pass (Android Chrome at 360 px and 412 px) for five portals: admin dashboard, Teachers & Staff, Academic Hub, marks entry, parent portal.
2. Field metrics via the `web-vitals` library fed into the planned health monitor.
3. Pagination for student, staff and finance tables.
4. Consolidate inline scripts to enable a nonce-based CSP.

## 6. Limitation statement

No FCP/LCP/INP/CLS value, screenshot or responsive-layout verification exists for this audit. Claiming the UI "looks right" on a device would be unsupported.
