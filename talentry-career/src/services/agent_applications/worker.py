"""Standalone worker process for auto-apply jobs."""

from __future__ import annotations

import asyncio
import logging
import re
import time
from typing import Any

import psycopg

from config.settings import get_database_url, settings
from db.schema import ensure_schema
from services import ai_keys
from services.browser import BrowserSession

from . import store
from .agent import (
    Agent,
    ActionError,
    FormChanged,
    NeedsManual,
    StaleApproval,
)

log = logging.getLogger("talentry.agent")

# How long to wait before retrying the database while it is unreachable. Short
# first, so a one-second blip is invisible; doubling up to a minute so a long
# outage does not turn into a connection flood.
DB_RETRY_INITIAL_SECONDS = 5.0
DB_RETRY_MAX_SECONDS = 60.0
# A long outage still deserves a reminder in the journal, just not one per retry.
DB_OUTAGE_REPORT_SECONDS = 600.0

# Plain-language reasons a run can stop. The technical text stays in the logs
# and in the Activity list; the user gets one sentence they can act on.
_PLAIN_REASONS: list[tuple[str, str]] = [
    (
        r"captcha|not a robot|prove (that )?you are (a )?human",
        "The employer's page asked for a CAPTCHA, which Talentry cannot solve. "
        "Finish this application on their site, or try again later.",
    ),
    (
        r"sign in|sign-in|log in|login|password|create an account",
        "This application needs an account or a sign-in on the employer's site.",
    ),
    (
        r"timed out|timeout|deadline exceeded",
        "The employer's site stopped responding.",
    ),
    (
        r"net::|err_|connection (refused|reset)|could not be reached|"
        r"name or service not known|dns",
        "Talentry could not reach the employer's site.",
    ),
    (
        r"page (did not|no longer)|no form|application form|"
        r"could not (open|load)|404",
        "The application page could not be opened.",
    ),
    (
        r"form changed|no longer match",
        "The form changed while Talentry was filling it, so the answers no "
        "longer matched.",
    ),
]


SUBMIT_UNREADABLE_MESSAGE = (
    "Talentry clicked Submit, but could not read the employer’s confirmation. "
    "The application may already have gone through. Check your email and the "
    "employer’s site for a receipt before trying again — retrying submits it a "
    "second time."
)


def explain(exc: Exception) -> str:
    """One sentence for the user: why this run could not continue."""
    text = str(exc).strip()
    for pattern, reason in _PLAIN_REASONS:
        if re.search(pattern, text.lower()):
            return reason
    # Messages written for the user already (e.g. "The employer site blocked
    # automated access.") are kept as they are.
    if (
        text
        and len(text) <= 240
        and text[0].isupper()
        and text.endswith((".", "!", "?"))
    ):
        return text
    return "Something went wrong while Talentry was filling in the form."


def one_line(exc: Exception) -> str:
    """A single capped line, so one database outage is one journal line.

    psycopg prints every resolved address of a multi-host Neon endpoint, which
    is 40+ lines per attempt. The first line already names the cause.
    """
    text = str(exc).strip()
    first = text.splitlines()[0].strip() if text else exc.__class__.__name__
    return first[:200]


