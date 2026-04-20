CREATE TABLE IF NOT EXISTS director_emails (
    company_number              TEXT PRIMARY KEY,
    company_name                TEXT,
    domain                      TEXT,
    director_first_name         TEXT,
    director_last_name          TEXT,
    director_full_name          TEXT,
    director_appointed_date     TEXT,
    director_officer_id         TEXT,
    email                       TEXT,
    email_source                TEXT,
    email_verification_status   TEXT,
    email_confidence            TEXT,
    candidates_tried            TEXT,
    verification_cost_gbp       REAL,
    processed_at                TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    error_log                   TEXT
);

CREATE INDEX IF NOT EXISTS idx_email_source ON director_emails(email_source);
CREATE INDEX IF NOT EXISTS idx_confidence ON director_emails(email_confidence);
CREATE INDEX IF NOT EXISTS idx_domain ON director_emails(domain);
