"""Generate email candidates in UK SMB frequency order."""


def generate_candidates(first, last, domain):
    first = (first or "").lower().strip()
    last = (last or "").lower().strip()
    domain = (domain or "").lower().strip()
    if not (first and last and domain):
        return []
    candidates = [
        f"{first}.{last}@{domain}",
        f"{first}@{domain}",
        f"{first[0]}.{last}@{domain}",
        f"{first}{last}@{domain}",
        f"{first[0]}{last}@{domain}",
        f"{last}@{domain}",
    ]
    seen = set()
    out = []
    for c in candidates:
        if c not in seen:
            seen.add(c)
            out.append(c)
    return out
