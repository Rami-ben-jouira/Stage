"""Threshold alerts and emails. No real email is sent: the SMTP server is replaced by a fake one."""
import smtplib
from types import SimpleNamespace

import pandas as pd
import pytest

from smartbi import alerts, config, mailer, settings

STOCK = pd.DataFrame({
    "Code_Produit": ["P001", "P002", "P003", "P004"],
    "Produit": ["Huile", "Café", "Couscous", "Eau"],
    "Categorie": ["Épicerie", "Épicerie", "Épicerie", "Boissons"],
    "Stock_actuel": [85, 40, 620, None],
    "Stock_minimum": [100, 150, 300, 1000],
})
INFO = SimpleNamespace(table_name="ds_stock", name="Stock")


class FakeServer:
    sent: list = []
    error = None
    refused: dict = {}
    tls = False

    def __init__(self, host, port, timeout=None, context=None):
        self.host = host

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def starttls(self, context=None):
        FakeServer.tls = True

    def login(self, user, password):
        assert FakeServer.tls, "the password must not be sent before TLS"
        FakeServer.password = password
        if FakeServer.error:
            raise FakeServer.error

    def send_message(self, msg):
        FakeServer.sent.append(msg)
        return FakeServer.refused


@pytest.fixture(autouse=True)
def outbox(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "SETTINGS_PATH", tmp_path / "settings.json")
    monkeypatch.setattr(config, "MANAGER_EMAIL", "boss@example.com")
    monkeypatch.setattr(config, "SMTP_PASSWORD", "abcd efgh")
    monkeypatch.setattr(smtplib, "SMTP", FakeServer)
    FakeServer.sent, FakeServer.error, FakeServer.refused, FakeServer.tls = [], None, {}, False
    settings.save(smtp={**settings.DEFAULTS["smtp"], "user": "app@gmail.com"})
    return FakeServer.sent


def run(df=STOCK, **kw):
    return alerts.run([INFO], lambda info: df, **kw)


def rule(**kw):
    return alerts.Rule("ds_stock", "Stock", "Stock_actuel", **kw)


def test_fixed_threshold_empty_values_are_not_low():
    items = alerts.evaluate(STOCK, rule(threshold=100)).items
    assert items["value"].tolist() == [40, 85]                       # lowest first, the empty one is ignored
    assert "Café" in items["item"][0] and "P002" in items["item"][0]
    assert alerts.evaluate(STOCK, rule(threshold=40)).items.empty    # equal is not below


def test_threshold_column_and_groups():
    assert len(alerts.evaluate(STOCK, rule(threshold_column="Stock_minimum")).items) == 2
    grouped = alerts.evaluate(STOCK, rule(threshold=1000, group_by="Categorie")).items
    assert grouped["item"].tolist() == ["Épicerie"] and grouped["value"].tolist() == [745]
    assert alerts.evaluate(STOCK.drop(columns="Stock_actuel"), rule(threshold=1)).error


def test_suggests_the_stock_columns():
    assert alerts.suggest(STOCK) == ("Stock_actuel", "Stock_minimum")


def test_one_email_to_all_managers_and_only_once(outbox):
    settings.save(recipients=["boss@example.com", "second@example.com"])
    alerts.save_rules([rule(threshold=100)])
    assert run().status == "sent"
    assert len(outbox) == 1 and outbox[0]["To"] == "boss@example.com, second@example.com"
    body = outbox[0].get_body(("html",)).get_content()
    assert "Café" in body and "Couscous" not in body
    assert FakeServer.password == "abcdefgh"                         # spaces of a Google app password are removed
    assert run().status == "already" and len(outbox) == 1            # same situation: no second email
    assert run(force=True).status == "sent" and len(outbox) == 2
    lower = STOCK.assign(Stock_actuel=[85, 10, 620, 5])
    assert run(lower).status == "sent" and len(outbox) == 3          # it got worse: announced
    assert run(STOCK.assign(Stock_actuel=[900] * 4)).status == "none"
    assert run(lower).status == "sent" and len(outbox) == 4          # recovered, then low again


def test_failure_is_reported_and_retried_next_time(outbox):
    alerts.save_rules([rule(threshold=100)])
    FakeServer.error = smtplib.SMTPAuthenticationError(535, b"bad")
    out = run()
    assert out.status == "failed" and "app password" in out.message and not outbox
    FakeServer.error = None
    assert run().status == "sent"


def test_switched_off_or_without_account(outbox, monkeypatch):
    alerts.save_rules([rule(threshold=100)])
    settings.save(alerts_enabled=False)
    out = run()
    assert out.status == "disabled" and out.count == 2
    settings.save(alerts_enabled=True, smtp={**settings.get("smtp"), "user": ""})
    assert run().status == "no_account" and not outbox
    alerts.save_rules([rule(threshold=100, enabled=False)])
    assert run().status == "none"


def test_addresses():
    good, bad = mailer.split_addresses(["a@b.com; C@d.org", "a@b.com", "nobody", "x@y"])
    assert good == ["a@b.com", "C@d.org"] and bad == ["nobody", "x@y"]
    with pytest.raises(mailer.MailError):
        mailer.send(["nobody"], "s", "b")
    with pytest.raises(mailer.MailError):
        mailer.send([], "s", "b")


def test_report_email_has_the_files_and_a_safe_subject(outbox):
    FakeServer.refused = {"b@example.com": (550, b"no")}
    refused = mailer.send(["a@example.com", "b@example.com"], "Report\nBcc: evil@example.com", "Hello <b>", attachments=[
        mailer.Attachment("r.pdf", b"%PDF-1", mailer.PDF), mailer.Attachment("r.xlsx", b"PK", mailer.XLSX)])
    msg = outbox[0]
    assert refused == ["b@example.com"] and msg["Bcc"] is None and "\n" not in msg["Subject"]
    assert [a.get_filename() for a in msg.iter_attachments()] == ["r.pdf", "r.xlsx"]
    assert "&lt;b&gt;" in msg.get_body(("html",)).get_content()


def test_settings_file_never_contains_the_password(monkeypatch):
    monkeypatch.setattr(config, "SMTP_PASSWORD", "s3cret-value")
    settings.save(language="fr")
    assert "s3cret-value" not in config.SETTINGS_PATH.read_text(encoding="utf-8")
    assert settings.get("recipients") == ["boss@example.com"]
    config.SETTINGS_PATH.write_text("{broken", encoding="utf-8")
    assert settings.get("language") == "en"                          # unreadable file: default values
