"""Expert multi-viewport UI/UX, visual layout, copy/spelling, and WCAG 2.2 AA audit engine."""

from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from qa_agent.core.auth import build_authenticated_context_kwargs, prepare_authenticated_context
from qa_agent.core.browser_hud import clean_screenshot, install_live_hud, launch_qa_browser, resolve_visual_mode, update_live_hud
from qa_agent.core.models import Finding, make_engine_payload
from qa_agent.core.project import create_run_dir, load_config, slugify
from qa_agent.core.surfaces import is_dashboard_url, route_template_key
from qa_agent.engines.copy_spelling import analyze_text_blocks

UIUX_A11Y_JS = r"""
(vp) => {
  const isMobile = vp.width <= 480;
  const visible = (el) => {
    if (!el) return false;
    if (el.id === '__qa_live_hud' || (el.closest && el.closest('#__qa_live_hud'))) return false;
    const s = window.getComputedStyle(el);
    if (s.display === 'none' || s.visibility === 'hidden' || parseFloat(s.opacity) === 0) return false;
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  };
  const parseRgb = (str) => {
    const m = (str || '').match(/rgba?\((\d+),\s*(\d+),\s*(\d+)(?:,\s*([\d.]+))?\)/);
    if (!m) return null;
    return { r: +m[1], g: +m[2], b: +m[3], a: m[4] !== undefined ? +m[4] : 1 };
  };
  const effectiveBg = (el) => {
    let cur = el;
    while (cur) {
      const st = window.getComputedStyle(cur);
      if (st.backgroundImage && st.backgroundImage !== 'none') return null;
      const bg = parseRgb(st.backgroundColor);
      if (bg && bg.a > 0) {
        if (bg.a < 0.9) return null;
        return bg;
      }
      cur = cur.parentElement;
    }
    return { r: 255, g: 255, b: 255, a: 1 };
  };
  const isVisuallyHidden = (el) => {
    const r = el.getBoundingClientRect();
    if (r.width <= 2 || r.height <= 2) return true;
    const st = window.getComputedStyle(el);
    return st.clip === 'rect(0px, 0px, 0px, 0px)' || st.clipPath === 'inset(50%)';
  };
  const queryAllDeep = (selector, root = document) => {
    const out = Array.from(root.querySelectorAll(selector));
    const allNodes = root.querySelectorAll('*');
    for (const node of allNodes) {
      if (node.shadowRoot) {
        out.push(...queryAllDeep(selector, node.shadowRoot));
      }
    }
    return out;
  };
  const lum = ({ r, g, b }) => {
    const f = (c) => {
      const v = c / 255;
      return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4);
    };
    return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b);
  };
  const contrast = (c1, c2) => {
    const l1 = lum(c1), l2 = lum(c2);
    return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
  };

  const issues = [];
  const docEl = document.documentElement;
  const hudNode = document.getElementById('__qa_live_hud');
  if (hudNode) hudNode.style.display = 'none';
  const bodyText = (document.body ? document.body.innerText : '').trim();
  if (hudNode) hudNode.style.display = '';

  if (!bodyText) {
    issues.push({
      severity: 'CRITICAL',
      domain: 'uiux',
      title: 'Empty rendered page body',
      actual: 'document.body.innerText is empty after load.',
      remediation: 'Check client-side rendering errors or server template output.',
    });
  }

  // Horizontal overflow
  const overflowPx = Math.round(docEl.scrollWidth - docEl.clientWidth);
  if (overflowPx > 2) {
    issues.push({
      severity: overflowPx > 24 ? 'HIGH' : 'WARNING',
      domain: 'uiux',
      title: `Horizontal overflow detected (${overflowPx}px)`,
      actual: `scrollWidth=${docEl.scrollWidth} > clientWidth=${docEl.clientWidth} at ${vp.width}x${vp.height}.`,
      remediation: 'Constrain wide children with max-width: 100%, overflow-wrap, or responsive flex/grid rules.',
    });
  }

  // Viewport meta, zoom lock (WCAG 1.4.4) & <html lang>
  const vpMeta = document.querySelector('meta[name="viewport"]');
  if (isMobile && !vpMeta) {
    issues.push({
      severity: 'HIGH',
      domain: 'uiux',
      title: 'Missing mobile viewport meta tag',
      actual: 'No <meta name="viewport"> found in <head>.',
      remediation: 'Add <meta name="viewport" content="width=device-width, initial-scale=1">.',
    });
  } else if (vpMeta) {
    const vpContent = (vpMeta.getAttribute('content') || '').toLowerCase();
    if (/user-scalable\s*=\s*(no|0)/.test(vpContent) || /maximum-scale\s*=\s*1(\.0)?(\b|$|,|;)/.test(vpContent)) {
      issues.push({
        severity: 'HIGH',
        domain: 'a11y',
        title: 'Pinch-to-zoom disabled in viewport meta (WCAG 1.4.4)',
        actual: `Viewport meta restricts user scaling: "${vpMeta.getAttribute('content')}".`,
        remediation: 'Remove user-scalable=no and maximum-scale=1 so low-vision users can zoom to 200%.',
      });
    }
  }
  if (!docEl.getAttribute('lang')) {
    issues.push({
      severity: 'WARNING',
      domain: 'a11y',
      title: 'Missing <html lang> attribute',
      actual: 'Root <html> lacks a lang attribute (WCAG 3.1.1).',
      remediation: 'Set <html lang="en"> (or active locale code).',
    });
  }

  // Heading hierarchy & skipped heading levels (WCAG 1.3.1)
  const allHeadings = queryAllDeep('h1, h2, h3, h4, h5, h6').filter(visible);
  const h1Count = allHeadings.filter(h => h.tagName === 'H1').length;
  if (h1Count === 0) {
    issues.push({
      severity: 'HIGH',
      domain: 'a11y',
      title: 'Missing primary <h1> heading',
      actual: 'No <h1> element found on page.',
      remediation: 'Include one primary <h1> describing the page purpose.',
    });
  } else if (h1Count > 1) {
    issues.push({
      severity: 'WARNING',
      domain: 'a11y',
      title: `Multiple <h1> headings (${h1Count})`,
      actual: `Found ${h1Count} <h1> elements.`,
      remediation: 'Use a single <h1> and demote secondary section headers to <h2>.',
    });
  }
  let skippedHeading = '';
  for (let i = 1; i < allHeadings.length; i++) {
    const prevLvl = parseInt(allHeadings[i - 1].tagName.slice(1), 10);
    const curLvl = parseInt(allHeadings[i].tagName.slice(1), 10);
    if (curLvl > prevLvl + 1) {
      skippedHeading = `<h${prevLvl}> -> <h${curLvl}>`;
      break;
    }
  }
  if (skippedHeading) {
    issues.push({
      severity: 'WARNING',
      domain: 'a11y',
      title: `Skipped heading hierarchy level (${skippedHeading})`,
      actual: `Heading outline jumps directly ${skippedHeading} without intermediate level (WCAG 1.3.1).`,
      remediation: 'Maintain sequential heading levels (h1 -> h2 -> h3) without skipping levels.',
    });
  }

  // ARIA reference integrity, aria-hidden focus trap & positive tabindex checks
  let brokenAriaRefs = 0;
  for (const el of queryAllDeep('[aria-labelledby], [aria-describedby]').filter(visible).slice(0, 120)) {
    for (const attr of ['aria-labelledby', 'aria-describedby']) {
      const val = (el.getAttribute(attr) || '').trim();
      if (!val) continue;
      for (const refId of val.split(/\s+/)) {
        if (refId && !document.getElementById(refId)) {
          brokenAriaRefs++;
          break;
        }
      }
    }
  }
  if (brokenAriaRefs > 0) {
    issues.push({
      severity: 'HIGH',
      domain: 'a11y',
      title: `${brokenAriaRefs} broken ARIA ID reference(s) (aria-labelledby / aria-describedby)`,
      actual: `${brokenAriaRefs} visible element(s) reference non-existent DOM IDs (WCAG 4.1.2).`,
      remediation: 'Ensure every ID referenced in aria-labelledby / aria-describedby exists in the document.',
    });
  }

  const ariaHiddenFocusable = queryAllDeep('[aria-hidden="true"] a[href], [aria-hidden="true"] button:not([disabled]), [aria-hidden="true"] input:not([disabled]), a[href][aria-hidden="true"], button[aria-hidden="true"]:not([disabled])')
    .filter(el => visible(el) && el.tabIndex >= 0).length;
  if (ariaHiddenFocusable > 0) {
    issues.push({
      severity: 'HIGH',
      domain: 'a11y',
      title: `${ariaHiddenFocusable} focusable control(s) inside aria-hidden="true"`,
      actual: `${ariaHiddenFocusable} keyboard-focusable element(s) are hidden from assistive tech via aria-hidden="true" (WCAG 4.1.2).`,
      remediation: 'Add tabindex="-1" / inert to hidden controls or remove aria-hidden="true".',
    });
  }

  const positiveTabindex = queryAllDeep('[tabindex]').filter(el => visible(el) && parseInt(el.getAttribute('tabindex') || '0', 10) > 0).length;
  if (positiveTabindex > 0) {
    issues.push({
      severity: 'WARNING',
      domain: 'a11y',
      title: `${positiveTabindex} element(s) use disruptive positive tabindex (> 0)`,
      actual: `Positive tabindex overrides natural DOM focus order (WCAG 2.4.3).`,
      remediation: 'Use tabindex="0" or "-1" and rely on logical DOM order for keyboard navigation.',
    });
  }

  // Broken images, missing alt text, and image aspect-ratio distortion
  const imgs = queryAllDeep('img').filter(visible);
  const brokenImgs = imgs.filter(img => !img.complete || img.naturalWidth === 0).length;
  const missingAlt = imgs.filter(img => !img.hasAttribute('alt')).length;
  let distortedImgs = 0;
  for (const img of imgs) {
    if (img.naturalWidth > 20 && img.naturalHeight > 20) {
      const r = img.getBoundingClientRect();
      if (r.width > 20 && r.height > 20) {
        const natRatio = img.naturalWidth / img.naturalHeight;
        const renRatio = r.width / r.height;
        const skew = Math.max(natRatio / renRatio, renRatio / natRatio);
        const fit = window.getComputedStyle(img).objectFit;
        if (skew > 1.3 && fit !== 'cover' && fit !== 'contain') distortedImgs++;
      }
    }
  }
  if (brokenImgs > 0) {
    issues.push({
      severity: 'HIGH',
      domain: 'uiux',
      title: `${brokenImgs} broken visible image(s)`,
      actual: `${brokenImgs} visible <img> elements have naturalWidth === 0.`,
      remediation: 'Verify image asset paths, CDN URLs, and fallback placeholders.',
    });
  }
  if (distortedImgs > 0) {
    issues.push({
      severity: 'WARNING',
      domain: 'uiux',
      title: `${distortedImgs} stretched or distorted image(s)`,
      actual: `${distortedImgs} image(s) render with >30% aspect-ratio skew without object-fit: cover/contain.`,
      remediation: 'Use aspect-ratio preservation or object-fit: cover/contain on resized images.',
    });
  }
  if (missingAlt > 0) {
    issues.push({
      severity: 'HIGH',
      domain: 'a11y',
      title: `${missingAlt} visible image(s) missing alt attribute`,
      actual: `${missingAlt} visible <img> elements have no alt attribute (WCAG 1.1.1).`,
      remediation: 'Add descriptive alt text or alt="" for decorative images.',
    });
  }

  // Unlabeled form inputs
  const inputs = queryAllDeep('input, select, textarea')
    .filter(el => visible(el) && el.type !== 'hidden' && el.type !== 'submit' && el.type !== 'button');
  let unlabeledInputs = 0;
  for (const el of inputs) {
    const hasAria = !!(el.getAttribute('aria-label') || el.getAttribute('aria-labelledby'));
    const rootNode = el.getRootNode && el.getRootNode().querySelector ? el.getRootNode() : document;
    const hasFor = !!(el.id && rootNode.querySelector(`label[for="${CSS.escape(el.id)}"]`));
    const hasWrap = !!el.closest('label');
    if (!hasAria && !hasFor && !hasWrap) unlabeledInputs++;
  }
  if (unlabeledInputs > 0) {
    issues.push({
      severity: 'HIGH',
      domain: 'a11y',
      title: `${unlabeledInputs} unlabeled form control(s)`,
      actual: `${unlabeledInputs} visible inputs lack <label>, aria-label, or aria-labelledby (WCAG 1.3.1 / 3.3.2).`,
      remediation: 'Associate every form input with a visible <label for="..."> or aria-label.',
    });
  }

  // Unnamed interactive buttons/links, small mobile touch targets, AND overlapping controls
  const interactives = queryAllDeep('a[href], button, [role="button"]').filter(visible);
  let unnamedInteractive = 0;
  let smallTouchTargets = 0;
  let wcagSmallTouchTargets = 0;
  const rects = [];
  const accessibleName = (el) => {
    const direct = (el.innerText || el.getAttribute('aria-label') || el.getAttribute('title') || '').trim();
    if (direct) return direct;
    const labelledBy = el.getAttribute('aria-labelledby');
    if (labelledBy) {
      const parts = labelledBy.split(/\s+/).map(id => {
        const ref = document.getElementById(id);
        return ref ? (ref.innerText || ref.textContent || '').trim() : '';
      }).filter(Boolean);
      if (parts.length) return parts.join(' ');
    }
    const imgAlt = el.querySelector('img[alt]');
    if (imgAlt && (imgAlt.getAttribute('alt') || '').trim()) return imgAlt.getAttribute('alt').trim();
    const svgTitle = el.querySelector('svg title');
    if (svgTitle && (svgTitle.textContent || '').trim()) return svgTitle.textContent.trim();
    return '';
  };
  for (const el of interactives.slice(0, 120)) {
    const name = accessibleName(el);
    if (!name) unnamedInteractive++;
    const r = el.getBoundingClientRect();
    rects.push({ el, r, name });
    if (isMobile && (r.width < 24 || r.height < 24)) wcagSmallTouchTargets++;
    else if (isMobile && (r.width < 44 || r.height < 44)) smallTouchTargets++;
  }
  let overlappingPairs = 0;
  let overlapSample = '';
  for (let i = 0; i < rects.length; i++) {
    for (let j = i + 1; j < rects.length; j++) {
      const a = rects[i], b = rects[j];
      if (a.el.contains(b.el) || b.el.contains(a.el)) continue;
      const ix = Math.max(0, Math.min(a.r.right, b.r.right) - Math.max(a.r.left, b.r.left));
      const iy = Math.max(0, Math.min(a.r.bottom, b.r.bottom) - Math.max(a.r.top, b.r.top));
      const area = ix * iy;
      const minArea = Math.min(a.r.width * a.r.height, b.r.width * b.r.height);
      if (minArea > 0 && area / minArea > 0.2) {
        overlappingPairs++;
        if (!overlapSample) overlapSample = `'${a.name || a.el.tagName}' overlaps '${b.name || b.el.tagName}'`;
      }
    }
  }
  if (overlappingPairs > 0) {
    issues.push({
      severity: 'HIGH',
      domain: 'uiux',
      title: `Overlapping interactive UI elements (${overlappingPairs} pair(s))`,
      actual: `Detected layout collision: ${overlapSample} at ${vp.width}x${vp.height}.`,
      remediation: 'Fix positioning, flex-wrap, or responsive spacing so controls do not collide.',
    });
  }
  if (unnamedInteractive > 0) {
    issues.push({
      severity: 'HIGH',
      domain: 'a11y',
      title: `${unnamedInteractive} interactive control(s) without accessible name`,
      actual: `${unnamedInteractive} visible links/buttons have no text, aria-label, or title (WCAG 4.1.2).`,
      remediation: 'Add visible button/link text or an explicit aria-label.',
    });
  }
  if (isMobile && wcagSmallTouchTargets > 0) {
    issues.push({
      severity: 'HIGH',
      domain: 'a11y',
      title: `${wcagSmallTouchTargets} mobile touch target(s) below WCAG 2.2 AA minimum (24x24px)`,
      actual: `Found ${wcagSmallTouchTargets} interactive controls smaller than 24x24px at ${vp.width}px width (WCAG 2.5.8).`,
      remediation: 'Increase target size or spacing to >= 24x24px (ideally >= 44x44px for ergonomics).',
    });
  }
  if (isMobile && smallTouchTargets > 0) {
    issues.push({
      severity: 'WARNING',
      domain: 'uiux',
      title: `${smallTouchTargets} mobile touch target(s) smaller than 44x44px ergonomic target`,
      actual: `Found ${smallTouchTargets} interactive controls between 24px and 43px at ${vp.width}px width.`,
      remediation: 'Increase padding or min-height/min-width to >= 44px for comfortable mobile tapping.',
    });
  }

  // Clipped / truncated text containers (overflow: hidden cutting off content)
  let clippedCount = 0;
  let clippedSample = '';
  const textEls = queryAllDeep('p, a, button, span, li, label, h1, h2, h3, td, th, div')
    .filter(el => visible(el) && !isVisuallyHidden(el) && (el.tagName !== 'DIV' || el.children.length === 0))
    .slice(0, 150);
  let severeContrast = 0;
  let aaContrastFails = 0;
  let worstRatio = 21;
  let tinyText = 0;
  for (const el of textEls) {
    const txt = (el.innerText || '').trim();
    if (!txt) continue;
    const st = window.getComputedStyle(el);
    if ((st.overflowX === 'hidden' || st.overflow === 'hidden') && st.textOverflow !== 'ellipsis' && el.scrollWidth > el.clientWidth + 4) {
      clippedCount++;
      if (!clippedSample) clippedSample = txt.slice(0, 50);
    }
    const fontSize = parseFloat(st.fontSize) || 14;
    const isBold = parseInt(st.fontWeight, 10) >= 700;
    const isLarge = fontSize >= 24 || (fontSize >= 18.66 && isBold);
    if (fontSize < 12) tinyText++;
    const fg = parseRgb(st.color);
    if (!fg || fg.a < 0.9) continue;
    const bg = effectiveBg(el);
    if (!bg) continue;
    const ratio = contrast(fg, bg);
    if (ratio < worstRatio) worstRatio = ratio;
    const threshold = isLarge ? 3.0 : 4.5;
    if (ratio < 2.5) severeContrast++;
    else if (ratio < threshold) aaContrastFails++;
  }
  if (clippedCount > 0) {
    issues.push({
      severity: 'WARNING',
      domain: 'uiux',
      title: `Clipped or truncated text detected (${clippedCount} element(s))`,
      actual: `Text overflows container with overflow:hidden (e.g. "${clippedSample}") at ${vp.width}x${vp.height}.`,
      remediation: 'Allow text wrapping, increase container width, or provide responsive typography.',
    });
  }
  if (severeContrast > 0) {
    issues.push({
      severity: 'CRITICAL',
      domain: 'a11y',
      title: `Severe color contrast failure (${severeContrast} elements < 2.5:1)`,
      actual: `Lowest sampled contrast ratio is ${worstRatio.toFixed(2)}:1 (WCAG 1.4.3 requires >= 4.5:1).`,
      remediation: 'Darken foreground text or lighten background to meet >= 4.5:1 ratio.',
    });
  } else if (aaContrastFails > 0) {
    issues.push({
      severity: 'HIGH',
      domain: 'a11y',
      title: `WCAG AA color contrast failures (${aaContrastFails} elements)`,
      actual: `Lowest sampled contrast ratio is ${worstRatio.toFixed(2)}:1.`,
      remediation: 'Adjust foreground/background tokens to achieve >= 4.5:1 (normal) or >= 3.0:1 (large text).',
    });
  }
  if (tinyText > 0) {
    issues.push({
      severity: 'WARNING',
      domain: 'uiux',
      title: `${tinyText} element(s) with font size below 12px`,
      actual: `Detected ${tinyText} visible text elements smaller than 12px.`,
      remediation: 'Increase minimum readable text size to >= 12px (14–16px for body text).',
    });
  }

  // Product-Sense UX Information Scent on Order / Invoice / Shipment cards (DOM card-level isolation)
  const pathLow = (window.location.pathname || '').toLowerCase();
  const isOrderContext = /\/orders?(\/|$)|\/invoices?(\/|$)|تفاصيل\s*الطلب|طلباتي/.test(pathLow + ' ' + (document.title || ''));
  if (isOrderContext) {
    const orderCards = queryAllDeep('a[href*="/order"], [class*="order-card" i], [class*="order-item" i], main article, main li, main tr')
      .filter(el => visible(el) && (el.innerText || '').trim().length > 3)
      .slice(0, 25);
    let bareOrderCards = 0;
    let bareSample = '';
    for (const card of orderCards) {
      const leafTexts = Array.from(card.querySelectorAll('*'))
        .filter(e => visible(e) && e.children.length === 0)
        .map(e => (e.innerText || '').trim())
        .filter(Boolean);
      const lines = leafTexts.length >= 2
        ? leafTexts
        : (card.innerText || '').split(/\n+/).map(s => s.trim()).filter(Boolean);
      const idLine = lines.find(l => /^(?:#\s*\d{2,12}|(?:ORD|ORDER|INV)[-_# ]?[A-Z0-9-]{2,}|(?:order|طلب|رقم\s*الطلب)\s*[:#-]?\s*#?[A-Z0-9-]{1,16})$/i.test(l));
      if (!idLine) continue;
      const meaningfulSummary = lines.filter(l => {
        if (l === idLine) return false;
        if (/^(?:pending|processing|shipped|delivered|completed|cancelled|canceled|paid|unpaid|قيد\s*الانتظار|قيد\s*المراجعة|قيد\s*التجهيز|مكتمل|ملغي|تم\s*التوصيل|عرض\s*التفاصيل|view\s*details?)$/i.test(l)) return false;
        if (/^[\d,.\s:/-]+(?:\s*(?:ر\.ي|ريال|ر\.س|YER|USD|SAR|\$))?$/i.test(l)) return false;
        return (l.match(/[^\W\d_]{2,}/gu) || []).length >= 2;
      });
      if (meaningfulSummary.length === 0) {
        bareOrderCards++;
        if (!bareSample) bareSample = idLine;
      }
    }
    if (bareOrderCards > 0) {
      issues.push({
        severity: 'HIGH',
        domain: 'uiux',
        title: `Low UX information scent on ${bareOrderCards} order card(s) (raw ID without merged product summary)`,
        actual: `Order card(s) (e.g. "${bareSample}") show raw ID/status/price only without a merged product name summary.`,
        remediation: 'Add a merged product summary line (e.g. "PlayStation 5 + 2 items") and contextual order paragraph inside each order card.',
      });
    }
  }

  return { issues, visibleText: bodyText.slice(0, 12000), lang: docEl.getAttribute('lang') || '' };
}
"""


