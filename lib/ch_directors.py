"""Companies House officers lookup — picks the primary active director."""
import re
import time
import itertools
import requests
from requests.auth import HTTPBasicAuth


TITLES = {"dr", "mr", "mrs", "ms", "miss", "prof", "sir", "dame", "lord", "lady"}


class CHKeyPool:
    """Round-robins through multiple Companies House API keys."""

    def __init__(self, keys):
        keys = [k for k in keys if k]
        if not keys:
            raise RuntimeError("No Companies House API keys configured")
        self._cycle = itertools.cycle(keys)
        self.count = len(keys)

    def next(self):
        return next(self._cycle)


def _strip_titles(name):
    tokens = [t for t in re.split(r"\s+", name.strip()) if t]
    out = []
    for t in tokens:
        clean = t.rstrip(".").lower()
        if clean in TITLES:
            continue
        out.append(t)
    return " ".join(out)


def parse_name(raw):
    """Return (first, last, full) from a Companies House name string.

    Handles:
      "SMITH, John Michael"  -> ("John", "Smith", "John Smith")
      "SMITH, John"          -> ("John", "Smith", "John Smith")
      "Dr John SMITH"        -> ("John", "Smith", "John Smith")
    """
    if not raw:
        return None, None, None
    raw = raw.strip()
    if "," in raw:
        last, rest = raw.split(",", 1)
        last = _strip_titles(last).strip()
        rest = _strip_titles(rest).strip()
        first_parts = rest.split()
        first = first_parts[0] if first_parts else ""
    else:
        cleaned = _strip_titles(raw)
        parts = cleaned.split()
        if len(parts) < 2:
            return None, None, None
        # assume surname is last ALL-CAPS token, else last token
        surname_idx = None
        for i in range(len(parts) - 1, -1, -1):
            if parts[i].isupper() and len(parts[i]) > 1:
                surname_idx = i
                break
        if surname_idx is None:
            surname_idx = len(parts) - 1
        last = parts[surname_idx]
        first = parts[0] if surname_idx != 0 else parts[1]

    first = first.capitalize()
    last = last.capitalize() if last.isupper() else last.title()
    if not first or not last:
        return None, None, None
    return first, last, f"{first} {last}"


def fetch_officers(company_number, key_pool, max_retries=3):
    url = f"https://api.company-information.service.gov.uk/company/{company_number}/officers"
    last_err = None
    for attempt in range(max_retries):
        key = key_pool.next()
        try:
            r = requests.get(url, auth=HTTPBasicAuth(key, ""), timeout=15,
                             params={"items_per_page": 100})
            if r.status_code == 429:
                time.sleep(2 ** attempt)
                continue
            if r.status_code == 404:
                return None
            r.raise_for_status()
            return r.json()
        except requests.RequestException as e:
            last_err = e
            time.sleep(1 + attempt)
    raise RuntimeError(f"CH officers fetch failed for {company_number}: {last_err}")


def get_primary_director(company_number, key_pool):
    """Return the earliest-appointed, still-active director as a dict, or None."""
    data = fetch_officers(company_number, key_pool)
    if not data:
        return None
    items = data.get("items") or []
    actives = []
    for it in items:
        role = (it.get("officer_role") or "").lower()
        if "director" not in role:
            continue
        if it.get("resigned_on"):
            continue
        actives.append(it)
    if not actives:
        return None
    actives.sort(key=lambda x: x.get("appointed_on") or "9999-99-99")
    primary = actives[0]
    first, last, full = parse_name(primary.get("name", ""))
    if not first or not last:
        return None
    officer_id = ""
    links = primary.get("links") or {}
    off_link = links.get("officer", {}) or {}
    appt = off_link.get("appointments") or ""
    m = re.search(r"/officers/([^/]+)/", appt)
    if m:
        officer_id = m.group(1)
    return {
        "first_name": first,
        "last_name": last,
        "full_name": full,
        "appointed_date": primary.get("appointed_on", ""),
        "officer_id": officer_id,
    }
