#!/usr/bin/env python3
"""Director email finder — CLI entrypoint.

Pipeline per company:
  1. Pull primary active director from Companies House
  2. (optional) Use snippet email from input CSV if director-matched
  3. Website scrape for director's email
  4. Pattern guess + MillionVerifier (stop at first 'valid')
  5. Anymail Finder fallback
  6. Verify final email via MillionVerifier
"""
import argparse
import csv
import json
import os
import re
import sqlite3
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from dotenv import load_dotenv
from tqdm import tqdm

from lib.ch_directors import CHKeyPool, get_primary_director
from lib.website_scrape import find_director_email
from lib.pattern_guess import generate_candidates
from lib.verifier import verify_email, MV_COST_GBP
from lib.anymail import find_email as anymail_find, AF_COST_GBP


SCHEMA_PATH = Path(__file__).parent / "schema.sql"
ROOT = Path(__file__).parent

GENERIC_LOCALS = {"info", "contact", "hello", "enquiries", "enquiry",
                  "sales", "admin", "office"}


# ---------- DB helpers ----------

_db_lock = threading.Lock()


def get_conn(db_path):
    conn = sqlite3.connect(db_path, check_same_thread=False, timeout=30)
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def init_db(conn):
    with open(SCHEMA_PATH) as f:
        conn.executescript(f.read())
    conn.commit()


def already_processed(conn, company_number):
    cur = conn.execute(
        "SELECT 1 FROM director_emails WHERE company_number = ?",
        (company_number,),
    )
    return cur.fetchone() is not None


def save_row(conn, row):
    cols = ["company_number", "company_name", "domain",
            "director_first_name", "director_last_name", "director_full_name",
            "director_appointed_date", "director_officer_id",
            "email", "email_source", "email_verification_status",
            "email_confidence", "candidates_tried",
            "verification_cost_gbp", "error_log"]
    placeholders = ",".join("?" for _ in cols)
    with _db_lock:
        conn.execute(
            f"INSERT OR REPLACE INTO director_emails ({','.join(cols)}) "
            f"VALUES ({placeholders})",
            tuple(row.get(c) for c in cols),
        )
        conn.commit()


# ---------- helpers ----------

def _is_generic_local(local):
    return (local or "").lower() in GENERIC_LOCALS


def _snippet_looks_director(email, first, last):
    if not email or "@" not in email:
        return False
    local = email.split("@", 1)[0].lower()
    if _is_generic_local(local):
        return False
    return (first and first.lower() in local) or (last and last.lower() in local)


# ---------- core pipeline ----------

def process_company(row, key_pool, mv_key, af_key, dry_run, skip_final_verify=True):
    """Run the full cascade for one CSV row. Returns dict for DB."""
    company_number = (row.get("company_number") or "").strip()
    company_name = (row.get("company_name") or "").strip()
    domain = (row.get("domain") or "").strip().lower()
    snippet = (row.get("email_from_snippet") or "").strip()

    out = {
        "company_number": company_number,
        "company_name": company_name,
        "domain": domain,
        "director_first_name": None, "director_last_name": None,
        "director_full_name": None, "director_appointed_date": None,
        "director_officer_id": None,
        "email": None, "email_source": "not_found",
        "email_verification_status": "not_verified",
        "email_confidence": "NONE",
        "candidates_tried": None, "verification_cost_gbp": 0.0,
        "error_log": None,
    }

    # Step 1: Companies House director
    try:
        director = get_primary_director(company_number, key_pool)
    except Exception as e:
        out["error_log"] = f"CH error: {e}"
        out["email_source"] = "no_director"
        return out

    if not director:
        out["email_source"] = "no_director"
        out["error_log"] = "No active director found"
        return out

    first = director["first_name"]
    last = director["last_name"]
    out.update({
        "director_first_name": first,
        "director_last_name": last,
        "director_full_name": director["full_name"],
        "director_appointed_date": director["appointed_date"],
        "director_officer_id": director["officer_id"],
    })

    if not domain:
        out["email_source"] = "not_found"
        out["error_log"] = "No domain provided"
        return out

    chosen = None        # (email, source, confidence)
    generic_fallback = None
    candidates_tried = []
    cost = 0.0

    # Step 2a: snippet email (if director-matched)
    if snippet:
        if _snippet_looks_director(snippet, first, last):
            chosen = (snippet, "snippet", "HIGH")
        else:
            local = snippet.split("@", 1)[0]
            if _is_generic_local(local):
                generic_fallback = (snippet, "snippet", "LOW")

    # Step 3: website scrape
    if not chosen:
        try:
            found = find_director_email(first, last, domain)
        except Exception as e:
            found = None
            out["error_log"] = f"scrape error: {e}"
        if found:
            if found["confidence"] in ("HIGH", "MEDIUM"):
                chosen = (found["email"], "website_scrape", found["confidence"])
            elif not generic_fallback:
                generic_fallback = (found["email"], "website_scrape", "LOW")

    # Step 4: pattern guess + verify (PAID — skip in dry-run)
    if not chosen and not dry_run and mv_key:
        candidates = generate_candidates(first, last, domain)
        medium_hit = None
        for cand in candidates:
            candidates_tried.append(cand)
            try:
                res = verify_email(cand, mv_key)
            except Exception as e:
                out["error_log"] = f"MV error: {e}"
                break
            cost += MV_COST_GBP
            status = res.get("status")
            if status == "valid":
                chosen = (cand, "pattern_guess", "HIGH")
                break
            if status == "catch_all" and not medium_hit:
                medium_hit = (cand, "pattern_guess", "MEDIUM")
        if not chosen and medium_hit:
            chosen = medium_hit

    # Step 5: Anymail Finder (PAID — skip in dry-run)
    if not chosen and not dry_run and af_key:
        try:
            af = anymail_find(first, last, domain, af_key)
        except Exception as e:
            af = None
            out["error_log"] = f"AF error: {e}"
        if af:
            cost += af.get("cost_gbp", 0.0)
            if af.get("email"):
                conf = "HIGH" if af.get("status") == "verified" else "MEDIUM"
                chosen = (af["email"], "anymail_finder", conf)

    # Step 6: fallback to generic inbox
    if not chosen and generic_fallback:
        chosen = generic_fallback

    # Step 7: verify chosen email (unless dry-run and not already verified)
    if chosen:
        email, source, confidence = chosen
        out["email"] = email
        out["email_source"] = source
        out["email_confidence"] = confidence
        if source == "pattern_guess":
            out["email_verification_status"] = "valid" if confidence == "HIGH" else "catch_all"
        elif not dry_run and mv_key and not skip_final_verify:
            try:
                res = verify_email(email, mv_key)
                cost += MV_COST_GBP
                status = res.get("status", "error")
                out["email_verification_status"] = status
                if status == "invalid":
                    out["email_confidence"] = "LOW"
            except Exception as e:
                out["email_verification_status"] = "error"
                out["error_log"] = (out.get("error_log") or "") + f" | verify err: {e}"
        else:
            out["email_verification_status"] = "not_verified"

    out["candidates_tried"] = json.dumps(candidates_tried) if candidates_tried else None
    out["verification_cost_gbp"] = round(cost, 5)
    return out


