"""One mailbox for both directions: SMTP out, IMAP in (Gmail app password)."""
from __future__ import annotations

import imaplib
import logging
import re
import smtplib
from dataclasses import dataclass, field
from datetime import datetime
from email import message_from_bytes, policy
from email.message import EmailMessage
from email.utils import formatdate, make_msgid, parseaddr, parsedate_to_datetime
from typing import Protocol

from sqlalchemy.orm import Session

from engine.config import get_settings
from engine.core import clock
from engine.db.models import EmailOut

log = logging.getLogger("tidemark.mail")


@dataclass
class InboundEmail:
    message_id: str
    from_addr: str
    subject: str
    body: str
    received_at: datetime
    in_reply_to: str | None = None
    references: str | None = None
    auth_results: str = ""
    auto_submitted: str = ""


class Mailer(Protocol):
    def send(self, to: str, subject: str, text: str, html: str | None = None, in_reply_to: str | None = None,
             references: str | None = None) -> str: ...
    def fetch_unseen(self) -> list[InboundEmail]: ...


def _html_to_text(html: str) -> str:
    from bs4 import BeautifulSoup
    return re.sub(r"\n{3,}", "\n\n", BeautifulSoup(html, "html.parser").get_text("\n")).strip()


def parse_inbound(raw: bytes) -> InboundEmail:
    m = message_from_bytes(raw, policy=policy.default)
    body_part = m.get_body(preferencelist=("plain", "html"))
    body = ""
    if body_part is not None:
        body = body_part.get_content()
        if body_part.get_content_type() == "text/html":
            body = _html_to_text(body)
    # keep the new text, drop the quoted history
    body = re.split(r"\n(?:On .{5,80} wrote:|-{2,} ?Original Message|From: .+\nSent: )", body, maxsplit=1)[0].strip()[:6000]
    try:
        received = clock.ensure_utc(parsedate_to_datetime(m["Date"])) if m["Date"] else clock.now()
    except (TypeError, ValueError):
        received = clock.now()
    return InboundEmail(
        message_id=(m["Message-ID"] or make_msgid()).strip(), from_addr=parseaddr(m["From"] or "")[1].lower(), subject=str(m["Subject"] or "")[:500],
        body=body, received_at=received, in_reply_to=m["In-Reply-To"], references=m["References"],
        auth_results=" ".join(str(h) for h in m.get_all("Authentication-Results", [])), auto_submitted=str(m["Auto-Submitted"] or ""))


class SmtpImapMailer:
    def __init__(self):
        self.s = get_settings()
        if not (self.s.smtp_user and self.s.smtp_pass):
            raise RuntimeError("SMTP_USER / SMTP_PASS are not set")

    def send(self, to: str, subject: str, text: str, html: str | None = None, in_reply_to: str | None = None, references: str | None = None) -> str:
        msg = EmailMessage()
        msg["From"], msg["To"], msg["Subject"], msg["Date"] = f"Tidemark <{self.s.smtp_user}>", to, subject, formatdate(localtime=False)
        mid = make_msgid(domain=self.s.smtp_user.split("@")[-1])
        msg["Message-ID"] = mid
        if in_reply_to:
            msg["In-Reply-To"] = in_reply_to
            msg["References"] = (references + " " if references else "") + in_reply_to
        msg.set_content(text)
        if html:
            msg.add_alternative(html, subtype="html")
        if self.s.mail_relay_url:
            self._send_via_relay(to, subject, text, html)
            return mid
        with smtplib.SMTP_SSL(self.s.smtp_host, self.s.smtp_port, timeout=30) as smtp:
            smtp.login(self.s.smtp_user, self.s.smtp_pass)
            smtp.send_message(msg)
        return mid

    def _send_via_relay(self, to: str, subject: str, text: str, html: str | None) -> None:
        """HTTPS relay (Google Apps Script). Threading relies on the 'Re:' subject, which Gmail groups on."""
        import httpx

        r = httpx.post(self.s.mail_relay_url, json={"secret": self.s.mail_relay_secret, "to": to, "subject": subject, "text": text, "html": html,
                                                      "from_name": "Tidemark", "reply_to": self.s.smtp_user}, timeout=45, follow_redirects=True)
        try:
            ok = r.status_code == 200 and r.json().get("ok") is True
            detail = r.json().get("error", "") if r.status_code == 200 else f"HTTP {r.status_code}"
        except ValueError:  # an HTML sign-in or error page instead of JSON
            ok, detail = False, f"relay returned a non-JSON page (HTTP {r.status_code}); check the deployment's access setting"
        if not ok:
            raise ConnectionError(f"mail relay refused: {detail}")

    def fetch_unseen(self) -> list[InboundEmail]:
        out: list[InboundEmail] = []
        imap = imaplib.IMAP4_SSL(self.s.imap_host, timeout=30)
        try:
            imap.login(self.s.smtp_user, self.s.smtp_pass)
            imap.select("INBOX")
            criteria = ["UNSEEN"]
            if self.s.inbox_operator_only:
                addr = self.s.operator_email.replace('"', "")
                criteria += ["FROM", f'"{addr}"']
            typ, data = imap.search(None, *criteria)
            for num in (data[0].split() if typ == "OK" and data and data[0] else [])[:50]:
                typ, parts = imap.fetch(num, "(RFC822)")  # marks \Seen; emails_in.message_id dedupes anyway
                if typ == "OK" and parts and isinstance(parts[0], tuple):
                    out.append(parse_inbound(parts[0][1]))
        finally:
            try:
                imap.logout()
            except Exception:  # noqa: BLE001
                pass
        return out


class FakeMailer:
    def __init__(self):
        self.sent: list[dict] = []
        self.inbox: list[InboundEmail] = []
        self._n = 0
        self.fail = False

    def send(self, to, subject, text, html=None, in_reply_to=None, references=None) -> str:
        if self.fail:
            raise ConnectionError("smtp down")
        self._n += 1
        mid = f"<sent-{self._n}@fake>"
        self.sent.append({"to": to, "subject": subject, "text": text, "html": html, "in_reply_to": in_reply_to, "references": references, "message_id": mid})
        return mid

    def fetch_unseen(self) -> list[InboundEmail]:
        out, self.inbox = self.inbox, []
        return out


_mailer: Mailer | None = None


def get_mailer() -> Mailer:
    global _mailer
    if _mailer is None:
        _mailer = SmtpImapMailer()
    return _mailer


def set_mailer(m: Mailer | None) -> None:
    global _mailer
    _mailer = m


def send_logged(session: Session, mailer: Mailer, *, to: str, subject: str, text: str, html: str | None, kind: str,
                in_reply_to: str | None = None, references: str | None = None) -> EmailOut:
    """Every send is logged to emails_out, success or failure."""
    row = EmailOut(to_addr=to, subject=subject, body_html=html, body_text=text, kind=kind, in_reply_to=in_reply_to, status="sent", sent_at=clock.now())
    try:
        row.message_id = mailer.send(to, subject, text, html, in_reply_to, references)
    except Exception as e:  # noqa: BLE001
        row.status, row.error = "failed", f"{type(e).__name__}: {str(e)[:300]}"
        log.error("email send failed (%s): %s", kind, e)
    session.add(row)
    session.flush()
    return row
