"""Anymail Finder wrapper — charges only on successful hits."""
import time
import requests

AF_URL = "https://api.anymailfinder.com/v5.1/find-email/person"
# ~$0.03 per successful hit; ~0.79 USD→GBP → £0.024.
AF_COST_GBP = 0.024


def find_email(first, last, domain, api_key, timeout=20, max_retries=3):
    """Return {'email', 'status': 'verified|risky|not_found', 'cost_gbp'} or None."""
    full_name = f"{first} {last}".strip()
    if not (full_name and domain and api_key):
        return None
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    body = {"domain": domain, "full_name": full_name}

    for attempt in range(max_retries):
        try:
            r = requests.post(AF_URL, headers=headers, json=body, timeout=timeout)
        except requests.RequestException as e:
            if attempt == max_retries - 1:
                return {"email": None, "status": "error",
                        "cost_gbp": 0.0, "error": str(e)}
            time.sleep(1 + attempt)
            continue

        if r.status_code == 429:
            time.sleep(2 ** attempt)
            continue
        if r.status_code == 404:
            return {"email": None, "status": "not_found", "cost_gbp": 0.0}
        if r.status_code == 402 or r.status_code == 403:
            return {"email": None, "status": "error", "cost_gbp": 0.0,
                    "error": f"AF http {r.status_code}"}

        try:
            data = r.json()
        except ValueError:
            return {"email": None, "status": "error", "cost_gbp": 0.0,
                    "error": "bad json"}

        if r.status_code == 200:
            results = data.get("results") or {}
            email = results.get("email")
            validation = (results.get("validation") or "").lower()
            if email:
                status = "verified" if validation == "verified" else "risky"
                return {"email": email, "status": status, "cost_gbp": AF_COST_GBP}
            return {"email": None, "status": "not_found", "cost_gbp": 0.0}

        return {"email": None, "status": "error", "cost_gbp": 0.0,
                "error": f"AF http {r.status_code}"}

    return {"email": None, "status": "error", "cost_gbp": 0.0,
            "error": "rate limited"}
