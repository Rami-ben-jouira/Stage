"""Sending emails through the SMTP account configured on the Settings page."""
from __future__ import annotations

import html
import logging
import re
import smtplib
import ssl
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid

from . import settings
from .i18n import is_rtl, lang, t

log = logging.getLogger("smartbi.mail")
TIMEOUT = 25
MAX_ATTACHMENTS = 20 * 1024 * 1024         # most providers refuse more than 25 MB once encoded
_EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9](?:[A-Za-z0-9\-]*[A-Za-z0-9])?(?:\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}")


class MailError(RuntimeError):
    """The message is already translated and can be shown to the user."""


@dataclass
class Attachment:
    name: str
    data: bytes
    mime: str


PDF = "application/pdf"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def is_email(address: str) -> bool:
    return bool(_EMAIL.fullmatch(address.strip()))


def split_addresses(values: list[str]) -> tuple[list[str], list[str]]:
    """(valid addresses without repetition, invalid texts). Several addresses may be typed in one text."""
    good: dict[str, str] = {}
    bad = []
    for value in values:
        for part in re.split(r"[\s,;]+", value.strip()):
            if part and is_email(part):
                good.setdefault(part.lower(), part)
            elif part:
                bad.append(part)
    return list(good.values()), bad


def is_configured() -> bool:
    smtp = settings.get("smtp")
    return bool(smtp["host"] and smtp["user"] and settings.smtp_password(smtp["user"]))


def _html(body: str, table: tuple[list[str], list[list[str]]] | None) -> str:
    cell = "padding:7px 12px;border:1px solid #E2E8F0;text-align:start"
    out = "".join(f"<p style='margin:0 0 12px'>{html.escape(p).replace(chr(10), '<br>')}</p>"
                  for p in body.split("\n\n") if p.strip())
    if table:
        head, rows = table
        out += ("<table style='border-collapse:collapse;font-size:14px'><tr>"
                + "".join(f"<th style='{cell};background:#1F4E79;color:#fff'>{html.escape(h)}</th>" for h in head) + "</tr>"
                + "".join("<tr>" + "".join(f"<td style='{cell}'>{html.escape(str(v))}</td>" for v in row) + "</tr>"
                          for row in rows) + "</table>")
    return (f"<html lang='{lang()}' dir='{'rtl' if is_rtl() else 'ltr'}'><body style='font-family:Segoe UI,Arial,"
            f"sans-serif;color:#0F172A;font-size:15px;line-height:1.5'>{out}<p style='color:#64748B;font-size:12px;"
            f"margin-top:20px'>SmartBI</p></body></html>")


def build_message(recipients: list[str], subject: str, body: str,
                  table: tuple[list[str], list[list[str]]] | None = None,
                  attachments: list[Attachment] = ()) -> EmailMessage:
    smtp = settings.get("smtp")
    msg = EmailMessage()
    msg["Subject"] = " ".join(subject.split())           # a line break is not allowed in a header
    msg["From"] = formataddr((" ".join(smtp["sender_name"].split()), smtp["user"]))
    msg["To"] = ", ".join(recipients)
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain="smartbi.local")
    text = body
    if table:
        text += "\n\n" + "\n".join(" | ".join(map(str, row)) for row in [table[0], *table[1]])
    msg.set_content(text)
    msg.add_alternative(_html(body, table), subtype="html")
    for a in attachments:
        main, sub = a.mime.split("/", 1)
        msg.add_attachment(a.data, maintype=main, subtype=sub, filename=a.name)
    return msg


def send(recipients: list[str], subject: str, body: str, table=None, attachments: list[Attachment] = ()) -> list[str]:
    """Send one email to all recipients at once. Returns the addresses refused by the server."""
    smtp = settings.get("smtp")
    to, bad = split_addresses(recipients)
    if bad:
        raise MailError(t("These addresses are not valid: {bad}", bad=", ".join(bad)))
    if not to:
        raise MailError(t("Add at least one recipient."))
    if not is_configured():
        raise MailError(t("The sending account is not set up yet. Open Settings › Email account."))
    if sum(len(a.data) for a in attachments) > MAX_ATTACHMENTS:
        raise MailError(t("The files are too large to be sent by email (20 MB maximum). Generate the report without "
                          "the data, then try again."))
    msg = build_message(to, subject, body, table, attachments)
    context = ssl.create_default_context()
    try:
        if smtp["security"] == "ssl":
            server = smtplib.SMTP_SSL(smtp["host"], int(smtp["port"]), timeout=TIMEOUT, context=context)
        else:
            server = smtplib.SMTP(smtp["host"], int(smtp["port"]), timeout=TIMEOUT)
        with server:
            if smtp["security"] != "ssl":
                server.starttls(context=context)         # the password is never sent over a plain connection
            # Google displays app passwords in groups of four letters: the spaces are not part of it
            password = settings.smtp_password(smtp["user"])
            server.login(smtp["user"], password.replace(" ", "") if "gmail" in smtp["host"] else password)
            refused = list(server.send_message(msg))
    except smtplib.SMTPAuthenticationError as exc:
        log.warning("SMTP login refused (%s)", exc.smtp_code)
        raise MailError(t("The email server refused the login. Check the address and the password. Gmail needs an "
                          "“app password”, not your usual password.")) from exc
    except smtplib.SMTPRecipientsRefused as exc:
        raise MailError(t("The email server refused all the recipients. Check the addresses.")) from exc
    except smtplib.SMTPException as exc:
        log.exception("SMTP error")
        raise MailError(t("The email server refused the message. Check the email account in the settings.")) from exc
    except OSError as exc:          # no network, wrong server name or port, timeout, certificate
        log.exception("SMTP connection failed")
        raise MailError(t("The email server cannot be reached. Check the Internet connection, the server name and "
                          "the port.")) from exc
    log.info("Email sent to %d recipient(s), %d attachment(s)", len(to) - len(refused), len(attachments))
    return refused