def _find_local_axe_bundle(project_dir: Path, cfg: dict[str, Any]) -> Path | None:
    """Locate an optional local axe-core JS bundle without making external network requests."""
    candidates: list[Path] = []
    env_axe = os.environ.get("QA_AXE_CORE_PATH")
    if env_axe:
        candidates.append(Path(env_axe))
    candidates.append(project_dir / "scripts" / "axe.min.js")
    if cfg.get("repoPath"):
        candidates.append(Path(cfg["repoPath"]) / "node_modules" / "axe-core" / "axe.min.js")
    candidates.append(Path.cwd() / "node_modules" / "axe-core" / "axe.min.js")
    for c in candidates:
        if c.exists() and c.is_file():
            return c
    return None


def _run_optional_axe(page: Any, axe_bundle: Path) -> list[dict[str, Any]]:
    """Inject local axe.min.js and convert unique WCAG 2.x A/AA violations not already covered by heuristics."""
    SKIP_AXE_OVERLAP_IDS = {
        "color-contrast",
        "image-alt",
        "label",
        "button-name",
        "link-name",
        "html-has-lang",
        "page-has-heading-one",
        "meta-viewport",
        "heading-order",
        "tabindex",
        "aria-hidden-focus",
        "target-size",
    }
    IMPACT_MAP = {"critical": "CRITICAL", "serious": "HIGH", "moderate": "WARNING", "minor": "INFO"}
    try:
        axe_src = axe_bundle.read_text(encoding="utf-8")
        page.evaluate(axe_src)
        violations = page.evaluate(
            """async () => {
                if (!window.axe) return [];
                const res = await window.axe.run(document, {
                    runOnly: { type: 'tag', values: ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'] }
                });
                return (res.violations || []).map(v => ({
                    id: v.id,
                    impact: v.impact || 'moderate',
                    help: v.help || v.id,
                    description: v.description || '',
                    nodesCount: (v.nodes || []).length,
                    sampleTarget: ((v.nodes && v.nodes[0] && v.nodes[0].target) || []).join(' ')
                }));
            }"""
        )
        mapped: list[dict[str, Any]] = []
        for v in violations or []:
            vid = str(v.get("id", ""))
            if not vid or vid in SKIP_AXE_OVERLAP_IDS:
                continue
            mapped.append(
                {
                    "severity": IMPACT_MAP.get(str(v.get("impact", "")).lower(), "WARNING"),
                    "domain": "a11y",
                    "title": f"[axe-core:{vid}] {v.get('help')} ({v.get('nodesCount', 1)} node(s))",
                    "actual": f"{v.get('description')} Sample selector: {v.get('sampleTarget', 'N/A')[:120]}",
                    "remediation": f"Resolve axe-core WCAG rule '{vid}'.",
                }
            )
        return mapped
    except Exception:
        return []


