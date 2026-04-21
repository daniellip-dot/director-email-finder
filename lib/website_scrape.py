"""Scrape contact/team pages for a director's email."""
import re
import requests
from bs4 import BeautifulSoup


PATHS = [
    "/contact", "/contact-us", "/about", "/about-us", "/team",
    "/our-team", "/people", "/meet-the-team", "/leadership", "/directors",
]

GENERIC_LOCALS = ("info", "contact", "hello", "enquiries", "enquiry", "sales", "admin", "office")

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")

HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; research bot)",
    "Accept": "text/html,application/xhtml+xml",
}


def _normalize_domain(domain):
    d = domain.strip().lower()
    d = re.sub(r"^https?://", "", d)
    d = d.split("/", 1)[0]
    return d.lstrip("www.") if d.startswith("www.") else d


def _fetch(url, timeout=5):
    try:
        r = requests.get(url, headers=HEADERS, timeout=timeout, allow_redirects=True)
        if r.status_code != 200:
            return None
        ctype = r.headers.get("Content-Type", "")
        if "html" not in ctype and "text" not in ctype:
            return None
        return r.text
    except requests.RequestException:
        return None


def _extract_text(html):
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    return soup.get_text(" ", strip=True)


def _collect_pages(domain):
    """Try https first, fall back to http. Return up to 3 page texts."""
    d = _normalize_domain(domain)
    texts = []
    for scheme in ("https://", "http://"):
        for path in PATHS:
            if len(texts) >= 3:
                return texts
            html = _fetch(f"{scheme}{d}{path}")
            if not html:
                continue
            txt = _extract_text(html)
            if len(txt) >= 500:
                texts.append((path, txt))
        if texts:
            return texts
    return texts


def _emails_near_name(text, name, window=100):
    """Return emails found within `window` chars of any case-insensitive hit of `name`."""
    out = []
    if not name:
        return out
    pattern = re.compile(re.escape(name), re.IGNORECASE)
    for m in pattern.finditer(text):
        start = max(0, m.start() - window)
        end = min(len(text), m.end() + window)
        for em in EMAIL_RE.findall(text[start:end]):
            out.append(em)
    return out


def _local_matches_director(local, first, last):
    l = local.lower()
    f = (first or "").lower()
    la = (last or "").lower()
    if not (f and la):
        return False
    candidates = {
        f"{f}.{la}", f"{f}{la}", f"{f[0]}.{la}", f"{f[0]}{la}",
        f"{la}.{f}", f"{f}", f"{la}",
    }
    return l in candidates


def find_director_email(first, last, domain):
    """Return {email, confidence, source_path} or None.

    Only two outcomes:
      HIGH — local-part matches the director's name (on the company domain)
      LOW  — generic inbox on the company domain (fallback only)
    Any other email (e.g. a different person's name near the director) is dropped.
    """
    d = _normalize_domain(domain)
    pages = _collect_pages(d)
    if not pages:
        return None

    combined = "\n\n".join(txt for _, txt in pages)
    all_emails = EMAIL_RE.findall(combined)

    def _on_domain(em):
        _, _, emdom = em.partition("@")
        return d in emdom.lower()

    on_domain_emails = [e for e in all_emails if _on_domain(e)]

    # Priority 1 (HIGH): on-domain email whose local-part matches the director
    for em in on_domain_emails:
        local = em.split("@", 1)[0]
        if _local_matches_director(local, first, last):
            return {"email": em, "confidence": "HIGH",
                    "source_path": pages[0][0]}

    # Priority 2 (LOW fallback): generic inbox on domain
    for em in on_domain_emails:
        local = em.split("@", 1)[0].lower()
        if local in GENERIC_LOCALS:
            return {"email": em, "confidence": "LOW",
                    "source_path": pages[0][0]}

    return None
