import hashlib
import hmac
import os
import re
import secrets
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

import db
import gmail_tool

MAX_FAILED_ATTEMPTS = 5
LOCKOUT_WINDOW_HOURS = 24
RESET_LINK_MINUTES = 10
SIGNUP_CODE_MINUTES = 10
SIGNUP_CODE_TRIES = 5
EMAIL_RE = re.compile(r"^[^@\s,;<>\"]+@[^@\s,;<>\"]+\.[A-Za-z]{2,}$")
SYMBOL_RE = re.compile(r"[^A-Za-z0-9]")


class AuthError(Exception):
    """Safe authentication error message shown in the UI."""


class AccountExistsError(AuthError):
    """Raised when an email is already registered in the accounts table."""


def validate_password_strength(password: str) -> None:
    pw = password or ""
    if len(pw) < 8:
        raise AuthError("Password must be at least 8 characters.")
    if not re.search(r"[A-Z]", pw):
        raise AuthError("Password must include at least one uppercase letter.")
    if not re.search(r"[a-z]", pw):
        raise AuthError("Password must include at least one lowercase letter.")
    if not re.search(r"\d", pw):
        raise AuthError("Password must include at least one number.")
    if not SYMBOL_RE.search(pw):
        raise AuthError("Password must include at least one symbol (such as @).")


def hash_password(password: str) -> str:
    validate_password_strength(password)
    salt = secrets.token_hex(16)
    iterations = 390_000
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt.encode("utf-8"),
        iterations,
    ).hex()
    return f"pbkdf2_sha256${iterations}${salt}${digest}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        scheme, iter_str, salt, expected = stored_hash.split("$", 3)
        if scheme != "pbkdf2_sha256":
            return False
        iterations = int(iter_str)
    except ValueError:
        return False

    actual = hashlib.pbkdf2_hmac(
        "sha256",
        (password or "").encode("utf-8"),
        salt.encode("utf-8"),
        iterations,
    ).hex()
    return hmac.compare_digest(actual, expected)


def _token_hash(raw_token: str) -> str:
    secret = os.environ.get("PRIVACY_KEY") or os.environ.get("OPENAI_API_KEY") or "supportdesk-reset-key"
    return hmac.new(secret.encode("utf-8"), raw_token.encode("utf-8"), hashlib.sha256).hexdigest()


