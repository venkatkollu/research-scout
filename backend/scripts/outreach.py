"""Journal-invitation outreach: turn a finished run into personalised email drafts.

Every lead is a researcher the run found with a **published** email address — the same
conservative attribution the pipeline uses. Nothing is guessed, and no address is fetched
from anywhere here.

Usage (from ``backend/``, with ``PYTHONPATH=.``):

    env PYTHONPATH=. .venv/bin/python scripts/outreach.py --job <id> --country IN
    env PYTHONPATH=. .venv/bin/python scripts/outreach.py --job <id> --journal "My Journal" \\
        --template my_email.txt --limit 50

By default it writes:
  * ``data/exports/<job>_outreach.csv`` — the leads, most cited first, with subject + body
  * ``data/exports/<job>_outreach/*.eml`` — one ready-to-open draft per lead

Nothing is sent unless you pass ``--send --yes``. Sending uses SMTP settings from the
environment:

    SMTP_HOST=smtp.example.com  SMTP_PORT=587  SMTP_USER=...  SMTP_PASSWORD=...
    SMTP_FROM="Submissions Desk <submissions@example.com>"
    SMTP_REPLY_TO=submissions@example.com       # optional
    SMTP_STARTTLS=1                            # 1 for port 587, use SMTP_SSL=1 for 465

Outreach is regulated (CAN-SPAM, GDPR/PECR and similar): send only to published academic
addresses relevant to your journal, identify yourself honestly, keep an opt-out line, and
respect any reply that asks you to stop.
"""

from __future__ import annotations

import argparse
import os
import re
import smtplib
import ssl
import sys
import time
from email.message import EmailMessage
from email.utils import formataddr
from pathlib import Path
from typing import Any

from app.config import EXPORT_DIR
from app.core.countries import code_to_name, resolve_country_code
from app.core.names import name_slug
from app.export import LEAD_COLUMNS, lead_rows, to_csv
from app.store import get_artifact, get_job, list_jobs

DEFAULT_SUBJECT = "Invitation to submit your {topic} research to {journal}"

DEFAULT_BODY = """\
Dear {name},

I hope this message finds you well. I am {sender_name}, {sender_title} at {journal}.

We have been reading your work on {topic} — including "{top_paper}" ({citation_count} \
citations) — and a new article or review from your group would fit the journal's scope \
well, so I would like to invite you to submit one.

{journal} publishes open-access research and is currently considering new submissions. \
A research article, review, or conference paper arising from your work would be welcome. \
If you are interested, simply reply to this email and I will send the author guidelines \
and the submission link. If this is not the right fit, I would be grateful if you could \
pass the invitation to a colleague.

Thank you for your time.

Kind regards,
{sender_name}
{sender_title}, {journal}
{sender_email}

If you would prefer not to receive further messages from us, reply with "unsubscribe" \
and we will remove you from our list.
"""

#: Placeholders a custom template may use; unknown ones render empty.
PLACEHOLDERS = (
    "name", "first_name", "institution", "country", "country_code", "topic", "journal",
    "top_paper", "citation_count", "paper_count", "researcher_id", "sender_name",
    "sender_title", "sender_email", "signature",
)


class _SafeDict(dict):
    def __missing__(self, key: str) -> str:  # noqa: D105 — a template typo must not crash
        return ""


def _render(template: str, values: dict[str, str]) -> str:
    return template.format_map(_SafeDict(values)).strip() + "\n"


def _first_name(full_name: str) -> str:
    parts = full_name.split()
    return parts[0] if parts else full_name


def _lead_values(
    row: dict[str, Any],
    *,
    topic: str,
    journal: str,
    sender_name: str,
    sender_title: str,
    sender_email: str,
) -> dict[str, str]:
    titles = [part.strip() for part in str(row.get("paper_titles") or "").split("|") if part.strip()]
    top_paper = titles[0] if titles else "your recent papers"
    return {
        "name": str(row.get("full_name") or "Researcher"),
        "first_name": _first_name(str(row.get("full_name") or "Researcher")),
        "institution": str(row.get("institution") or "your institution"),
        "country": str(row.get("country") or code_to_name(row.get("country_code")) or "your country"),
        "country_code": str(row.get("country_code") or ""),
        "topic": topic or "your research",
        "journal": journal,
        "top_paper": top_paper[:180],
        "citation_count": str(row.get("citation_count") or 0),
        "paper_count": str(row.get("paper_count") or 0),
        "researcher_id": str(row.get("researcher_id") or ""),
        "sender_name": sender_name,
        "sender_title": sender_title,
        "sender_email": sender_email,
        "signature": f"{sender_name}\n{sender_title}, {journal}\n{sender_email}".strip(),
    }


def _parse_countries(values: list[str]) -> list[str]:
    codes: list[str] = []
    for value in values:
        for chunk in re.split(r"[,;]", value):
            chunk = chunk.strip()
            if not chunk:
                continue
            code = resolve_country_code(chunk)
            if not code:
                raise SystemExit(f"Unknown country: {chunk!r}")
            if code not in codes:
                codes.append(code)
    return codes