# ---------- commands ----------

def cmd_run(args):
    load_dotenv()
    db_path = os.getenv("DB_PATH", "./data/emails.db")
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = get_conn(db_path)
    init_db(conn)

    keys = [os.getenv(f"CH_API_KEY_{i}") for i in (1, 2, 3, 4)]
    key_pool = CHKeyPool(keys)
    mv_key = os.getenv("MILLIONVERIFIER_API_KEY")
    af_key = os.getenv("ANYMAIL_FINDER_API_KEY")
    workers = args.workers or int(os.getenv("WORKERS", "5"))

    if args.dry_run:
        print("[dry-run] Skipping MillionVerifier + Anymail Finder (Steps 1-2 only)")

    with open(args.input, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))

    if args.limit:
        rows = rows[: args.limit]

    pending = [r for r in rows if not already_processed(conn, (r.get("company_number") or "").strip())]
    print(f"Total rows: {len(rows)} | Already processed: {len(rows) - len(pending)} | To process: {len(pending)}")

    t0 = time.time()
    source_counts = {}
    cost_total = 0.0

    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(process_company, r, key_pool, mv_key, af_key,
                          args.dry_run, args.skip_final_verify): r
                for r in pending}
        for fut in tqdm(as_completed(futs), total=len(futs), desc="Processing"):
            try:
                result = fut.result()
            except Exception as e:
                r = futs[fut]
                result = {
                    "company_number": (r.get("company_number") or "").strip(),
                    "company_name": r.get("company_name"),
                    "domain": r.get("domain"),
                    "director_first_name": None, "director_last_name": None,
                    "director_full_name": None, "director_appointed_date": None,
                    "director_officer_id": None,
                    "email": None, "email_source": "error",
                    "email_verification_status": "error",
                    "email_confidence": "NONE", "candidates_tried": None,
                    "verification_cost_gbp": 0.0, "error_log": str(e),
                }
            save_row(conn, result)
            source_counts[result["email_source"]] = source_counts.get(result["email_source"], 0) + 1
            cost_total += result.get("verification_cost_gbp") or 0.0

    elapsed = time.time() - t0
    n = max(len(pending), 1)
    print("\n--- Run summary ---")
    print(f"Processed: {len(pending)} in {elapsed:.1f}s ({elapsed / n:.2f}s/company)")
    for src, cnt in sorted(source_counts.items(), key=lambda x: -x[1]):
        print(f"  {src:20s} {cnt:5d}  ({100 * cnt / n:.1f}%)")
    print(f"Total cost: £{cost_total:.4f}")
    found = sum(v for k, v in source_counts.items() if k not in ("not_found", "no_director", "error"))
    if found:
        print(f"Cost per found email: £{cost_total / found:.4f}")

    if args.output:
        export_csv(conn, args.output)
        print(f"Exported: {args.output}")