def run_uiux_a11y_audit(
    project_dir: Path,
    *,
    run_dir: Path | None = None,
    viewport_names: list[str] | None = None,
    max_routes: int = 12,
    extra_urls: list[str] | None = None,
    include_copy_audit: bool = True,
    headed: bool = False,
    headless: bool = False,
    slow_mo_ms: int | None = None,
) -> dict[str, Any]:
    """Run multi-viewport expert UI/UX, copy/spelling, and WCAG 2.2 AA audit."""
    cfg = load_config(project_dir)
    is_headed, eff_slow = resolve_visual_mode(cfg, headed_flag=headed, headless_flag=headless, slow_mo_override=slow_mo_ms)
    base_url = cfg.get("baseUrl", "").strip()
    out_dir = run_dir or create_run_dir(project_dir)
    if not base_url and not extra_urls:
        payload = make_engine_payload(engine="uiux_a11y", domain="uiux", target="", findings=[])
        (out_dir / "uiux-results.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
        return payload

    disc_index = project_dir / "discovery" / "discovery-index.json"
    dashboard_url = cfg.get("dashboardUrl", "").strip()
    raw_urls: list[str] = []
    if disc_index.exists():
        data = json.loads(disc_index.read_text(encoding="utf-8"))
        raw_urls = [p["url"] for p in data.get("pages", []) if p.get("url")]
    for u in extra_urls or []:
        if u and u not in raw_urls:
            raw_urls.append(u)
    if not raw_urls and base_url:
        raw_urls = [base_url]

    # Deduplicate parameterized route templates (e.g. audit 1 representative `/product/:slug` and 1 `/category/:param` across 3 viewports instead of 16 clones!)
    uiux_siblings: dict[str, int] = {}
    seen_uiux_templates: set[tuple[bool, str]] = set()
    urls: list[str] = []
    for u in raw_urls:
        u_is_dash = is_dashboard_url(u, base_url, dashboard_url) if (dashboard_url and dashboard_url != base_url) else False
        tk = route_template_key(u, sibling_parent_counts=uiux_siblings)
        if any(tok in tk for tok in (":slug", ":param", ":id")):
            if (u_is_dash, tk) in seen_uiux_templates:
                continue
            seen_uiux_templates.add((u_is_dash, tk))
        urls.append(u)
    urls = urls[:max_routes]

    all_vps = cfg.get("platforms", {}).get("web", {}).get(
        "viewports",
        [
            {"name": "desktop", "width": 1440, "height": 900},
            {"name": "tablet", "width": 768, "height": 1024},
            {"name": "mobile", "width": 390, "height": 844},
        ],
    )
    if viewport_names:
        wanted = {v.strip().lower() for v in viewport_names}
        viewports = [v for v in all_vps if v["name"].lower() in wanted] or all_vps
    else:
        viewports = all_vps

    from playwright.sync_api import sync_playwright

    axe_bundle = _find_local_axe_bundle(project_dir, cfg)
    findings: list[dict[str, Any]] = []
    visual_manifest: list[dict[str, Any]] = []
    copy_checked_urls: set[str] = set()
    idx = 0

    with sync_playwright() as p:
        browser = launch_qa_browser(p, cfg, headed=is_headed, slow_mo_ms=min(eff_slow, 150))
        for vp in viewports:
            vp_dim = {"width": vp["width"], "height": vp["height"]}
            user_ctx = browser.new_context(**build_authenticated_context_kwargs(project_dir, cfg, surface="user", viewport=vp_dim))
            prepare_authenticated_context(user_ctx, project_dir, cfg, surface="user")
            install_live_hud(user_ctx, enabled=is_headed, surface_label=f"UI/UX • {vp['name'].upper()} ({vp['width']}x{vp['height']})", accent_color="#f59e0b")
            user_page = user_ctx.new_page()

            dash_ctx = None
            dash_page = None
            if dashboard_url and dashboard_url != base_url:
                dash_ctx = browser.new_context(
                    **build_authenticated_context_kwargs(project_dir, cfg, surface="dashboard", viewport=vp_dim)
                )
                prepare_authenticated_context(dash_ctx, project_dir, cfg, surface="dashboard")
                install_live_hud(dash_ctx, enabled=is_headed, surface_label=f"UI/UX DASHBOARD • {vp['name'].upper()}", accent_color="#a855f7")
                dash_page = dash_ctx.new_page()

            for url in urls:
                use_dash = bool(
                    dash_page is not None and dashboard_url and is_dashboard_url(url, base_url, dashboard_url)
                )
                page = dash_page if use_dash else user_page
                route_slug = f"{slugify(urlparse(url).path or 'home')}-{hashlib.sha1(url.encode('utf-8')).hexdigest()[:6]}"
                shot_rel = f"screenshots/uiux/{route_slug}-{vp['name']}.png"
                shot_abs = out_dir / shot_rel
                start = time.monotonic()
                js_errors: list[str] = []

                def on_pageerror(err: Any) -> None:
                    js_errors.append(str(err)[:160])

                page.on("pageerror", on_pageerror)
                try:
                    update_live_hud(
                        page,
                        enabled=is_headed,
                        title=f"QA-Agent Live • UI/UX & WCAG ({vp['name']} {vp['width']}x{vp['height']})",
                        step=f"Auditing layout, contrast & spelling on {url}",
                    )
                    resp = page.goto(url, wait_until="domcontentloaded", timeout=15000)
                    load_ms = int((time.monotonic() - start) * 1000)
                    page.wait_for_timeout(150)
                    clean_screenshot(page, path=shot_abs, full_page=True)

                    if resp and resp.status >= 500:
                        idx += 1
                        findings.append(
                            Finding(
                                id=f"UIUX-{idx:03d}",
                                domain="uiux",
                                engine="uiux_a11y",
                                title=f"HTTP {resp.status} on UI route",
                                severity="CRITICAL",
                                status="FAIL",
                                target=url,
                                viewport=f"{vp['name']} ({vp['width']}x{vp['height']})",
                                actual=f"Route returned HTTP {resp.status}.",
                                evidence=shot_rel,
                                duration_ms=load_ms,
                            ).to_dict()
                        )
                        continue

                    eval_out = page.evaluate(UIUX_A11Y_JS, vp)
                    raw_issues = eval_out.get("issues", [])
                    visible_text = eval_out.get("visibleText", "")
                    page_lang = str(eval_out.get("lang") or "auto")
                    if axe_bundle is not None and vp["name"] == viewports[0]["name"]:
                        raw_issues.extend(_run_optional_axe(page, axe_bundle))

                    if js_errors:
                        raw_issues.insert(
                            0,
                            {
                                "severity": "CRITICAL",
                                "domain": "uiux",
                                "title": f"Uncaught runtime JS error ({len(js_errors)})",
                                "actual": js_errors[0],
                                "remediation": "Fix uncaught JavaScript exception blocking interactive UI.",
                            },
                        )
                    if load_ms > 7000:
                        raw_issues.append(
                            {
                                "severity": "HIGH",
                                "domain": "uiux",
                                "title": f"Slow page load ({load_ms}ms)",
                                "actual": f"DOMContentLoaded took {load_ms}ms (> 7000ms budget).",
                                "remediation": "Optimize blocking scripts, images, and server TTFB.",
                            }
                        )
                    elif load_ms > 3500:
                        raw_issues.append(
                            {
                                "severity": "WARNING",
                                "domain": "uiux",
                                "title": f"Elevated page load time ({load_ms}ms)",
                                "actual": f"DOMContentLoaded took {load_ms}ms (> 3500ms budget).",
                                "remediation": "Review asset bundling and API latency.",
                            }
                        )

                    # Copy, spelling & localization check once per unique URL
                    copy_hits: list[Finding] = []
                    if include_copy_audit and url not in copy_checked_urls and visible_text:
                        copy_checked_urls.add(url)
                        copy_hits = analyze_text_blocks(
                            [visible_text],
                            target=url,
                            domain="uiux",
                            lang=page_lang,
                            idx_start=idx,
                            id_prefix="UIUX-COPY",
                        )
                        for ch in copy_hits:
                            ch.viewport = f"{vp['name']} ({vp['width']}x{vp['height']})"
                            ch.evidence = shot_rel
                        idx += len(copy_hits)
                        findings.extend(c.to_dict() for c in copy_hits)

                    visual_manifest.append(
                        {
                            "url": url,
                            "viewport": vp["name"],
                            "dimensions": f"{vp['width']}x{vp['height']}",
                            "screenshotPath": str(shot_abs),
                            "defectsCount": len(raw_issues) + len(copy_hits),
                        }
                    )

                    if not raw_issues and not copy_hits:
                        idx += 1
                        findings.append(
                            Finding(
                                id=f"UIUX-{idx:03d}",
                                domain="uiux",
                                engine="uiux_a11y",
                                title=f"Viewport {vp['name']} passed layout, copy & WCAG AA checks",
                                severity="INFO",
                                status="PASS",
                                target=url,
                                viewport=f"{vp['name']} ({vp['width']}x{vp['height']})",
                                actual=f"0 defects detected in {load_ms}ms.",
                                evidence=shot_rel,
                                duration_ms=load_ms,
                            ).to_dict()
                        )
                    else:
                        for item in raw_issues:
                            idx += 1
                            findings.append(
                                Finding(
                                    id=f"UIUX-{idx:03d}",
                                    domain=item.get("domain", "uiux"),
                                    engine="uiux_a11y",
                                    title=item["title"],
                                    severity=item.get("severity", "WARNING"),
                                    status="FAIL",
                                    target=url,
                                    viewport=f"{vp['name']} ({vp['width']}x{vp['height']})",
                                    actual=item.get("actual", ""),
                                    remediation=item.get("remediation", ""),
                                    evidence=shot_rel,
                                    duration_ms=load_ms,
                                ).to_dict()
                            )
                except Exception as exc:
                    idx += 1
                    findings.append(
                        Finding(
                            id=f"UIUX-{idx:03d}",
                            domain="uiux",
                            engine="uiux_a11y",
                            title="UI/UX audit navigation error",
                            severity="HIGH",
                            status="FAIL",
                            target=url,
                            viewport=f"{vp['name']} ({vp['width']}x{vp['height']})",
                            actual=str(exc)[:260],
                        ).to_dict()
                    )
                finally:
                    page.remove_listener("pageerror", on_pageerror)

            user_ctx.close()
            if dash_ctx is not None:
                dash_ctx.close()
        browser.close()

    (out_dir / "uiux-visual-manifest.json").write_text(json.dumps(visual_manifest, indent=2), encoding="utf-8")
    payload = make_engine_payload(
        engine="uiux_a11y",
        domain="uiux",
        target=base_url,
        findings=findings,
        extra={"viewports": viewports, "routesAudited": len(urls), "visualManifest": "uiux-visual-manifest.json"},
    )
    (out_dir / "uiux-results.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return payload