class Worker:
    def __init__(self) -> None:
        self.stop = asyncio.Event()

    async def run(self) -> None:
        retry_delay = DB_RETRY_INITIAL_SECONDS
        outage_reported = False
        last_outage_report = 0.0
        while not self.stop.is_set():
            conn: psycopg.Connection | None = None
            try:
                conn = psycopg.connect(
                    get_database_url(), autocommit=True
                )
                ensure_schema(conn)
                if outage_reported:
                    log.warning("Database is reachable again; resuming.")
                    outage_reported = False
                retry_delay = DB_RETRY_INITIAL_SECONDS
                while not self.stop.is_set():
                    store.recover_stale(
                        conn,
                        settings.AGENT_STALE_MINUTES,
                        settings.AGENT_MAX_ATTEMPTS,
                    )
                    application = store.claim_next(conn)
                    if application is None:
                        await self.sleep(settings.AGENT_POLL_SECONDS)
                        continue
                    await self.process(conn, application)
            except psycopg.Error as exc:
                now = time.monotonic()
                if not outage_reported:
                    # First failure: keep the traceback, it is the only clue.
                    log.error(
                        "Database unavailable (%s); retrying with backoff.",
                        one_line(exc),
                        exc_info=True,
                    )
                    outage_reported = True
                    last_outage_report = now
                elif now - last_outage_report >= DB_OUTAGE_REPORT_SECONDS:
                    log.error(
                        "Database still unavailable after %.0f min: %s",
                        (now - last_outage_report) / 60,
                        one_line(exc),
                    )
                    last_outage_report = now
                else:
                    log.debug("Database still unavailable: %s", one_line(exc))
                await self.sleep(retry_delay)
                retry_delay = min(retry_delay * 2, DB_RETRY_MAX_SECONDS)
            finally:
                if conn is not None:
                    conn.close()

    async def sleep(self, seconds: float) -> None:
        try:
            await asyncio.wait_for(self.stop.wait(), timeout=seconds)
        except asyncio.TimeoutError:
            pass

    def notify(
        self,
        conn: psycopg.Connection,
        application: dict[str, Any],
        outcome: str,
        body: str | None = None,
    ) -> None:
        # A finished application needs no message: it would only sit in the
        # list until the user clears it.
        if outcome == "submitted":
            return
        messages = {
            "needs_input": (
                "Application needs your input",
                "Answer the questions to continue.",
            ),
            "pending_approval": (
                "Application ready for review",
                "Check the answers and documents before submitting.",
            ),
            "submitted": (
                "Application submitted",
                "The employer confirmed your application.",
            ),
            "unconfirmed": (
                "Check your application",
                "The application was sent, but it could not be confirmed.",
            ),
            "captcha": (
                "Check your application",
                "The employer asked for a CAPTCHA. Finish it on their site.",
            ),
            "failed": (
                "Application could not be completed",
                "Open the application to see why and try again.",
            ),
        }
        title, default_body = messages.get(
            outcome,
            ("Application needs attention", "Open the application to review it."),
        )
        try:
            store.notify(
                conn,
                application,
                outcome,
                title,
                body or default_body,
            )
        except psycopg.Error:
            log.exception("Could not create notification.")

    async def process(
        self,
        conn: psycopg.Connection,
        application: dict[str, Any],
    ) -> None:
        agent: Agent | None = None
        application_id = application["id"]
        try:
            async with BrowserSession(
                storage_state=application.get("browser_state")
            ) as session:
                agent = Agent(conn, application, session)
                url = application.get("apply_url") or agent.job.get("url")
                if not url:
                    raise NeedsManual(
                        "This job has no application URL."
                    )
                outcome = await self.run_agent(
                    conn, agent, application, url
                )
                self.notify(conn, application, outcome)
        except NeedsManual as exc:
            await self.manual(conn, agent, application, str(exc))
        except StaleApproval as exc:
            await self.review(
                conn,
                agent,
                application,
                f"Please review this application again: {exc}",
            )
        except FormChanged as exc:
            await self.review(
                conn,
                agent,
                application,
                f"The form changed before submission: {exc}",
            )
        except store.Cancelled:
            log.info("Application %s was changed by the user.", application_id)
        except ai_keys.MissingApiKey as exc:
            await self.missing_key(conn, agent, application, exc)
        except ActionError as exc:
            await self.failed(conn, agent, application, exc)
        except (psycopg.OperationalError, psycopg.InterfaceError):
            # A dropped database connection is not a failure of the
            # application. Leave the row in progress and let the stale sweep
            # requeue it once the loop has reconnected.
            log.warning(
                "Database connection lost while processing %s; "
                "it will be retried.",
                application_id,
            )
        except Exception as exc:
            log.exception("Application %s failed.", application_id)
            await self.failed(conn, agent, application, exc)

    async def run_agent(
        self,
        conn: psycopg.Connection,
        agent: Agent,
        application: dict[str, Any],
        url: str,
    ) -> str:
        if application["status"] != "submitting":
            return await agent.prepare(url)
        try:
            return await agent.submit(url)
        except FormChanged as exc:
            # The form gained required fields after the candidate approved
            # it. Throwing them into a dead-end review gave no way to answer
            # them, so prepare the form again: those fields become questions
            # or get filled from the answers on file, and the candidate gets
            # a fresh approval screen.
            agent.log(
                "review",
                f"The form changed before submission: {exc} "
                "Checking what it needs now.",
            )
            conn.execute(
                """
                UPDATE agent_applications
                SET approved_snapshot = NULL,
                    approved_at = NULL,
                    updated_at = now()
                WHERE id = %s
                """,
                (application["id"],),
            )
            return await agent.prepare(url)

    async def manual(
        self,
        conn: psycopg.Connection,
        agent: Agent | None,
        application: dict[str, Any],
        message: str,
    ) -> None:
        if agent is not None and agent.clicked_submit:
            await self.unconfirmed(conn, application, message)
            return
        target = (
            "pending_approval"
            if application["status"] == "submitting"
            else "needs_input"
        )
        if agent is None:
            store.finish(
                conn,
                application["id"],
                target,
                approved_snapshot=None,
                approved_at=None,
                error=message,
            )
            self.notify(conn, application, target)
            return
        agent.manual(message, "The agent cannot continue automatically.")
        try:
            agent.checkpoint()
            store.finish(
                conn,
                application["id"],
                target,
                approved_snapshot=None,
                approved_at=None,
                error=message,
            )
            agent.log("manual", message)
        except store.Cancelled:
            return
        self.notify(conn, application, target)

    async def review(
        self,
        conn: psycopg.Connection,
        agent: Agent | None,
        application: dict[str, Any],
        message: str,
    ) -> None:
        if agent is not None and agent.clicked_submit:
            await self.unconfirmed(conn, application, message)
            return
        if agent is not None:
            agent.manual(message, "The approved details no longer match.")
            try:
                agent.checkpoint()
            except store.Cancelled:
                return
        try:
            store.finish(
                conn,
                application["id"],
                "pending_approval",
                approved_snapshot=None,
                approved_at=None,
                error=message,
            )
            store.event(
                conn,
                application["id"],
                "review",
                message,
            )
        except store.Cancelled:
            return
        self.notify(conn, application, "pending_approval")

    async def unconfirmed(
        self,
        conn: psycopg.Connection,
        application: dict[str, Any],
        message: str,
    ) -> None:
        """Submit was clicked, but the result could not be read.

        Saying "the site stopped responding" made this look like a failure,
        which invited the candidate to retry and submit a second time. Record
        the uncertainty and tell them to look for a receipt first.
        """
        try:
            store.finish(
                conn,
                application["id"],
                "unconfirmed",
                result={
                    "outcome": "submit_unreadable",
                    "error": message[:300],
                },
                error=SUBMIT_UNREADABLE_MESSAGE,
            )
        except store.Cancelled:
            return
        store.event(
            conn,
            application["id"],
            "unconfirmed",
            f"{SUBMIT_UNREADABLE_MESSAGE} ({message})",
        )
        self.notify(conn, application, "unconfirmed")

    async def missing_key(
        self,
        conn: psycopg.Connection,
        agent: Agent | None,
        application: dict[str, Any],
        exc: Exception,
    ) -> None:
        """Stop without retrying: a missing key is setup, not a flaky page."""
        if agent is not None and agent.clicked_submit:
            await self.unconfirmed(conn, application, explain(exc))
            return
        message = (
            f"{explain(exc)} Add your Gemini API key, then click “Try again”."
        )
        store.finish(
            conn,
            application["id"],
            "failed",
            approved_snapshot=None,
            approved_at=None,
            error=message,
        )
        if agent is not None:
            agent.log("manual", message)
        self.notify(conn, application, "failed")
        log.info("Application %s is missing a Gemini key.", application["id"])

    async def failed(
        self,
        conn: psycopg.Connection,
        agent: Agent | None,
        application: dict[str, Any],
        exc: Exception,
    ) -> None:
        if agent is not None and agent.clicked_submit:
            await self.unconfirmed(conn, application, explain(exc))
            return
        reason = explain(exc)
        attempts = int(application.get("attempts") or 0)
        if attempts + 1 < settings.AGENT_MAX_ATTEMPTS:
            try:
                retry_status = (
                    "approved"
                    if application["status"] == "submitting"
                    else "queued"
                )
                store.requeue(
                    conn,
                    application["id"],
                    retry_status,
                    min(60, 5 * (attempts + 1)),
                    reason,
                )
                store.event(
                    conn,
                    application["id"],
                    "retry",
                    f"Attempt {attempts + 1} failed: {reason}",
                )
            except store.Cancelled:
                return
            return
        try:
            store.finish(
                conn,
                application["id"],
                "failed",
                error=reason,
            )
            store.event(
                conn,
                application["id"],
                "failed",
                reason,
            )
        except store.Cancelled:
            return
        self.notify(conn, application, "failed", reason)


async def main() -> None:
    worker = Worker()
    try:
        await worker.run()
    except KeyboardInterrupt:
        worker.stop.set()


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    asyncio.run(main())