def ensure_tables() -> None:
    with db.connect() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS accounts (
                id            bigserial PRIMARY KEY,
                email         text UNIQUE NOT NULL,
                full_name     text NOT NULL,
                password_hash text NOT NULL,
                role          text NOT NULL DEFAULT 'customer',
                created_at    timestamptz NOT NULL DEFAULT now(),
                updated_at    timestamptz NOT NULL DEFAULT now()
            );

            ALTER TABLE accounts
                ADD COLUMN IF NOT EXISTS role text NOT NULL DEFAULT 'customer';

            CREATE TABLE IF NOT EXISTS signup_challenges (
                id            text PRIMARY KEY,
                email         text NOT NULL,
                full_name     text NOT NULL,
                password_hash text NOT NULL,
                code_hash     text NOT NULL,
                tries         int NOT NULL DEFAULT 0,
                used          boolean NOT NULL DEFAULT false,
                created_at    timestamptz NOT NULL DEFAULT now(),
                expires_at    timestamptz NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_signup_challenges_email_time
                ON signup_challenges (email, created_at DESC);

            CREATE TABLE IF NOT EXISTS login_attempts (
                id           bigserial PRIMARY KEY,
                email        text NOT NULL,
                success      boolean NOT NULL DEFAULT false,
                attempted_at timestamptz NOT NULL DEFAULT now()
            );

            CREATE INDEX IF NOT EXISTS idx_login_attempts_email_time
                ON login_attempts (email, attempted_at DESC);

            CREATE TABLE IF NOT EXISTS password_resets (
                id         bigserial PRIMARY KEY,
                email      text NOT NULL,
                token_hash text UNIQUE NOT NULL,
                expires_at timestamptz NOT NULL,
                used_at    timestamptz,
                created_at timestamptz NOT NULL DEFAULT now()
            );

            CREATE INDEX IF NOT EXISTS idx_password_resets_email_time
                ON password_resets (email, created_at DESC);

            CREATE TABLE IF NOT EXISTS staff_approvals (
                id           bigserial PRIMARY KEY,
                order_id     text NOT NULL,
                request_type text NOT NULL,
                customer_msg text NOT NULL,
                status       text NOT NULL DEFAULT 'pending',
                reviewed_by  text,
                created_at   timestamptz NOT NULL DEFAULT now(),
                completed_at timestamptz
            );
        """)

def seed_demo_users() -> None:
    ensure_tables()
    demo_accounts = (
        ("mei@example.test", "Mei Ling Tan", "DemoCustomer@123", "customer"),
        ("staff@example.test", "Support Agent", "DemoStaff@123", "emp"),
    )
    with db.connect() as conn:
        for email, name, password, role in demo_accounts:
            conn.execute(
                "INSERT INTO accounts (email, full_name, password_hash, role) "
                "VALUES (%s, %s, %s, %s) ON CONFLICT (email) DO NOTHING",
                (email, name, hash_password(password), role),
            )
        conn.execute("LOCK TABLE staff_approvals IN SHARE ROW EXCLUSIVE MODE")
        count_row = conn.execute("SELECT count(*) AS n FROM staff_approvals").fetchone()
        if count_row and count_row["n"] == 0:
            conn.execute("""
                INSERT INTO staff_approvals (order_id, request_type, customer_msg, status, reviewed_by, created_at, completed_at)
                VALUES
                    ('RG-1001', 'Return Request', 'Item unopened, requesting return within 30 days', 'pending', NULL, now(), NULL),
                    ('RG-1004', 'Address Update', 'Please update delivery address before dispatch', 'pending', NULL, now(), NULL),
                    ('RG-1002', 'Refund Review', 'Damaged cable replaced under warranty', 'approved', 'staff@example.test', now() - interval '3 hours', now() - interval '2 hours'),
                    ('RG-1005', 'Return Request', 'Completed yesterday', 'approved', 'staff@example.test', now() - interval '1 day 4 hours', now() - interval '1 day 2 hours'),
                    ('RG-1006', 'Refund Review', 'Completed 4 days ago', 'approved', 'staff@example.test', now() - interval '4 days', now() - interval '4 days');
            """)


def normalize_email(email: str) -> str:
    cleaned = (email or "").strip().lower()
    if not EMAIL_RE.fullmatch(cleaned):
        raise AuthError("Enter a valid email address.")
    return cleaned


def check_email_exists(email: str) -> bool:
    ensure_tables()
    clean_email = normalize_email(email)
    with db.connect() as conn:
        row = conn.execute("SELECT 1 FROM accounts WHERE email = %s", (clean_email,)).fetchone()
    return bool(row)


def begin_account_signup(full_name: str, email: str, password: str) -> str:
    ensure_tables()
    clean_name = " ".join((full_name or "").strip().split())
    if len(clean_name) < 2:
        raise AuthError("Enter your name.")
    clean_email = normalize_email(email)
    pw_hash = hash_password(password)

    with db.connect() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"signup:{clean_email}",))
        exists = conn.execute("SELECT 1 FROM accounts WHERE email = %s", (clean_email,)).fetchone()
        if exists:
            raise AccountExistsError("email existed in the system. Please Log in.")

        challenge_id = secrets.token_urlsafe(24)
        code = f"{secrets.randbelow(1_000_000):06d}"
        code_hash = _token_hash(f"{challenge_id}:{code}")
        expires_at = datetime.now(timezone.utc) + timedelta(minutes=SIGNUP_CODE_MINUTES)

        conn.execute(
            """
            INSERT INTO signup_challenges (id, email, full_name, password_hash, code_hash, expires_at)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (challenge_id, clean_email, clean_name, pw_hash, code_hash, expires_at),
        )

    gmail_tool.send_email(
        clean_email,
        "Your 6-digit code to confirm account creation",
        f"Your 6-digit account confirmation code is {code}. It expires in {SIGNUP_CODE_MINUTES} minutes.\n"
        "If you did not ask to create an account, ignore this email.",
    )
    return challenge_id


