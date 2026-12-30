"""Surface boundary isolation (User View vs. Admin Dashboard) & Dynamic Route-Template Fingerprinting.

Prevents two major classes of QA engine failures across arbitrary web applications:
  1. Admin vs. Customer Surface Bleeding: keeps Dashboard crawls/audits strictly inside the dashboard
     origin/path prefix (e.g. `/admin/*`) and keeps User/Customer crawls/audits strictly outside it,
     even when `dashboardUrl` was given as a deep landing route like `https://example.com/admin/dashboard`.
  2. Repetitive N×Page Template Explosion: normalizes parameterized sibling routes (e.g. `/ar/product/<slug-1>`
     .. `/ar/product/<slug-20>`, `/category/<slug>`, `/orders/<id>`) into canonical route templates while
     preserving all distinct top-level modules (`/ar/cart`, `/ar/wishlist`, `/admin/orders`, `/admin/users`).
"""

from __future__ import annotations

import re
from urllib.parse import urlparse

LOCALE_SEGMENTS: frozenset[str] = frozenset(
    {"ar", "en", "fr", "es", "de", "tr", "ru", "zh", "ja", "ko", "pt", "it", "nl", "hi", "ur", "fa", "he", "id", "ms"}
)

UUID_OR_HEX_RE = re.compile(
    r"^(?:[0-9]+|[0-9a-f]{8,}|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$",
    re.IGNORECASE,
)

# Multi-word slug (`sony-playstation-5-...`) or slug ending with random short ID (`...-X4nNy`, `...-2YBTD`)
DYNAMIC_SLUG_RE = re.compile(
    r"^(?:[\w%]+-[\w%]+-[\w%-]+|[\w%-]+-[A-Za-z0-9]{4,8})$"
)


def _split_segments(path: str) -> list[str]:
    return [s for s in (path or "/").strip("/").split("/") if s]


def is_locale_segment(seg: str) -> bool:
    s = seg.lower()
    if s in LOCALE_SEGMENTS:
        return True
    return bool(re.match(r"^[a-z]{2}(?:-[a-z]{2})?$", s)) and s not in {"js", "ui", "db", "me", "my", "go", "ai"}


def dashboard_scope_prefix(base_url: str, dashboard_url: str) -> tuple[str, str]:
    """Return `(dashboard_netloc, dashboard_path_root)` defining the admin/dashboard boundary.

    Example:
      base_url      = 'https://shop.example.com/'
      dashboard_url = 'https://shop.example.com/admin/dashboard'
      -> ('shop.example.com', '/admin')

      base_url      = 'https://shop.example.com/'
      dashboard_url = 'https://admin.example.com/overview'
      -> ('admin.example.com', '/')
    """
    if not dashboard_url:
        return ("", "")
    d_parsed = urlparse(dashboard_url.strip())
    b_parsed = urlparse(base_url.strip()) if base_url else None
    d_host = d_parsed.netloc.lower()
    b_host = b_parsed.netloc.lower() if b_parsed else ""

    if not d_host:
        return ("", "")
    if b_host and d_host != b_host:
        return (d_host, "/")

    segs = _split_segments(d_parsed.path)
    if not segs:
        return (d_host, "/")
    if len(segs) >= 2 and is_locale_segment(segs[0]):
        return (d_host, f"/{segs[0]}/{segs[1]}")
    return (d_host, f"/{segs[0]}")


def is_dashboard_url(url: str, base_url: str, dashboard_url: str) -> bool:
    """Return True if `url` belongs to the Admin/Operator Dashboard surface rather than the Customer/User surface."""
    if not url or not dashboard_url:
        return False
    d_host, d_prefix = dashboard_scope_prefix(base_url, dashboard_url)
    if not d_host:
        return False
    u_parsed = urlparse(url.strip())
    u_host = u_parsed.netloc.lower()
    if u_host and u_host != d_host:
        return False
    if d_prefix == "/":
        b_host = urlparse(base_url.strip()).netloc.lower() if base_url else ""
        return d_host != b_host

    u_path = "/" + "/".join(_split_segments(u_parsed.path))
    # Also match locale-prefixed variant (e.g. `/ar/admin/...` when prefix is `/admin`)
    u_segs = _split_segments(u_parsed.path)
    if u_segs and is_locale_segment(u_segs[0]):
        stripped_locale_path = "/" + "/".join(u_segs[1:])
        if stripped_locale_path == d_prefix or stripped_locale_path.startswith(d_prefix + "/"):
            return True
    return u_path == d_prefix or u_path.startswith(d_prefix + "/")


def route_template_key(url: str, *, sibling_parent_counts: dict[str, int] | None = None) -> str:
    """Compute a universal structural template key for `url` without project-specific hardcoding.

    Preserves distinct top-level modules (`/ar/wishlist`, `/ar/cart`, `/admin/products`, `/admin/orders`)
    while collapsing parameterized detail/category routes (`/ar/product/<slug>`, `/ar/category/<slug>`, `/orders/42`).
    """
    parsed = urlparse(url)
    segs = _split_segments(parsed.path)
    if not segs:
        return "/"

    # Determine where functional module depth starts (skip leading locale segment or single leading admin root)
    start_idx = 1 if (len(segs) >= 2 and is_locale_segment(segs[0])) else 0
    if len(segs) - start_idx >= 2 and segs[start_idx].lower() in {
        "admin", "dashboard", "portal", "manage", "cms", "backoffice", "console", "panel"
    }:
        module_root_idx = start_idx + 1
    else:
        module_root_idx = start_idx

    norm_segs: list[str] = []
    for idx, seg in enumerate(segs):
        if idx <= module_root_idx:
            # Top-level module segment (e.g. `ar`, `wishlist`, `cart`, `admin`, `products`) -> keep verbatim unless numeric/UUID
            if idx > start_idx and UUID_OR_HEX_RE.match(seg):
                norm_segs.append(":id")
            else:
                norm_segs.append(seg.lower())
            continue

        # Deeper segment (`idx > module_root_idx`, e.g. `/ar/product/<seg>` or `/ar/category/<seg>` or `/admin/orders/<id>/edit`)
        is_action_word = seg.lower() in {
            "create", "new", "edit", "settings", "export", "import", "login", "register",
            "checkout", "addresses", "profile", "security", "password", "general", "orders", "returns",
        }
        if UUID_OR_HEX_RE.match(seg):
            norm_segs.append(":id")
        elif not is_action_word and idx == module_root_idx + 1 and segs[module_root_idx].lower() in {
            "category", "categories", "collection", "collections",
            "brand", "brands", "tag", "tags", "deal", "deals", "page", "pages", "store", "vendor",
        }:
            norm_segs.append(":param")
        elif DYNAMIC_SLUG_RE.match(seg) or len(seg) > 28 or (
            not is_action_word
            and idx == module_root_idx + 1
            and segs[module_root_idx].lower() in {"product", "products", "item", "items", "post", "posts", "article", "articles", "blog"}
        ):
            norm_segs.append(":slug")
        else:
            parent_key = "/" + "/".join(norm_segs)
            if not is_action_word and sibling_parent_counts is not None:
                prev = sibling_parent_counts.get(parent_key, 0)
                sibling_parent_counts[parent_key] = prev + 1
                if prev >= 1:
                    norm_segs.append(":param")
                    continue
            norm_segs.append(seg.lower())

    return "/" + "/".join(norm_segs)
