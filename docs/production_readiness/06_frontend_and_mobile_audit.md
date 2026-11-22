# 06 — Frontend and Mobile Audit

## 1. Method and limitation

This audit inspected 601 templates, the collected static bundle (10 MB), and the server-rendered HTML of 28 pages. **No browser was opened, no Lighthouse/WebPageTest run was performed, and no real Android/tablet device was used.** Therefore LCP, INP, CLS, console errors and real-network behaviour are **unverified**. What follows is code and payload evidence only.

## 2. Assets

| Asset | Size | Loading policy |
|---|---:|---|
| Bootstrap CSS | 233 KB | Vendored locally, loaded on app shells |
| Bootstrap Icons CSS | 86 KB | Vendored locally |
| Chart.js UMD | 205 KB | Loaded only where a chart is drawn (existing regression test enforces this) |
| Django admin jQuery | 285 KB | `/admin/` only |
| Django admin xregexp | 325 KB | `/admin/` only |
| Total collected static | 10 MB | WhiteNoise, fingerprinted, 1-year cache |

GZip is applied before WhiteNoise, so HTML/CSS/JS are compressed on the wire. Conditional GET returns 304 for unchanged assets.

## 3. Page weight

The school-admin and Control Tower dashboards each emit approximately **300 KB of HTML** before compression. This is the largest frontend risk for low-end Android devices: parsing and layout cost grows with DOM size even when bytes are compressed. Teachers/students/parents receive 46–59 KB pages, which is reasonable.

## 4. Responsive and mobile safeguards found in templates

- Shared shell CSS includes breakpoints at 1024 px, 768 px and 420/360 px.
- Sidebar becomes an off-canvas drawer with backdrop, close button, Escape key and link-tap close.
- Tables are wrapped in horizontal-scroll containers on phones; KPI tiles collapse to two columns, then one below 360 px.
- Inputs use 16 px font on mobile to prevent iOS zoom-on-focus; touch targets are raised to ~40–44 px.
- Modals are constrained to the viewport (`max-width: calc(100vw - 16px)`).
- Tuition Room shell has its own responsive drawer and collapses grids at 768 px.

## 5. JavaScript behaviour

- Charts are initialised only on analytics pages; `Chart.getChart` guards prevent errors when the library is absent.
- Duplicate-fetch risk: the WhatsApp widget posts only on user action; the contextual help panel fetches on open. No polling loop was found in the inspected pages.
- No source maps or minified application JS are served from a third-party CDN on first paint.

## 6. Accessibility and UX observations (not changed)

- Inline styles are widespread; a design-token migration would reduce payload and improve consistency.
- Some tables use `white-space: nowrap` on desktop, requiring horizontal scroll on tablets.
- Theme toggle depends on `localStorage`; no server-side preference, so a flash of light theme is possible.

## 7. Recommendations

1. Reduce the two ~300 KB dashboards by paginating activity feeds and lazy-loading secondary cards.
2. Run Lighthouse mobile on the four portal landing pages and the public site; record LCP/INP/CLS.
3. Test on a real mid-range Android device over throttled 3G.
4. Consider replacing Bootstrap CSS on portal pages with the existing bespoke shell CSS if bundle size is a measured problem.

## 8. Verification status

| Check | Status |
|---|---|
| Server-rendered status codes for 28 pages | Performed |
| Chart.js conditional loading | Verified by existing test |
| Responsive CSS presence | Inspected |
| LCP / INP / CLS | **Not measured** |
| Console errors | **Not checked** |
| Real device rendering | **Not checked** |
| Touch-target audit | **Not performed** |