def confirm_account_signup(challenge_id: str, code: str) -> dict:
    ensure_tables()
    clean_code = (code or "").strip()
    if not re.fullmatch(r"\d{6}", clean_code):
        raise AuthError("Enter the 6-digit code.")

    now = datetime.now(timezone.utc)
    with db.connect() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"signup_confirm:{challenge_id}",))
        row = conn.execute(
            """
            UPDATE signup_challenges
            SET tries = tries + 1
            WHERE id = %s
              AND NOT used
              AND expires_at > %s
              AND tries < %s
            RETURNING email, full_name, password_hash, code_hash
            """,
            (challenge_id, now, SIGNUP_CODE_TRIES),
        ).fetchone()

        if not row or not hmac.compare_digest(row["code_hash"], _token_hash(f"{challenge_id}:{clean_code}")):
            raise AuthError("Invalid or expired 6-digit code.")

        exists = conn.execute("SELECT 1 FROM accounts WHERE email = %s", (row["email"],)).fetchone()
        if exists:
            raise AccountExistsError("email existed in the system. Please Log in.")

        conn.execute("UPDATE signup_challenges SET used = true WHERE id = %s", (challenge_id,))
        acct = conn.execute(
            """
            INSERT INTO accounts (email, full_name, password_hash, role)
            VALUES (%s, %s, %s, 'customer')
            RETURNING id, email, full_name, role
            """,
            (row["email"], row["full_name"], row["password_hash"]),
        ).fetchone()
        return dict(acct)


def _failures_in_24h(conn, clean_email: str) -> int:
    cutoff = datetime.now(timezone.utc) - timedelta(hours=LOCKOUT_WINDOW_HOURS)
    row = conn.execute(
        """
        SELECT COUNT(*) AS cnt
        FROM login_attempts
        WHERE email = %s
          AND success = false
          AND attempted_at >= %s
        """,
        (clean_email, cutoff),
    ).fetchone()
    return int(row["cnt"]) if row else 0


def sign_in(email: str, password: str) -> dict:
    ensure_tables()
    clean_email = normalize_email(email)

    with db.connect() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"login:{clean_email}",))
        failures = _failures_in_24h(conn, clean_email)
        if failures >= MAX_FAILED_ATTEMPTS:
            raise AuthError(
                f"Sign-in stopped: {MAX_FAILED_ATTEMPTS} wrong password attempts were made in the last "
                f"{LOCKOUT_WINDOW_HOURS} hours for {clean_email}. Try again later or use Forgot Password."
            )

        acct = conn.execute(
            "SELECT id, email, full_name, password_hash, role FROM accounts WHERE email = %s",
            (clean_email,),
        ).fetchone()

        if not acct or not verify_password(password or "", acct["password_hash"]):
            conn.execute(
                "INSERT INTO login_attempts (email, success) VALUES (%s, false)",
                (clean_email,),
            )
            now_failures = failures + 1
            remaining = MAX_FAILED_ATTEMPTS - now_failures
            if remaining <= 0:
                raise AuthError(
                    f"Too many wrong password attempts ({MAX_FAILED_ATTEMPTS} in {LOCKOUT_WINDOW_HOURS} hours). "
                    "Sign-in is now stopped for 24 hours."
                )
            raise AuthError(
                f"Wrong email or password. {remaining} attempt(s) left in the next 24 hours."
            )

        conn.execute(
            "INSERT INTO login_attempts (email, success) VALUES (%s, true)",
            (clean_email,),
        )
        return {
            "id": acct["id"],
            "email": acct["email"],
            "full_name": acct["full_name"],
            "role": acct["role"] or "customer",
        }


def build_reset_link(raw_token: str) -> str:
    base_url = os.environ.get("APP_BASE_URL", "http://127.0.0.1:8614").strip().rstrip("/")
    return f"{base_url}/?{urlencode({'reset_token': raw_token})}"


