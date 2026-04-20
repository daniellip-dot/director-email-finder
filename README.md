# director-email-finder

Finds work emails for the primary active director of UK limited companies.

Input: CSV with `company_number`, `company_name`, `domain` (output of `domain-finder` or `sector-classifier`; `email_from_snippet` column optional).

Output: input columns + `director_first_name`, `director_last_name`, `director_full_name`, `director_appointed_date`, `email`, `email_source`, `email_verification_status`, `email_confidence`.

## Cascade (stops at first win)

1. **Snippet** — reuse `email_from_snippet` from input if it matches director's name (FREE).
2. **Website scrape** — scan `/contact`, `/team` etc. for director's name near an email (FREE).
3. **Pattern guess + verify** — generate 6 candidates in UK SMB frequency order, verify via MillionVerifier, stop at first `valid` (PAID — ~£0.00024/check).
4. **Anymail Finder** — paid fallback, charges only on hit (~£0.024/hit).
5. **Generic inbox fallback** — `info@`, `contact@` captured earlier (LOW confidence).
6. **Final verify** — MillionVerifier one final check.

Expected spend: **~£5–7 per 1,000 companies**.

## Setup

```
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env      # fill in API keys
```

### API keys

- 4× Companies House (free tier, 600 requests / 5 min each) — https://developer.company-information.service.gov.uk/
- MillionVerifier — https://www.millionverifier.com/
- Anymail Finder — https://anymailfinder.com/

## Commands

```
python3 director_email_finder.py run --input companies.csv [--output results.csv] [--workers 5] [--limit N] [--dry-run]
python3 director_email_finder.py status
python3 director_email_finder.py export --output results.csv
python3 director_email_finder.py retry-failed
python3 director_email_finder.py cost-summary
```

- `--dry-run` skips MillionVerifier and Anymail Finder (free tiers only).
- `--limit N` processes first N rows (resume from SQLite still applies).
- Resumable: writes to SQLite after every company, so re-running skips done rows.

## Output

SQLite database at `./data/emails.db` (configurable via `DB_PATH`). Use `export` to produce a CSV.

## Deploy (pe-pipeline server)

Lives in `/opt/director-email-finder/`. Completely isolated from `/opt/domain-finder/`, `/opt/tailored-email-outreach/`, `/opt/sector-classifier/`, `/opt/pipeline/`, `/root/companies-datascrape/`.

## Notes

- No emails are sent. Verification only (SMTP probe via MillionVerifier).
- Pattern guessing stops at the first `valid` result — no wasted verifications.
- `catch_all` results are kept as MEDIUM confidence (domain accepts anything — can't prove the mailbox exists).