def cmd_status(args):
    load_dotenv()
    db_path = os.getenv("DB_PATH", "./data/emails.db")
    if not Path(db_path).exists():
        print(f"No DB at {db_path}")
        return
    conn = get_conn(db_path)
    cur = conn.execute("SELECT COUNT(*) FROM director_emails")
    total = cur.fetchone()[0]
    cur = conn.execute("SELECT COUNT(*) FROM director_emails WHERE director_full_name IS NOT NULL")
    with_dir = cur.fetchone()[0]
    cur = conn.execute("SELECT COUNT(*) FROM director_emails WHERE email IS NOT NULL")
    with_email = cur.fetchone()[0]
    cur = conn.execute("SELECT email_verification_status, COUNT(*) FROM director_emails GROUP BY email_verification_status")
    verif = dict(cur.fetchall())
    cur = conn.execute("SELECT SUM(verification_cost_gbp) FROM director_emails")
    cost = cur.fetchone()[0] or 0.0
    cur = conn.execute("SELECT COUNT(DISTINCT domain) FROM director_emails WHERE domain IS NOT NULL AND domain != ''")
    domains = cur.fetchone()[0]
    print(f"Rows:               {total}")
    print(f"With director:      {with_dir}")
    print(f"With email:         {with_email}")
    for k in ("valid", "catch_all", "invalid", "not_verified", "error"):
        print(f"  {k:15s} {verif.get(k, 0)}")
    print(f"Unique domains:     {domains}")
    print(f"Spend to date:      £{cost:.4f}")


def cmd_export(args):
    load_dotenv()
    db_path = os.getenv("DB_PATH", "./data/emails.db")
    conn = get_conn(db_path)
    export_csv(conn, args.output)
    print(f"Exported to {args.output}")


def export_csv(conn, path):
    cur = conn.execute(
        "SELECT company_number, company_name, domain, "
        "director_first_name, director_last_name, director_full_name, "
        "director_appointed_date, email, email_source, "
        "email_verification_status, email_confidence, "
        "candidates_tried, verification_cost_gbp, processed_at, error_log "
        "FROM director_emails ORDER BY processed_at"
    )
    cols = [d[0] for d in cur.description]
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(cols)
        for row in cur:
            w.writerow(row)


def cmd_retry_failed(args):
    load_dotenv()
    db_path = os.getenv("DB_PATH", "./data/emails.db")
    conn = get_conn(db_path)
    with _db_lock:
        n = conn.execute(
            "DELETE FROM director_emails WHERE email_source IN ('error', 'no_director') "
            "OR email_verification_status = 'error'"
        ).rowcount
        conn.commit()
    print(f"Cleared {n} failed rows. Re-run `run` with the same input to retry.")


def cmd_cost_summary(args):
    load_dotenv()
    db_path = os.getenv("DB_PATH", "./data/emails.db")
    conn = get_conn(db_path)
    cur = conn.execute(
        "SELECT email_source, COUNT(*), SUM(verification_cost_gbp) "
        "FROM director_emails GROUP BY email_source"
    )
    rows = cur.fetchall()
    total = sum(c for _, c, _ in rows) or 1
    print(f"{'Source':18s} {'Count':>7s} {'%':>7s} {'Cost':>10s} {'£/found':>10s}")
    for src, cnt, cost in sorted(rows, key=lambda r: -r[1]):
        cost = cost or 0.0
        pct = 100 * cnt / total
        per = "" if src in ("not_found", "no_director", "error") else f"£{cost / max(cnt, 1):.4f}"
        print(f"{src:18s} {cnt:>7d} {pct:>6.1f}% £{cost:>8.4f} {per:>10s}")


def main():
    p = argparse.ArgumentParser(prog="director_email_finder")
    sub = p.add_subparsers(dest="cmd", required=True)

    pr = sub.add_parser("run")
    pr.add_argument("--input", required=True)
    pr.add_argument("--output")
    pr.add_argument("--workers", type=int)
    pr.add_argument("--limit", type=int)
    pr.add_argument("--dry-run", action="store_true")
    pr.add_argument("--skip-final-verify", action=argparse.BooleanOptionalAction,
                    default=True,
                    help="Skip final MillionVerifier re-verify of the chosen email "
                         "(default on — user verifies downstream). "
                         "Use --no-skip-final-verify to force re-verification.")
    pr.set_defaults(func=cmd_run)

    ps = sub.add_parser("status"); ps.set_defaults(func=cmd_status)

    pe = sub.add_parser("export")
    pe.add_argument("--output", required=True)
    pe.set_defaults(func=cmd_export)

    prf = sub.add_parser("retry-failed"); prf.set_defaults(func=cmd_retry_failed)
    pc = sub.add_parser("cost-summary"); pc.set_defaults(func=cmd_cost_summary)

    args = p.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