def send_reset_link(email: str) -> None:
    ensure_tables()
    clean_email = normalize_email(email)
    raw_token = secrets.token_urlsafe(32)
    hashed = _token_hash(raw_token)
    expires_at = datetime.now(timezone.utc) + timedelta(minutes=RESET_LINK_MINUTES)

    with db.connect() as conn:
        acct = conn.execute("SELECT id FROM accounts WHERE email = %s", (clean_email,)).fetchone()
        if acct:
            conn.execute(
                """
                INSERT INTO password_resets (email, token_hash, expires_at)
                VALUES (%s, %s, %s)
                """,
                (clean_email, hashed, expires_at),
            )

    link = build_reset_link(raw_token)
    if acct:
        body = (
            "Hello,\n\n"
            "We received a request to reset your Riverside Gadgets password.\n"
            f"Open this link within {RESET_LINK_MINUTES} minutes to set a new password:\n"
            f"{link}\n\n"
            "If you did not ask for this, ignore this email."
        )
        gmail_tool.send_email(clean_email, "Password reset link (expires in 10 minutes)", body)


def get_valid_reset_email(raw_token: str) -> str | None:
    if not raw_token:
        return None
    ensure_tables()
    hashed = _token_hash(raw_token.strip())
    now = datetime.now(timezone.utc)
    with db.connect() as conn:
        row = conn.execute(
            """
            SELECT email, expires_at, used_at
            FROM password_resets
            WHERE token_hash = %s
            """,
            (hashed,),
        ).fetchone()
    if not row or row["used_at"] is not None or row["expires_at"] <= now:
        return None
    return row["email"]


def reset_password(raw_token: str, new_password: str) -> str:
    ensure_tables()
    pw_hash = hash_password(new_password)
    hashed = _token_hash((raw_token or "").strip())
    now = datetime.now(timezone.utc)

    with db.connect() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"reset:{hashed}",))
        row = conn.execute(
            """
            SELECT email, expires_at, used_at
            FROM password_resets
            WHERE token_hash = %s
            """,
            (hashed,),
        ).fetchone()
        if not row or row["used_at"] is not None or row["expires_at"] <= now:
            raise AuthError("This reset link is invalid or has expired (10-minute limit).")

        conn.execute(
            "UPDATE accounts SET password_hash = %s, updated_at = now() WHERE email = %s",
            (pw_hash, row["email"]),
        )
        conn.execute(
            "UPDATE password_resets SET used_at = now() WHERE token_hash = %s",
            (hashed,),
        )
        conn.execute(
            "DELETE FROM login_attempts WHERE email = %s AND success = false",
            (row["email"],),
        )
        return row["email"]


def get_staff_metrics() -> dict:
    ensure_tables()
    with db.connect() as conn:
        row = conn.execute("""
            SELECT
                COUNT(*) FILTER (
                    WHERE status != 'pending'
                      AND completed_at >= date_trunc('day', now()) - interval '7 days'
                ) AS past_week_completed,
                COUNT(*) FILTER (
                    WHERE status != 'pending'
                      AND completed_at >= date_trunc('day', now()) - interval '1 day'
                      AND completed_at < date_trunc('day', now())
                ) AS yesterday_completed,
                COUNT(*) FILTER (
                    WHERE status != 'pending'
                      AND completed_at >= date_trunc('day', now())
                ) AS today_completed,
                COUNT(*) FILTER (
                    WHERE status = 'pending'
                      AND created_at >= date_trunc('day', now())
                ) AS pending_today
            FROM staff_approvals;
        """).fetchone()
    return {
        "past_week_completed": int(row["past_week_completed"] or 0),
        "yesterday_completed": int(row["yesterday_completed"] or 0),
        "today_completed": int(row["today_completed"] or 0),
        "pending_today": int(row["pending_today"] or 0),
    }


def list_pending_approvals() -> list[dict]:
    ensure_tables()
    with db.connect() as conn:
        rows = conn.execute("""
            SELECT id, order_id, request_type, customer_msg, status, created_at
            FROM staff_approvals
            WHERE status = 'pending'
            ORDER BY created_at ASC, id ASC;
        """).fetchall()
    return [dict(r) for r in rows]


def resolve_approval(approval_id: int, decision: str, staff_email: str) -> None:
    if decision not in ("approved", "rejected"):
        raise AuthError("Invalid approval decision.")
    ensure_tables()
    with db.connect() as conn:
        conn.execute(
            """
            UPDATE staff_approvals
            SET status = %s,
                reviewed_by = %s,
                completed_at = now()
            WHERE id = %s AND status = 'pending'
            """,
            (decision, staff_email, approval_id),
        )