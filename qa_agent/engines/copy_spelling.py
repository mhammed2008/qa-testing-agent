"""Text, spelling, copy quality, localization, and placeholder-leak analysis engine.

Works identically on web page text snapshots and Android mobile UI hierarchy text nodes.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from qa_agent.core.models import Finding, make_engine_payload
from qa_agent.core.project import create_run_dir

# Common technical, web, mobile, and product terms that standard English dictionaries may flag.
TECH_ALLOWLIST: frozenset[str] = frozenset(
    {
        "api", "apis", "app", "apps", "apk", "auth", "authn", "authz", "backend", "biometric",
        "blog", "blogs", "bookmark", "bookmarks", "browser", "cache", "captcha", "chatbot",
        "checkbox", "checkout", "cli", "cloud", "config", "configs", "cookie", "cookies",
        "cors", "cpu", "crud", "css", "csv", "cta", "darkmode", "dashboard", "dashboards",
        "dataset", "datasets", "debug", "devops", "dns", "docker", "dom", "dropdown",
        "ecommerce", "email", "emails", "emoji", "emojis", "endpoint", "endpoints", "env",
        "faq", "faqs", "favicon", "figma", "fintech", "firebase", "flutter", "frontend",
        "github", "gitlab", "gmail", "google", "gps", "graphql", "gui", "hashtag", "hashtags",
        "hcaptcha", "hero", "hmac", "homepage", "hostname", "html", "http", "https", "icon",
        "icons", "idor", "inbox", "inline", "ios", "ipad", "iphone", "javascript", "jest",
        "json", "jwt", "kanban", "kpis", "kpi", "laravel", "lightbox", "linkedin", "linux",
        "localhost", "login", "logins", "logout", "macos", "markdown", "metadata", "mfa",
        "microservice", "microservices", "modal", "modals", "monorepo", "navbar", "nav",
        "nextjs", "nodejs", "nosql", "oauth", "offline", "onboarding", "online", "openapi",
        "otp", "owasp", "pagination", "passkey", "passkeys", "paypal", "pdf", "pdfs",
        "permalink", "placeholder", "playwright", "plugin", "plugins", "png", "popup",
        "popups", "postgres", "postgresql", "pricing", "promo", "protobuf", "pwa", "pytest",
        "python", "qa", "qrcode", "rbac", "react", "recaptcha", "redis", "refactor", "regex",
        "repo", "repos", "roadmap", "rtl", "saas", "sandbox", "screenshot", "screenshots",
        "scroll", "scrollbar", "sdk", "sdks", "seo", "signup", "signups", "sitemap", "sku",
        "skus", "slack", "snackbar", "softpos", "sql", "sso", "staging", "startup", "stripe",
        "subdomain", "subdomains", "submenu", "supabase", "svg", "sync", "syncing", "tailwind",
        "tech", "template", "testid", "textarea", "thumbnail", "thumbnails", "timezone",
        "timezones", "toggle", "toggles", "token", "tokens", "tooltip", "tooltips", "touchscreen",
        "twitter", "typescript", "ui", "unauthenticated", "unfollow", "uninstalled", "unlabeled",
        "unread", "unverified", "upload", "uploads", "uri", "url", "urls", "username",
        "usernames", "ux", "validator", "vercel", "viewport", "viewports", "vitest", "vpn",
        "wcag", "webapp", "webhook", "webhooks", "webpage", "website", "websites", "whatsapp",
        "widget", "widgets", "wifi", "wiki", "wishlist", "workflow", "workflows", "workspace",
        "workspaces", "wysiwyg", "xhr", "xml", "yaml", "youtube", "zoom",
    }
)

# High-confidence fallback typo pairs if pyspellchecker is unavailable.
COMMON_TYPOS: dict[str, str] = {
    "teh": "the",
    "recieve": "receive",
    "recieved": "received",
    "seperate": "separate",
    "occured": "occurred",
    "occurence": "occurrence",
    "untill": "until",
    "adress": "address",
    "adresses": "addresses",
    "acount": "account",
    "pasword": "password",
    "passowrd": "password",
    "sucess": "success",
    "sucessful": "successful",
    "succesful": "successful",
    "submited": "submitted",
    "cancelation": "cancellation",
    "payemnt": "payment",
    "checkuot": "checkout",
    "welcom": "welcome",
    "wellcome": "welcome",
    "dashbaord": "dashboard",
    "profiel": "profile",
    "setings": "settings",
    "notificaton": "notification",
    "notifcations": "notifications",
    "mesage": "message",
    "mesages": "messages",
    "contiune": "continue",
    "contineu": "continue",
    "avilable": "available",
    "availabe": "available",
    "defualt": "default",
    "requierd": "required",
    "requried": "required",
    "invald": "invalid",
    "unavaliable": "unavailable",
    "erorr": "error",
    "serach": "search",
    "singup": "signup",
    "loging": "logging",
    "delte": "delete",
    "upadte": "update",
    "cretae": "create",
    "mange": "manage",
    "langauge": "language",
    "curreny": "currency",
    "compelte": "complete",
    "procced": "proceed",
    "proccess": "process",
    "enviroment": "environment",
    "goverment": "government",
    "managment": "management",
    "developement": "development",
    "accomodate": "accommodate",
    "definately": "definitely",
    "embarass": "embarrass",
    "independant": "independent",
    "priviledge": "privilege",
    "recomend": "recommend",
    "refered": "referred",
    "relevent": "relevant",
    "tommorow": "tomorrow",
    "calender": "calendar",
}

PLACEHOLDER_PATTERNS: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    ("Lorem ipsum placeholder text", "HIGH", re.compile(r"\blorem\s+ipsum\b|\bdolor\s+sit\s+amet\b", re.IGNORECASE)),
    ("Unresolved template variable", "HIGH", re.compile(r"\{\{\s*[\w.-]+\s*\}\}|%\{\s*[\w.-]+\s*\}|\$\{[\w.-]+\}")),
    ("Raw JS/runtime placeholder leaked in UI", "HIGH", re.compile(r"\[object\s+Object\]|\bNaN\b|\bundefined\b")),
    ("Leftover developer marker (TODO/FIXME/TBD)", "WARNING", re.compile(r"\b(?:TODO|FIXME|TBD|XXX)\b")),
    ("Untranslated dotted i18n key visible in UI", "HIGH", re.compile(r"\b(?:auth|common|errors|labels|pages|home|nav|form|btn|msg|ui|app)\.[a-z0-9_]+(?:\.[a-z0-9_]+)+\b")),
    ("Broken character encoding / mojibake", "WARNING", re.compile(r"\uFFFD|Ã©|Ã¨|Ã |â€™|â€œ|â€\x9d|â€”")),
)

COMMON_TLDS: frozenset[str] = frozenset(
    {
        "com", "org", "net", "io", "co", "dev", "app", "ai", "edu", "gov",
        "uk", "de", "fr", "jp", "au", "ca", "info", "biz", "me", "tv",
        "gg", "xyz", "sh", "cloud", "site", "online", "store", "tech", "local",
    }
)
VALID_DOUBLE_WORDS: frozenset[str] = frozenset({"that that", "had had"})
PROSE_UNDEFINED_RE = re.compile(
    r"(?:\b(?:is|are|was|were|be|becomes?|remains?|considered|deemed)\s+undefined\b"
    r"|\bundefined\s+(?:behavior|behaviour|variable|value|state|error|type|term|concept|in|for|when|if|by|outside)\b)",
    re.IGNORECASE,
)

DOUBLE_WORD_UNICODE_RE = re.compile(r"\b([^\W\d_]{2,})\s+([^\W\d_]{2,})\b", re.UNICODE)
WORD_TOKEN_RE = re.compile(r"\b[a-z]{3,24}\b")
URL_OR_EMAIL_RE = re.compile(r"https?://\S+|\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b")
ARABIC_CHAR_RE = re.compile(r"[\u0600-\u06FF]")
LATIN_CHAR_RE = re.compile(r"[A-Za-z]")
ARABIC_DIACRITICS_RE = re.compile(r"[\u0640\u064B-\u065F\u0670]")

# Standard Arabic proclitic prefixes (conjunctions و/ف, prepositions ب/ك/ل, future س, definite article ال)
ARABIC_PROCLITICS: tuple[str, ...] = (
    "وال", "فال", "بال", "كال", "ولل", "فلل", "لل",
    "وبال", "وفال", "وكال", "وب", "ول", "وك", "وس", "فب", "فل", "فس",
    "ال", "و", "ف", "ب", "ك", "ل", "س",
)
ARABIC_SUFFIXES: tuple[str, ...] = ("ات", "ين", "ون", "ان", "ها", "هم", "كم", "نا", "ته", "تها", "ية", "يه")

# Universal English prose/product/UI vocabulary used to distinguish real untranslated English sentences/titles
# inside RTL (Arabic/Persian/Urdu/Hebrew) screens from valid short brand/spec tokens (e.g. 'Sony PS5 825GB USB-C').
ENGLISH_PROSE_INDICATORS: frozenset[str] = frozenset(
    {
        "with", "and", "for", "from", "the", "without", "built", "in", "on", "to", "of", "by", "or",
        "screen", "classic", "games", "game", "edition", "console", "controller", "controllers",
        "wireless", "digital", "portable", "handheld", "gaming", "headset", "headphones", "speaker",
        "speakers", "adapter", "charger", "charging", "cable", "power", "laptop", "notebook",
        "monitor", "display", "keyboard", "mouse", "camera", "smart", "watch", "phone", "tablet",
        "black", "white", "silver", "gray", "grey", "blue", "red", "gold", "green",
        "used", "new", "refurbished", "original", "bundle", "pack", "kit", "case", "cover",
        "stand", "mount", "battery", "storage", "memory", "card", "drive", "router", "switch",
        "order", "orders", "details", "status", "pending", "processing", "completed", "cancelled",
        "canceled", "delivered", "shipped", "shipping", "payment", "method", "address", "customer",
        "items", "item", "product", "products", "quantity", "subtotal", "discount", "total",
        "summary", "description", "specifications", "warranty", "policy", "terms", "privacy",
        "return", "returns", "request", "support", "account", "profile", "settings", "history",
    }
)

ORDER_VIEW_CONTEXT_RE = re.compile(
    r"(?:/orders?(?:/|$|\?)|order[-_]?detail|orders[-_]?screen|تفاصيل\s*الطلب|طلباتي|قائمة\s*الطلبات|رقم\s*الطلب|\border\s*details?\b|\bmy\s*orders\b|\border\s*summary\b|\border\s*history\b)",
    re.IGNORECASE,
)

BARE_RAW_ORDER_ID_RE = re.compile(
    r"^(?:#\s*\d{1,12}|\d{3,12}|(?:ORD|ORDER|INV|SHP|RET|BK|TKT)[-_# ]?[A-Z0-9-]{2,20}|[0-9a-f]{8}-[0-9a-f-]{4,36})$",
    re.IGNORECASE,
)

LABELED_SHORT_ORDER_ID_RE = re.compile(
    r"^(?:order(?:\s*(?:id|no|number))?|طلب|رقم\s*الطلب)\s*[:#-]?\s*#?[A-Z0-9-]{1,18}$",
    re.IGNORECASE,
)

GENERIC_ORDER_CHROME_RE = re.compile(
    r"^(?:"
    r"تفاصيل\s*الطلب|طلباتي|الطلبات|رقم\s*الطلب|حالة\s*الطلب|الحالة|الإجمالي|المجموع|المبلغ|التاريخ|العنوان|طريقة\s*الدفع|الدفع|الشحن|الكمية|السعر|المنتجات|العناصر|رجوع|عودة|إلغاء|تتبع|عرض\s*التفاصيل"
    r"|قيد\s*الانتظار|قيد\s*المراجعة|قيد\s*التجهيز|قيد\s*التوصيل|تم\s*التوصيل|مكتمل|ملغي|بانتظار\s*الدفع"
    r"|order\s*details?|my\s*orders?|orders?|order\s*id|status|total|subtotal|amount|date|address|payment(?:\s*method)?|shipping|quantity|qty|price|items?|products?|back|cancel|track|view\s*details?"
    r"|pending|processing|shipped|delivered|completed|cancelled|canceled|paid|unpaid"
    r"|[\d,.\s]+(?:\s*(?:ر\.ي|ريال|ر\.س|YER|USD|SAR|AED|EUR|\$))?"
    r"|(?:YER|USD|SAR|\$)\s*[\d,.\s]+"
    r"|\d{4}[-/]\d{1,2}[-/]\d{1,2}(?:\s+\d{1,2}:\d{2}(?::\d{2})?)?"
    r"|\d{1,2}[-/]\d{1,2}[-/]\d{2,4}"
    r")$",
    re.IGNORECASE,
)


SUPPORTED_SPELLCHECK_LANGS: frozenset[str] = frozenset(
    {"en", "es", "fr", "pt", "de", "it", "ru", "ar", "eu", "lv", "nl"}
)


def _normalize_lang(lang: str | None) -> str:
    raw = (lang or "en").strip().lower()
    if not raw or raw == "auto":
        return "auto"
    return raw.split("-")[0].split("_")[0]


def _infer_effective_lang(declared_lang: str, text: str) -> str:
    """Resolve effective UI language ('ar', 'en', etc.), auto-detecting RTL Arabic screens when lang is 'auto' or unset."""
    norm = _normalize_lang(declared_lang)
    ar_count = len(ARABIC_CHAR_RE.findall(text))
    lat_count = len(LATIN_CHAR_RE.findall(text))
    total_alpha = ar_count + lat_count
    if norm == "auto":
        if ar_count >= 12 and (ar_count / max(1, total_alpha)) >= 0.25:
            return "ar"
        return "en"
    return norm


def _arabic_orthographic_variants(stem: str) -> list[str]:
    """Generate standard Alef/Hamza/Ta-Marbuta/Alef-Maqsura variants for Arabic dictionary lookup."""
    variants: list[str] = [stem]
    norm_alef = re.sub(r"[أإآ]", "ا", stem)
    if norm_alef not in variants:
        variants.append(norm_alef)
    for base in list(variants):
        if base.endswith("ة"):
            variants.append(base[:-1] + "ه")
        elif base.endswith("ه"):
            variants.append(base[:-1] + "ة")
        if base.endswith("ى"):
            variants.append(base[:-1] + "ي")
        elif base.endswith("ي"):
            variants.append(base[:-1] + "ى")
    return variants


def _is_valid_arabic_word_with_clitics(word: str, sc: Any) -> bool:
    """Return True if an Arabic word or any valid proclitic/suffix morphological stem is in the dictionary."""
    clean = ARABIC_DIACRITICS_RE.sub("", word).strip()
    if len(clean) <= 2:
        return True
    stems: set[str] = set(_arabic_orthographic_variants(clean))
    for pref in ARABIC_PROCLITICS:
        if clean.startswith(pref) and len(clean) - len(pref) >= 3:
            rem = clean[len(pref) :]
            stems.update(_arabic_orthographic_variants(rem))
            if pref in ("لل", "ولل", "فلل"):
                stems.update(_arabic_orthographic_variants("ال" + rem))
    # Also test stripping common plural/pronominal suffixes on candidate stems
    for st in list(stems):
        for suf in ARABIC_SUFFIXES:
            if st.endswith(suf) and len(st) - len(suf) >= 3:
                root = st[: -len(suf)]
                stems.update(_arabic_orthographic_variants(root))
                if suf == "ات":
                    stems.update(_arabic_orthographic_variants(root + "ة"))
    try:
        return bool(sc.known(stems))
    except Exception:
        return False


def detect_mixed_language_leakage(
    blocks: list[str],
    *,
    target: str,
    effective_lang: str,
    declared_lang: str,
    domain: str = "uiux",
    idx_start: int = 0,
    id_prefix: str = "COPY",
) -> list[Finding]:
    """Detect untranslated dynamic entity titles or UI sentences (e.g. English product titles inside `ar` UI)."""
    findings: list[Finding] = []
    idx = idx_start
    lines: list[str] = []
    for b in blocks:
        for ln in (b or "").splitlines():
            s = URL_OR_EMAIL_RE.sub(" ", ln).strip()
            if s:
                lines.append(s)
    if not lines:
        return findings

    if effective_lang in ("ar", "fa", "ur", "he"):
        leaked_samples: list[str] = []
        for ln in lines:
            for m in re.finditer(r"[A-Za-z][A-Za-z0-9'/-]*(?:\s+[A-Za-z0-9'&/+(),.-]+){2,}", ln):
                phrase = m.group(0).strip(" -.,/|()")
                words = re.findall(r"[A-Za-z]{2,}", phrase)
                if len(words) < 4:
                    continue
                indicator_hits = sum(1 for w in words if w.lower() in ENGLISH_PROSE_INDICATORS)
                lowercase_words = sum(1 for w in words if w.islower() and len(w) >= 3)
                if indicator_hits >= 2 or lowercase_words >= 3:
                    clipped = phrase[:95]
                    if clipped not in leaked_samples:
                        leaked_samples.append(clipped)
                    if len(leaked_samples) >= 5:
                        break
            if len(leaked_samples) >= 5:
                break

        if leaked_samples:
            idx += 1
            preview = "; ".join(f"'{s}'" for s in leaked_samples[:3])
            findings.append(
                Finding(
                    id=f"{id_prefix}-L10N-{idx:03d}",
                    domain=domain,
                    engine="copy_spelling",
                    title=f"Untranslated English dynamic text/entity rendered in Arabic UI ({len(leaked_samples)} item(s))",
                    severity="HIGH",
                    status="FAIL",
                    target=target,
                    expected="Dynamic product/entity titles and status labels render in the active Arabic (`ar`) locale.",
                    actual=f"English descriptive text leaked inside Arabic view: {preview}",
                    remediation="Bind localized Arabic fields (e.g. `name_ar` / `title_ar` / translated order snapshot title) instead of falling back to English strings when active locale is `ar`.",
                )
            )
    elif _normalize_lang(declared_lang) == "en":
        combined = "\n".join(lines)
        ar_c = len(ARABIC_CHAR_RE.findall(combined))
        lat_c = len(LATIN_CHAR_RE.findall(combined))
        if (ar_c / max(1, ar_c + lat_c)) < 0.25:
            rtl_leaks: list[str] = []
            for ln in lines:
                for m in re.finditer(r"[\u0600-\u06FF]{2,}(?:\s+[\u0600-\u06FF0-9،.-]{2,}){2,}", ln):
                    sample = m.group(0).strip()[:90]
                    if sample not in rtl_leaks:
                        rtl_leaks.append(sample)
                    if len(rtl_leaks) >= 4:
                        break
            if rtl_leaks:
                idx += 1
                findings.append(
                    Finding(
                        id=f"{id_prefix}-L10N-{idx:03d}",
                        domain=domain,
                        engine="copy_spelling",
                        title=f"Untranslated Arabic/RTL dynamic text rendered in English UI ({len(rtl_leaks)} item(s))",
                        severity="HIGH",
                        status="FAIL",
                        target=target,
                        expected="Dynamic entity titles and UI copy render in English when `<html lang='en'>` is active.",
                        actual=f"RTL text leaked inside English view: {'; '.join(repr(x) for x in rtl_leaks[:3])}",
                        remediation="Render the English localized field (`name_en` / `title_en`) when active locale is `en`.",
                    )
                )
    return findings


def detect_low_information_scent_ux(
    blocks: list[str],
    *,
    target: str,
    domain: str = "uiux",
    idx_start: int = 0,
    id_prefix: str = "COPY",
) -> list[Finding]:
    """Product-Sense UX Critic: flag Order/Transaction views showing bare raw IDs without contextual prose or merged item summaries."""
    findings: list[Finding] = []
    lines = [ln.strip() for b in blocks for ln in (b or "").splitlines() if ln and ln.strip()]
    if not lines:
        return findings

    header_blob = target + "\n" + "\n".join(lines[:14])
    if not ORDER_VIEW_CONTEXT_RE.search(header_blob):
        return findings

    bare_id_samples: list[str] = []
    labeled_id_samples: list[str] = []
    descriptive_item_lines: list[str] = []

    for ln in lines:
        if len(ln) > 140:
            descriptive_item_lines.append(ln)
            continue
        if BARE_RAW_ORDER_ID_RE.match(ln):
            bare_id_samples.append(ln)
            continue
        if LABELED_SHORT_ORDER_ID_RE.match(ln):
            labeled_id_samples.append(ln)
            continue
        if GENERIC_ORDER_CHROME_RE.match(ln):
            continue
        # Count meaningful words (excluding pure numbers/symbols) to see if human-readable product/item summary exists
        words = re.findall(r"[^\W\d_]{2,}", ln, flags=re.UNICODE)
        if len(words) >= 2 and len(ln) >= 8:
            descriptive_item_lines.append(ln)

    has_bare_isolated_id = bool(bare_id_samples)
    missing_item_summary = bool((bare_id_samples or labeled_id_samples) and len(descriptive_item_lines) == 0)

    if has_bare_isolated_id or missing_item_summary:
        sample_id = (bare_id_samples or labeled_id_samples)[0]
        reasons: list[str] = []
        if has_bare_isolated_id:
            reasons.append(f"raw identifier '{sample_id}' is displayed as an isolated token instead of a contextual sentence/paragraph")
        if missing_item_summary:
            reasons.append("no merged product/item name summary is shown alongside the order reference")
        findings.append(
            Finding(
                id=f"{id_prefix}-UX-SCENT-{idx_start + 1:03d}",
                domain=domain,
                engine="copy_spelling",
                title="Low UX information scent: Order view displays raw Order ID without contextual paragraph or merged product summary",
                severity="HIGH",
                status="FAIL",
                target=target,
                expected="Order cards/headers format the Order ID inside a readable paragraph and display a concise merged summary of ordered product names.",
                actual="; ".join(reasons).capitalize() + ".",
                remediation="Format the order header as a descriptive paragraph (e.g. 'Order #1042 • Placed on ...') and display a merged product summary line (e.g. 'PlayStation 5 + 2 items') so users recognize orders without memorizing IDs.",
            )
        )
    return findings


def _get_spellchecker(lang: str = "en") -> Any:
    norm = _normalize_lang(lang)
    if norm not in SUPPORTED_SPELLCHECK_LANGS:
        return None
    try:
        from spellchecker import SpellChecker

        sc = SpellChecker(language=norm, distance=1)
        if norm == "en":
            sc.word_frequency.load_words(TECH_ALLOWLIST)
        return sc
    except Exception:
        return None


def analyze_text_blocks(
    blocks: list[str],
    *,
    target: str,
    domain: str = "uiux",
    lang: str = "en",
    extra_allowlist: set[str] | None = None,
    idx_start: int = 0,
    id_prefix: str = "COPY",
) -> list[Finding]:
    """Analyze visible UI text blocks for spelling mistakes, placeholders, i18n leaks, and copy defects."""
    findings: list[Finding] = []
    idx = idx_start
    combined = "\n".join(b.strip() for b in blocks if b and b.strip())
    if not combined:
        return findings

    # 1. Structural placeholder / localization / encoding leaks
    seen_struct: set[tuple[str, str]] = set()
    for label, sev, pat in PLACEHOLDER_PATTERNS:
        for m in pat.finditer(combined):
            sample = m.group(0)[:80]
            if label == "Untranslated dotted i18n key visible in UI":
                if sample.rsplit(".", 1)[-1].lower() in COMMON_TLDS:
                    continue
            if sample == "undefined":
                ctx_window = combined[max(0, m.start() - 24) : min(len(combined), m.end() + 24)]
                if PROSE_UNDEFINED_RE.search(ctx_window):
                    continue
            key = (label, sample.lower())
            if key in seen_struct:
                continue
            seen_struct.add(key)
            idx += 1
            findings.append(
                Finding(
                    id=f"{id_prefix}-{idx:03d}",
                    domain=domain,
                    engine="copy_spelling",
                    title=f"{label}: '{sample}'",
                    severity=sev,
                    status="FAIL",
                    target=target,
                    expected="Clean, localized, production-ready user-facing copy.",
                    actual=f"Detected '{sample}' in visible UI text.",
                    remediation="Replace placeholder/template/untranslated key with proper localized user copy.",
                )
            )
            if len(seen_struct) >= 15:
                break

    # 2. Duplicate consecutive words ("the the", "click click", "في في") — excluding capitalized brand names ("JIE JIE", "Miu Miu")
    seen_dups: set[str] = set()
    for m in DOUBLE_WORD_UNICODE_RE.finditer(combined):
        w1, w2 = m.group(1), m.group(2)
        if w1.lower() != w2.lower():
            continue
        # Skip ALL-CAPS brand/acronym repeats ('JIE JIE') and Title-Case proper-noun pairs ('Miu Miu')
        if (w1.isupper() and w2.isupper()) or (w1[0].isupper() and w2[0].isupper()):
            continue
        dup = f"{w1.lower()} {w2.lower()}"
        if dup in VALID_DOUBLE_WORDS or dup in seen_dups:
            continue
        seen_dups.add(dup)
        idx += 1
        phrase_raw = f"{w1} {w2}"
        findings.append(
            Finding(
                id=f"{id_prefix}-{idx:03d}",
                domain=domain,
                engine="copy_spelling",
                title=f"Duplicate consecutive word: '{phrase_raw}'",
                severity="WARNING",
                status="FAIL",
                target=target,
                expected="No repeated consecutive words in UI copy.",
                actual=f"Observed repeated phrase '{phrase_raw}'.",
                remediation=f"Remove duplicate word in '{phrase_raw}'.",
            )
        )

    # 3. Spelling check on cleaned prose (with Arabic proclitic/morphological normalization!)
    norm_lang = _infer_effective_lang(lang, combined)
    cleaned = URL_OR_EMAIL_RE.sub(" ", combined)
    allow = set(TECH_ALLOWLIST) | {w.lower() for w in (extra_allowlist or set())}
    sc = _get_spellchecker(norm_lang)

    candidate_words: list[str] = []
    seen_words: set[str] = set()
    if norm_lang == "en" or sc is not None:
        for raw_tok in re.findall(r"[^\W\d_](?:[^\W\d_]|['-]){2,24}", cleaned, flags=re.UNICODE):
            if not raw_tok.isascii() and norm_lang == "en":
                continue
            if raw_tok.isascii() and norm_lang == "ar":
                continue
            if raw_tok.isupper():
                continue
            if any(c.isupper() for c in raw_tok[1:]):  # CamelCase
                continue
            if "'" in raw_tok or "-" in raw_tok:
                continue
            low = raw_tok.lower()
            if low in allow or low in seen_words:
                continue
            if raw_tok[0].isupper() and (norm_lang != "en" or low not in COMMON_TYPOS):
                continue
            seen_words.add(low)
            candidate_words.append(low)

    misspelled: list[tuple[str, str]] = []
    if sc is not None:
        unknown = sc.unknown(candidate_words)
        for w in candidate_words:
            if norm_lang == "en" and w in COMMON_TYPOS:
                misspelled.append((w, COMMON_TYPOS[w]))
            elif w in unknown and len(w) >= 4:
                if norm_lang == "ar" and _is_valid_arabic_word_with_clitics(w, sc):
                    continue
                suggestion = sc.correction(w)
                if not suggestion or suggestion == w:
                    continue
                # Never suggest stripping a valid Arabic proclitic ('والمنتجات' -> 'المنتجات') as a spelling error!
                if norm_lang == "ar" and len(w) == len(suggestion) + 1 and w[0] in "وفبكلس" and w[1:] == suggestion:
                    continue
                misspelled.append((w, suggestion))
    elif norm_lang == "en":
        for w in candidate_words:
            if w in COMMON_TYPOS:
                misspelled.append((w, COMMON_TYPOS[w]))

    # Deduplicate & cap per page so reports stay crisp
    reported_typos: list[tuple[str, str]] = []
    seen_typo_keys: set[str] = set()
    for wrong, right in misspelled:
        if wrong not in seen_typo_keys:
            seen_typo_keys.add(wrong)
            reported_typos.append((wrong, right))

    if reported_typos:
        idx += 1
        preview = ", ".join(f"'{w}' -> '{r}'" for w, r in reported_typos[:10])
        findings.append(
            Finding(
                id=f"{id_prefix}-{idx:03d}",
                domain=domain,
                engine="copy_spelling",
                title=f"Spelling issues detected ({len(reported_typos)} word(s))",
                severity="HIGH" if len(reported_typos) >= 3 else "WARNING",
                status="FAIL",
                target=target,
                expected="Visible UI text is free of spelling errors.",
                actual=f"Potential typos: {preview}",
                remediation="Review and correct the misspelled user-facing words.",
                meta={"typos": [{"word": w, "suggestion": r} for w, r in reported_typos[:25]]},
            )
        )

    # 4. Mixed-Language Dynamic Entity Leakage (e.g. English product titles rendered inside `ar` UI)
    l10n_hits = detect_mixed_language_leakage(
        blocks,
        target=target,
        effective_lang=norm_lang,
        declared_lang=lang,
        domain=domain,
        idx_start=idx,
        id_prefix=id_prefix,
    )
    idx += len(l10n_hits)
    findings.extend(l10n_hits)

    # 5. Product-Sense UX Information Scent (bare raw Order IDs without contextual paragraph or merged product summary)
    scent_hits = detect_low_information_scent_ux(
        blocks,
        target=target,
        domain=domain,
        idx_start=idx,
        id_prefix=id_prefix,
    )
    idx += len(scent_hits)
    findings.extend(scent_hits)

    return findings


def run_copy_audit_on_project(
    project_dir: Path,
    *,
    run_dir: Path | None = None,
    extra_allowlist: set[str] | None = None,
) -> dict[str, Any]:
    """Audit visible text from all discovered web snapshots and mobile screens in a QA project."""
    out_dir = run_dir or create_run_dir(project_dir)
    findings: list[dict[str, Any]] = []
    idx = 0
    pages_audited = 0

    # Web snapshots
    for snap_path in sorted((project_dir / "discovery" / "ui-snapshots").glob("*.json")):
        snap = json.loads(snap_path.read_text(encoding="utf-8"))
        blocks: list[str] = []
        if snap.get("title"):
            blocks.append(str(snap["title"]))
        if snap.get("visibleText"):
            blocks.append(str(snap["visibleText"]))
        for h in snap.get("headings", []):
            if h.get("text"):
                blocks.append(str(h["text"]))
        for b in snap.get("buttons", []):
            if b.get("text"):
                blocks.append(str(b["text"]))
        for form in snap.get("forms", []):
            for fld in form.get("fields", []):
                if fld.get("label"):
                    blocks.append(str(fld["label"]))
        hits = analyze_text_blocks(
            blocks,
            target=str(snap.get("url") or snap_path.name),
            domain="uiux",
            lang=str(snap.get("lang") or "en"),
            extra_allowlist=extra_allowlist,
            idx_start=idx,
        )
        idx += len(hits)
        findings.extend(f.to_dict() for f in hits)
        pages_audited += 1

    # Mobile screens (if Android APK discovery ran) — use lang="auto" so RTL/Arabic mobile screens auto-detect accurately
    for mob_path in sorted((project_dir / "discovery" / "mobile-screens").glob("*.json")):
        scr = json.loads(mob_path.read_text(encoding="utf-8"))
        blocks = [str(t) for t in scr.get("visibleTexts", []) if t]
        hits = analyze_text_blocks(
            blocks,
            target=str(scr.get("activity") or mob_path.stem),
            domain="uiux",
            lang="auto",
            extra_allowlist=extra_allowlist,
            idx_start=idx,
        )
        idx += len(hits)
        findings.extend(f.to_dict() for f in hits)
        pages_audited += 1

    if not findings:
        findings.append(
            Finding(
                id="COPY-000",
                domain="uiux",
                engine="copy_spelling",
                title=f"Copy & spelling audit clean across {pages_audited} page(s)/screen(s)",
                severity="INFO",
                status="PASS",
                target=project_dir.name,
                actual="0 spelling errors, placeholder leaks, or untranslated i18n keys detected.",
            ).to_dict()
        )

    payload = make_engine_payload(
        engine="copy_spelling",
        domain="uiux",
        target=project_dir.name,
        findings=findings,
        extra={"pagesAudited": pages_audited},
    )
    (out_dir / "copy-results.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return payload
