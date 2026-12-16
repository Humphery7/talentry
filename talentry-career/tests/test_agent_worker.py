from services.agent_applications.agent import ActionError
from services.agent_applications.worker import explain


def test_captcha_is_explained_without_jargon():
    reason = explain(ActionError("CAPTCHA detected on the page"))
    assert "CAPTCHA" in reason
    assert "ActionError" not in reason


def test_timeout_is_explained_in_plain_words():
    assert explain(ActionError("Timeout 30000ms exceeded")) == (
        "The employer's site stopped responding."
    )


def test_network_failure_is_explained():
    reason = explain(ActionError("net::ERR_CONNECTION_REFUSED"))
    assert reason == "Talentry could not reach the employer's site."


def test_a_message_written_for_the_user_is_kept():
    message = "The employer site blocked automated access."
    assert explain(ActionError(message)) == message


def test_unknown_errors_get_a_calm_sentence():
    assert explain(ValueError("key 'foo' not found")) == (
        "Something went wrong while Talentry was filling in the form."
    )


def test_a_submit_that_cannot_be_read_is_not_reported_as_a_failure(monkeypatch):
    import asyncio

    from services.agent_applications import worker as worker_module

    captured: dict[str, object] = {}

    def fake_finish(conn, application_id, status, **columns):
        captured["status"] = status
        captured.update(columns)

    monkeypatch.setattr(worker_module.store, "finish", fake_finish)
    monkeypatch.setattr(worker_module.store, "event", lambda *a, **k: None)
    monkeypatch.setattr(worker_module.Worker, "notify", lambda *a, **k: None)

    worker = worker_module.Worker()
    asyncio.run(
        worker.unconfirmed(
            object(),
            {"id": "app-1"},
            "Timeout 30000ms exceeded",
        )
    )

    assert captured["status"] == "unconfirmed"
    result = captured["result"]
    assert isinstance(result, dict)
    assert result["outcome"] == "submit_unreadable"
    error = captured["error"]
    assert isinstance(error, str)
    assert "may already have gone through" in error
    assert "second time" in error


def test_one_line_keeps_only_the_cause():
    from services.agent_applications.worker import one_line

    assert one_line(RuntimeError("first\nsecond\nthird")) == "first"


def test_worker_backs_off_while_the_database_is_unreachable(monkeypatch):
    import asyncio

    import psycopg

    from services.agent_applications import worker as worker_module

    worker = worker_module.Worker()
    delays: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        delays.append(seconds)
        if len(delays) >= 3:
            worker.stop.set()

    def unreachable(*args, **kwargs):
        raise psycopg.OperationalError(
            "connection is bad: connection to server failed: quota\n"
            "Is the server running on that host?"
        )

    monkeypatch.setattr(worker_module, "get_database_url", lambda: "postgresql://x/y")
    monkeypatch.setattr(worker_module.psycopg, "connect", unreachable)
    monkeypatch.setattr(worker, "sleep", fake_sleep)

    asyncio.run(worker.run())

    assert delays == [5.0, 10.0, 20.0]


def test_worker_reports_one_outage_line_instead_of_a_traceback_per_retry(
    monkeypatch, caplog
):
    import asyncio
    import logging

    import psycopg

    from services.agent_applications import worker as worker_module

    worker = worker_module.Worker()
    attempts = 0

    async def fake_sleep(seconds: float) -> None:
        if attempts >= 5:
            worker.stop.set()

    def unreachable(*args, **kwargs):
        nonlocal attempts
        attempts += 1
        raise psycopg.OperationalError("your account has exceeded the quota")

    monkeypatch.setattr(worker_module, "get_database_url", lambda: "postgresql://x/y")
    monkeypatch.setattr(worker_module.psycopg, "connect", unreachable)
    monkeypatch.setattr(worker, "sleep", fake_sleep)

    caplog.set_level(logging.DEBUG, logger="talentry.agent")
    asyncio.run(worker.run())

    errors = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert len(errors) == 1
    assert "Database unavailable" in errors[0].getMessage()
    assert "quota" in errors[0].getMessage()
