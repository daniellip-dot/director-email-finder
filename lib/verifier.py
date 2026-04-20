"""MillionVerifier wrapper — single email verification."""
import requests

MV_URL = "https://api.millionverifier.com/api/v3/"
# $0.29 per 1000 checks; ~0.79 USD→GBP → £0.000229 per check. Round conservatively.
MV_COST_GBP = 0.00024


def verify_email(email, api_key, timeout=15):
    """Return {'status': 'valid|catch_all|invalid|error', 'raw': {...}}."""
    try:
        r = requests.get(MV_URL, params={
            "api": api_key, "email": email, "timeout": 10,
        }, timeout=timeout)
        r.raise_for_status()
        data = r.json()
    except requests.RequestException as e:
        return {"status": "error", "raw": {"error": str(e)}}
    except ValueError as e:
        return {"status": "error", "raw": {"error": f"bad json: {e}"}}

    result = (data.get("result") or "").lower()
    mapping = {
        "ok": "valid",
        "valid": "valid",
        "catch_all": "catch_all",
        "catchall": "catch_all",
        "invalid": "invalid",
        "disposable": "invalid",
        "unknown": "error",
        "error": "error",
    }
    return {"status": mapping.get(result, "error"), "raw": data}