def _read_template(path: str | None) -> tuple[str, str]:
    """Return (subject, body) from a template file, or the built-in defaults."""
    if not path:
        return DEFAULT_SUBJECT, DEFAULT_BODY
    text = Path(path).read_text(encoding="utf-8")
    lines = text.splitlines()
    if lines and lines[0].lower().startswith("subject:"):
        return lines[0].split(":", 1)[1].strip(), "\n".join(lines[1:]).lstrip("\n")
    return DEFAULT_SUBJECT, text


def _draft_dir(job_id: str, out: Path) -> Path:
    return out.parent / f"{job_id}_outreach"


def _write_eml(
    directory: Path,
    index: int,
    row: dict[str, Any],
    *,
    subject: str,
    body: str,
    sender: str,
    reply_to: str,
) -> Path:
    message = EmailMessage()
    message["From"] = sender
    message["To"] = formataddr((str(row.get("full_name") or ""), str(row["email_public"])))
    message["Subject"] = subject
    if reply_to:
        message["Reply-To"] = reply_to
    message.set_content(body)
    slug = (name_slug(str(row.get("full_name") or "")) or "researcher").replace(" ", "-")
    path = directory / f"{index:03d}_{slug}.eml"
    path.write_bytes(bytes(message))
    return path


def _smtp_settings() -> dict[str, Any]:
    missing = [key for key in ("SMTP_HOST", "SMTP_FROM") if not os.environ.get(key)]
    if missing:
        raise SystemExit(
            "Sending needs " + " and ".join(missing) + " in the environment. "
            "See the header of scripts/outreach.py."
        )
    port = int(os.environ.get("SMTP_PORT") or 587)
    return {
        "host": os.environ["SMTP_HOST"],
        "port": port,
        "user": os.environ.get("SMTP_USER", ""),
        "password": os.environ.get("SMTP_PASSWORD") or os.environ.get("SMTP_PASS", ""),
        "sender": os.environ["SMTP_FROM"],
        "reply_to": os.environ.get("SMTP_REPLY_TO", ""),
        "starttls": os.environ.get("SMTP_STARTTLS", "1") not in ("0", "false", "False"),
        "ssl": os.environ.get("SMTP_SSL", "0") in ("1", "true", "True"),
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Draft (and optionally send) journal-invitation emails from a finished run.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            "  outreach.py --job 1a2b3c4d --country IN\n"
            "  outreach.py --country India --journal 'Journal of X' --template mail.txt --limit 50\n"
            "  outreach.py --job 1a2b3c4d --send --yes --delay 20 --limit 100\n"
        ),
    )
    parser.add_argument("--job", help="Job id (defaults to the most recent run)")
    parser.add_argument(
        "--country", action="append", default=[],
        help="Only this country (name or ISO code); repeatable. Defaults to the job's countries.",
    )
    parser.add_argument("--journal", default=os.environ.get("OUTREACH_JOURNAL", "our journal"))
    parser.add_argument("--sender-name", default=os.environ.get("OUTREACH_SENDER_NAME", ""))
    parser.add_argument("--sender-title", default=os.environ.get("OUTREACH_SENDER_TITLE", "Editorial Office"))
    parser.add_argument("--sender-email", default=os.environ.get("OUTREACH_SENDER_EMAIL", ""))
    parser.add_argument("--template", help="Body template; a leading 'Subject: …' line is honoured")
    parser.add_argument("--subject", help="Override the subject line")
    parser.add_argument("--min-citations", type=int, default=0)
    parser.add_argument("--limit", type=int, default=100, help="Max leads (0 = every lead)")
    parser.add_argument("--out", type=Path, help="Leads CSV path")
    parser.add_argument("--eml-dir", type=Path, help="Directory for per-lead .eml drafts")
    parser.add_argument("--send", action="store_true", help="Send via SMTP (requires --yes)")
    parser.add_argument("--yes", action="store_true", help="Confirm sending")
    parser.add_argument("--delay", type=float, default=15.0, help="Seconds between sent emails")
    args = parser.parse_args()

    job_id = args.job
    if not job_id:
        recent = list_jobs(1)
        if not recent:
            raise SystemExit("No runs found. Start a search first, or pass --job.")
        job_id = recent[0]["id"]

    job = get_job(job_id)
    if not job:
        raise SystemExit(f"Job {job_id} not found.")
    artifact = get_artifact(job_id)
    if not artifact:
        raise SystemExit(f"Job {job_id} has no results yet (status: {job['status']}).")

    countries = _parse_countries(args.country) or list((job.get("params") or {}).get("countries") or [])
    leads = lead_rows(artifact["authors"])
    if countries:
        wanted = set(countries)
        leads = [row for row in leads if str(row.get("country_code") or "").upper() in wanted]
    leads = [row for row in leads if int(row.get("citation_count") or 0) >= args.min_citations]

    seen: set[str] = set()
    unique: list[dict[str, Any]] = []
    for row in leads:
        address = str(row.get("email_public") or "").strip().lower()
        if not address or address in seen:
            continue
        seen.add(address)
        unique.append(row)
    leads = unique[: args.limit] if args.limit else unique

    if not leads:
        scope = "/".join(countries) if countries else "this run"
        raise SystemExit(
            f"No researchers with a published email for {scope}. "
            "Run with the country filter plus 'Only published emails', or a deeper run."
        )

    subject_template, body_template = _read_template(args.template)
    if args.subject:
        subject_template = args.subject

    topic = str(job.get("topic") or "")
    template_path = args.out or EXPORT_DIR / f"{job_id}_outreach.csv"
    eml_dir = args.eml_dir or _draft_dir(job_id, template_path)
    eml_dir.mkdir(parents=True, exist_ok=True)

    drafts: list[dict[str, str]] = []
    for index, row in enumerate(leads, start=1):
        values = _lead_values(
            row,
            topic=topic,
            journal=args.journal,
            sender_name=args.sender_name or "the editorial team",
            sender_title=args.sender_title,
            sender_email=args.sender_email or os.environ.get("SMTP_REPLY_TO", ""),
        )
        subject = _render(subject_template, values).strip()
        body = _render(body_template, values)
        drafts.append({
            **{column: str(row.get(column) or "") for column in LEAD_COLUMNS},
            "subject": subject,
            "body": body,
        })
        _write_eml(
            eml_dir, index, row,
            subject=subject, body=body,
            sender=_sender_header(args),
            reply_to=os.environ.get("SMTP_REPLY_TO", ""),
        )

    template_path.parent.mkdir(parents=True, exist_ok=True)
    template_path.write_bytes(to_csv(drafts, [*LEAD_COLUMNS, "subject", "body"]))
    print(f"{len(drafts)} leads for {topic!r} ({'/'.join(countries) if countries else 'worldwide'})")
    print(f"  leads:  {template_path}")
    print(f"  drafts: {eml_dir}/")

    if not args.send:
        print("Nothing sent. Re-run with --send --yes once the drafts look right.")
        return 0
    if not args.yes:
        raise SystemExit("--send needs --yes. No email was sent.")

    smtp = _smtp_settings()
    context = ssl.create_default_context()
    try:
        if smtp["ssl"]:
            server = smtplib.SMTP_SSL(smtp["host"], smtp["port"], context=context, timeout=30)
        else:
            server = smtplib.SMTP(smtp["host"], smtp["port"], timeout=30)
            if smtp["starttls"]:
                server.starttls(context=context)
        if smtp["user"]:
            server.login(smtp["user"], smtp["password"])
    except (OSError, smtplib.SMTPException) as exc:
        raise SystemExit(f"Could not connect to {smtp['host']}:{smtp['port']}: {exc}") from exc

    sent = failed = 0
    log_path = template_path.with_name(template_path.stem + "_log.csv")
    log_rows: list[dict[str, str]] = []
    try:
        for index, (row, draft) in enumerate(zip(leads, drafts), start=1):
            message = EmailMessage()
            message["From"] = _sender_header(args)
            message["To"] = formataddr((str(row.get("full_name") or ""), str(row["email_public"])))
            message["Subject"] = draft["subject"]
            if smtp["reply_to"]:
                message["Reply-To"] = smtp["reply_to"]
            message.set_content(draft["body"])
            try:
                server.send_message(message)
                sent += 1
                print(f"  [{index}/{len(drafts)}] sent to {row['email_public']}")
                log_rows.append({"email": draft["email_public"], "name": draft["full_name"],
                                 "status": "sent", "error": ""})
            except smtplib.SMTPException as exc:
                failed += 1
                print(f"  [{index}/{len(drafts)}] FAILED {row['email_public']}: {exc}")
                log_rows.append({"email": draft["email_public"], "name": draft["full_name"],
                                 "status": "failed", "error": str(exc)})
            if index < len(drafts) and args.delay > 0:
                time.sleep(args.delay)
    finally:
        try:
            server.quit()
        except smtplib.SMTPException:
            pass

    log_path.write_bytes(to_csv(log_rows, ["email", "name", "status", "error"]))
    print(f"sent={sent} failed={failed}; log: {log_path}")
    return 1 if failed else 0


def _sender_header(args: argparse.Namespace) -> str:
    # SMTP_FROM may already be "Desk <desk@example.org>"; keep it verbatim if so.
    raw = os.environ.get("SMTP_FROM", "")
    if raw:
        return raw
    name = args.sender_name or os.environ.get("OUTREACH_SENDER_NAME", "")
    address = args.sender_email or os.environ.get("OUTREACH_SENDER_EMAIL", "")
    return formataddr((name, address)) if name and address else (address or name or "")


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
