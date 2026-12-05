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
