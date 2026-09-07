import importlib

import recovery_mail


def test_google_app_password_display_spaces_are_removed(monkeypatch):
    mail = importlib.reload(recovery_mail)
    monkeypatch.setenv("AUTH_PUBLIC_ORIGIN", "https://rshorts.example")
    monkeypatch.setenv("SMTP_HOST", "smtp.gmail.com")
    monkeypatch.setenv("SMTP_PORT", "465")
    monkeypatch.setenv("SMTP_FROM", "support@example.com")
    monkeypatch.setenv("SMTP_USERNAME", "support@example.com")
    monkeypatch.setenv("SMTP_PASSWORD", "abcd efgh ijkl mnop")
    observed = {}

    class SMTP:
        def __init__(self, host, port, **kwargs):
            observed.update(host=host, port=port, kwargs=kwargs)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def login(self, username, password):
            observed.update(username=username, password=password)

        def send_message(self, message):
            observed["message"] = message

    monkeypatch.setattr(mail.smtplib, "SMTP_SSL", SMTP)
    mail.deliver("member@example.com", "secret-token", "reset")

    assert observed["host"] == "smtp.gmail.com"
    assert observed["port"] == 465
    assert observed["username"] == "support@example.com"
    assert observed["password"] == "abcdefghijklmnop"
    assert observed["message"]["To"] == "member@example.com"
    assert "#recovery?purpose=reset&token=secret-token" in observed["message"].get_content()
