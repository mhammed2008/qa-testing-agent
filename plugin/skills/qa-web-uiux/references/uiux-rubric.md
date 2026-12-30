# UI/UX & WCAG 2.2 AA Audit Rubric

Executed independently from functional QA via `qa-agent uiux` across Desktop (`1440x900`), Tablet (`768x1024`), and Mobile (`390x844`), producing `uiux-report.html` and `uiux-report.pdf`.

## Severity Ranking (Strict Descending Order)
- **CRITICAL**: Empty/unrendered body, HTTP 5xx on UI route, uncaught runtime JS errors blocking UI, severe contrast failure (`< 2.5:1`), unusable primary CTA.
- **HIGH**: Horizontal overflow (`> 24px`), WCAG AA contrast failure (`< 4.5:1` normal / `< 3:1` large text), broken images (`naturalWidth === 0`), missing `alt` on visible images, unlabeled form controls, unnamed interactive buttons/links, missing primary `<h1>`, missing mobile `<meta name="viewport">`, mobile touch targets `< 24x24px` (WCAG 2.2 AA 2.5.8), overlapping interactive controls, slow load (`> 7000ms`).
- **WARNING**: Minor horizontal overflow (`3–24px`), mobile touch targets `24–43px` (below `44x44px` ergonomic target), clipped/truncated text, stretched images, multiple `<h1>`s, tiny text (`< 12px`), missing `<html lang>`, load time `3500–7000ms`.
- **INFO / PASS**: Informational notes and verified clean viewports.
