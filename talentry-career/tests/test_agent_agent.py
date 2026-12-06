import asyncio
import json
from uuid import uuid4

from schemas.agent import (
    AgentAction,
    AgentDecision,
    FormButton,
    FormField,
    FormObservation,
    FormOption,
    PageSignals,
)
from schemas.agent_applications import AttentionItem, PlanField
from schemas.browser import ActionResult
from services.agent_applications.agent import (
    Agent,
    FormChanged,
    _is_open_answer,
)
from services.agent_applications import agent as agent_module
from services.agent_applications import facts


class FakeTools:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, str]] = []

    async def fill_field(self, element_id: str, value: str) -> ActionResult:
        self.calls.append(("fill", element_id, value))
        return ActionResult(ok=True, message="")

    async def select_option(self, element_id: str, value: str) -> ActionResult:
        self.calls.append(("select", element_id, value))
        return ActionResult(ok=True, message="")

    async def select_combobox(
        self, element_id: str, value: str
    ) -> ActionResult:
        self.calls.append(("combobox", element_id, value))
        return ActionResult(ok=True, message="")

    async def combobox_options(self, element_id: str) -> list[str]:
        self.calls.append(("options", element_id, ""))
        return []

    async def set_checked(
        self, element_id: str, checked: bool
    ) -> ActionResult:
        self.calls.append(("checked", element_id, str(checked)))
        return ActionResult(ok=True, message="")

    async def click_element(self, element_id: str) -> ActionResult:
        self.calls.append(("click", element_id, ""))
        return ActionResult(ok=True, message="")

    async def upload_file(self, element_id: str, path: object) -> ActionResult:
        self.calls.append(("upload", element_id, str(path)))
        return ActionResult(ok=True, message="")

    async def allow_submit(self) -> None:
        self.calls.append(("allow", "", ""))

    async def watch_submissions(self) -> None:
        self.calls.append(("watch", "", ""))

    async def code_fill_state(self) -> dict[str, object] | None:
        return None

    async def blocked_submits(self) -> int:
        return 0

    async def last_submissions(
        self, limit: int = 3
    ) -> list[dict[str, object]]:
        return [
            {
                "url": "https://boards.greenhouse.io/acme/jobs/1",
                "status": 422,
                "security_code": "12345678",
                "application": True,
                "code": "invalid-security-code",
                "message": "Incorrect security code",
            }
        ][:limit]


def field(
    element_id: str,
    label: str,
    *,
    kind: str = "text",
    action: str = "fill",
    required: bool = False,
    value: str = "",
    section: str | None = None,
    options: list[FormOption] | None = None,
    visible: bool = True,
) -> FormField:
    return FormField(
        element_id=element_id,
        key=facts.normalize(label) + ":" + kind,
        label=label,
        kind=kind,
        action=action,
        required=required,
        value=value,
        section=section,
        options=options or [],
        visible=visible,
    )


def agent() -> Agent:
    value = Agent.__new__(Agent)
    value.app = {"id": uuid4()}
    value.conn = None
    value.session = None
    value.tools = FakeTools()
    value.user = {"name": "Ada Lovelace", "email": "ada@example.com"}
    value.profile = {"cv_data": "CV"}
    value.job = {"title": "Engineer"}
    value.bank = {}
    value.cv_text = "CV"
    value.facts = {
        "full_name": "Ada Lovelace",
        "first_name": "Ada",
        "last_name": "Lovelace",
        "email": "ada@example.com",
    }
    value.fields = {}
    value.attention = []
    value.warnings = []
    value.options = {}
    value.applied = set()
    value.failures = {}
    value.pinned = {}
    value._options = {}
    value._file_kinds = {}
    value._reopened = set()
    value.clicked_submit = False
    value.feedback = []
    value._pdfs = {}
    return value


def test_deterministic_uses_profile_and_asks_for_sensitive() -> None:
    value = agent()
    name = field("name", "Full name", required=True)
    authorization = field(
        "auth",
        "Work authorization",
        kind="radio",
        action="radio",
        required=True,
        section="Work authorization",
    )
    phone = field("phone", "Phone", required=True)

    entry = value.deterministic(name)
    assert entry is not None
    assert entry.value == "Ada Lovelace"
    assert entry.source == "profile"

    assert value.deterministic(authorization) is None
    assert value.pending()[0].field_key == authorization.key
    assert value.pending()[0].sensitive is True
    assert value.pending()[0].category == "work authorization"

    assert value.deterministic(phone) is None
    assert value.pending()[-1].fact_key == "phone"


def test_saved_answer_beats_asking() -> None:
    value = agent()
    value.bank = {
        facts.normalize("Phone"): {
            "question": "Phone",
            "answer": "+1 555 0100",
        }
    }
    phone = field("phone", "Phone", required=True)

    entry = value.deterministic(phone)

    assert entry is not None
    assert entry.value == "+1 555 0100"
    assert entry.status == "saved"
    assert value.pending() == []


def test_settle_fills_known_fields_and_leaves_choices_for_the_model() -> None:
    value = agent()
    name = field("name", "Full name", required=True)
    email = field("email", "Email", required=True)
    country = field(
        "country",
        "Country",
        kind="select",
        action="select",
        required=False,
        options=[
            FormOption(value="us", label="United States"),
            FormOption(value="ca", label="Canada"),
        ],
    )
    observation = FormObservation(
        url="https://example.com",
        title="Form",
        text="",
        fields=[name, email, country],
    )

    todo = asyncio.run(value.settle(observation))

    assert todo == [country]
    assert value.tools.calls == [
        ("fill", "name", "Ada Lovelace"),
        ("fill", "email", "ada@example.com"),
    ]
    assert value.fields[name.key].status == "filled"
    assert value.fields[email.key].status == "filled"

    decision = AgentDecision(
        actions=[AgentAction(type="skip", element_id="country")]
    )
    feedback, progressed = asyncio.run(
        value.execute(decision, todo, observation)
    )
    assert feedback == []
    assert progressed is True
    assert value.fields[country.key].status == "skipped"


def test_stale_questions_and_answers_are_dropped_on_one_page() -> None:
    value = agent()
    essay = field(
        "essay",
        "Why do you want to work at Palantir?",
        kind="textarea",
        required=True,
    )
    observation = FormObservation(
        url="https://example.com",
        title="Form",
        text="",
        fields=[essay],
        buttons=[
            FormButton(
                element_id="submit",
                text="Submit application",
                kind="button",
                is_submit=True,
            )
        ],
    )
    value.attention = [
        AttentionItem(
            id="old",
            kind="question",
            field_key="cards 1dd0c1f9 textarea",
            label="Cards[1Dd0C1F9 601C 48Db 8A75 8034E0676Ebf][ ]",
            question="What should I put here?",
        ),
        AttentionItem(
            id="section",
            kind="question",
            field_key="some ground rules in vwgds:radio#3",
            label="SOME GROUND RULES IN VWGDS",
            question="What should I put here?",
        ),
    ]
    value.fields["cards 1dd0c1f9 textarea"] = PlanField(
        label="Cards[1Dd0C1F9 601C 48Db 8A75 8034E0676Ebf][ ]",
        kind="textarea",
        required=True,
        value="An earlier draft",
        source="draft",
        status="draft",
    )
    value.fields["some ground rules in vwgds:radio#3"] = PlanField(
        label="SOME GROUND RULES IN VWGDS",
        kind="radio",
        required=True,
        value="Yes! ✅",
        source="user",
        status="user",
    )

    value.drop_stale_questions(observation, navigated=False)

    assert value.attention == []
    assert value.fields == {}


def test_an_answer_from_an_earlier_step_survives_navigation() -> None:
    value = agent()
    essay = field(
        "essay",
        "Why do you want to work here?",
        kind="textarea",
        required=True,
    )
    observation = FormObservation(
        url="https://example.com",
        title="Form",
        text="",
        fields=[essay],
    )
    value.fields["earlier:radio"] = PlanField(
        label="Work authorization",
        kind="radio",
        required=True,
        value="Yes",
        source="user",
        status="user",
    )

    value.drop_stale_questions(observation, navigated=True)

    assert "earlier:radio" in value.fields


def test_reasking_the_same_question_is_not_progress() -> None:
    value = agent()
    clearance = field(
        "clearance",
        "Do you hold UK security clearance?",
        kind="radio",
        action="radio",
        required=True,
    )
    observation = FormObservation(
        url="https://example.com",
        title="Form",
        text="",
        fields=[clearance],
    )
    decision = AgentDecision(
        actions=[
            AgentAction(
                type="ask",
                element_id="clearance",
                question="Do you hold UK security clearance?",
            )
        ]
    )

    _, first = asyncio.run(value.execute(decision, [clearance], observation))
    _, second = asyncio.run(value.execute(decision, [clearance], observation))

    assert first is True
    assert second is False
    assert len(value.attention) == 1


def test_submit_settle_never_fills_new_fields() -> None:
    value = agent()
    unexpected = field("new", "New required field", required=True)
    observation = FormObservation(
        url="https://example.com",
        title="Form",
        text="",
        fields=[unexpected],
    )

    todo = asyncio.run(value.settle(observation, only_approved=True))

    assert todo == [unexpected]
    assert value.tools.calls == []
    assert value.fields == {}


def test_site_reformatted_value_is_kept() -> None:
    value = agent()
    location = field("loc", "Current location")
    entry = value.entry(location, "Lagos, Nigeria", "user", "user")
    value.fields[location.key] = entry

    changed = field("loc", "Current location", value="Lagos, Lagos, Nigeria")

    assert value.adopt_site_value(changed, entry) is True
    assert entry.value == "Lagos, Lagos, Nigeria"
    assert value.warnings


def test_a_successful_fill_clears_an_old_error_note() -> None:
    value = agent()
    name = field("name", "Full name", required=True)
    entry = value.entry(
        name,
        "Ada Lovelace",
        "user",
        "user",
        note="Element 'talentry-x-f0-4' is no longer on the page.",
    )
    value.fields[name.key] = entry

    asyncio.run(value.apply_entry(name, entry))

    assert value.tools.calls == [("fill", "name", "Ada Lovelace")]
    assert entry.note is None


def test_filling_a_field_drops_a_stale_question_for_it() -> None:
    value = agent()
    country = field("country", "Country", kind="combobox", action="combobox")
    value.attention = [
        AttentionItem(
            id="country-q",
            kind="question",
            field_key=country.key,
            label="Country",
            question="Which country should I select?",
        )
    ]
    entry = value.entry(country, "Nigeria", "user", "user")
    value.fields[country.key] = entry

    asyncio.run(value.apply_entry(country, entry))

    assert value.tools.calls == [("combobox", "country", "Nigeria")]
    assert value.pending() == []


def test_different_value_is_not_adopted() -> None:
    value = agent()
    location = field("loc", "Current location")
    entry = value.entry(location, "Lagos, Nigeria", "user", "user")
    value.fields[location.key] = entry

    changed = field("loc", "Current location", value="Abuja, Nigeria")

    assert value.adopt_site_value(changed, entry) is False
    assert entry.value == "Lagos, Nigeria"
    assert value.warnings == []


def test_manual_notes_do_not_block_approval() -> None:
    from services.agent_applications.store import open_questions

    attention = [
        {"kind": "manual", "answer": None},
        {"kind": "question", "answer": "Lagos"},
    ]

    assert open_questions(attention) == []
    assert open_questions([{"kind": "question", "answer": None}]) == [
        {"kind": "question", "answer": None}
    ]


def test_saved_sensitive_answer_is_never_reused() -> None:
    value = agent()
    value.bank = {
        "q:salary expectation": {
            "question": "Salary expectation",
            "answer": "50000",
        }
    }
    salary = field("salary", "Salary expectation", required=True)

    assert value.deterministic(salary) is None
    assert value.pending()[-1].sensitive is True


def test_an_answer_is_reused_when_the_site_renames_the_field() -> None:
    value = agent()
    value.attention = [
        AttentionItem(
            id="salary",
            kind="question",
            field_key="salary:number",
            label="Salary expectation",
            question="What should I put for “Salary expectation”?",
            answer="45000",
        )
    ]
    renamed = field("salary-2", "Salary expectation", required=True)

    entry = value.user_or_saved(renamed)

    assert entry is not None
    assert entry.value == "45000"
    assert entry.status == "user"


def test_a_plan_entry_survives_a_changed_field_key() -> None:
    value = agent()
    old = field("old-key", "Current company", required=True)
    value.fields[old.key] = value.entry(old, "Glovo", "user", "user")

    renamed = field("new-key", "Current company", required=True)
    observation = FormObservation(
        url="https://example.com",
        title="Form",
        text="",
        fields=[renamed],
    )

    todo = asyncio.run(value.settle(observation))

    assert todo == []
    assert value.tools.calls == [("fill", "new-key", "Glovo")]


def test_the_same_question_is_only_asked_once() -> None:
    value = agent()
    phone = field("phone", "Phone", required=True)

    value.ask(phone, "Your profile does not have a phone.", fact_key="phone")
    value.ask(phone, "I could not determine this answer.")

    questions = [item for item in value.attention if item.kind == "question"]
    assert len(questions) == 1
    assert questions[0].label == "Phone"


def test_a_new_style_saved_answer_is_found_by_its_label() -> None:
    value = agent()
    value.bank = {
        "q:current company": {
            "question": "What should I put for “Current company”?",
            "answer": "Glovo",
        }
    }
    company = field("company-9", "Current company", required=True)

    entry = value.user_or_saved(company)

    assert entry is not None
    assert entry.value == "Glovo"
    assert entry.status == "saved"


class SubmitPage(FakeTools):
    """A submit page that loads with empty fields.

    Real sites render the form first, then the values arrive. Filling is what
    puts them there, so a read taken before the fill sees nothing.
    """

    def __init__(self, *, keep_values: bool = True) -> None:
        super().__init__()
        self.keep_values = keep_values
        self.values: dict[str, str] = {}

    async def fill_field(self, element_id: str, value: str) -> ActionResult:
        if self.keep_values:
            self.values[element_id] = value
        return await super().fill_field(element_id, value)


def submit_page(tools: SubmitPage) -> FormObservation:
    first = field("first-name", "First Name", required=True)
    first.value = tools.values.get("first-name", "")
    return FormObservation(
        url="https://example.com/apply",
        title="Apply",
        text="",
        fields=[first],
    )


def approved_name(value: Agent) -> None:
    name = field("first-name", "First Name", required=True)
    value.fields[name.key] = value.entry(
        name, "Ufuoma-oghene", "user", "user"
    )


def test_submit_reads_the_page_back_after_filling() -> None:
    value = agent()
    tools = SubmitPage()
    value.tools = tools
    approved_name(value)

    async def read() -> FormObservation:
        return submit_page(tools)

    value._read = read  # type: ignore[method-assign]

    observation = asyncio.run(value._settle_and_verify())

    # Filled once, and the value that was verified is the freshly read one.
    assert tools.calls == [("fill", "first-name", "Ufuoma-oghene")]
    assert observation.fields[0].value == "Ufuoma-oghene"


def test_submit_waits_for_a_form_that_paints_after_the_page_loads(
    monkeypatch,
) -> None:
    value = agent()

    async def no_sleep(seconds: float) -> None:
        return None

    monkeypatch.setattr(agent_module.asyncio, "sleep", no_sleep)

    blank = FormObservation(
        url="https://example.com/apply", title="", text=""
    )
    ready = FormObservation(
        url="https://example.com/apply",
        title="Apply",
        text="",
        fields=[field("first-name", "First Name", required=True)],
        buttons=[
            FormButton(
                element_id="submit",
                text="Submit Application",
                kind="button",
            )
        ],
    )
    reads = [blank, blank, ready]

    async def read() -> FormObservation:
        return reads.pop(0)

    value._read = read  # type: ignore[method-assign]

    observation = asyncio.run(value._await_form())

    # A page that is still blank is not a page without a submit button.
    assert value._submit(observation).text == "Submit Application"
    assert reads == []


def test_prepare_opens_a_hidden_apply_tab_instead_of_finishing(
    monkeypatch,
) -> None:
    value = agent()

    hidden = FormObservation(
        url="https://example.com/o/job",
        title="Job details",
        text="",
        fields=[
            field(
                "cv",
                "CV or resume",
                kind="file",
                action="upload",
                required=True,
                visible=False,
            )
        ],
        buttons=[
            FormButton(element_id="apply-tab", text="Apply", kind="button"),
            FormButton(element_id="share", text="Share job", kind="button"),
        ],
    )
    ready = FormObservation(
        url="https://example.com/o/job",
        title="Application",
        text="",
        fields=[
            field("name", "Full name", required=True),
            field(
                "cv",
                "CV or resume",
                kind="file",
                action="upload",
                required=True,
            ),
        ],
        buttons=[
            FormButton(
                element_id="send",
                text="Send",
                kind="button",
                is_submit=True,
            )
        ],
    )
    observations = [hidden, ready, ready, ready]
    finished: list[FormObservation] = []

    class Tools(FakeTools):
        async def navigate(self, url: str) -> ActionResult:
            self.calls.append(("navigate", url, ""))
            return ActionResult(ok=True, message="")

        async def dismiss_consent(self) -> bool:
            self.calls.append(("consent", "", ""))
            return False

        async def inspect_page(self) -> object:
            self.calls.append(("inspect", "", ""))
            return object()

    async def settle(observation: FormObservation) -> list[object]:
        return []

    async def draft_open_answers(observation: FormObservation) -> int:
        return 0

    async def finish_prepare(observation: FormObservation) -> str:
        finished.append(observation)
        return "pending_approval"

    value.tools = Tools()
    value.settle = settle  # type: ignore[method-assign]
    value.ensure_documents = lambda observation: None  # type: ignore[method-assign]
    value.check_blockers = lambda observation: None  # type: ignore[method-assign]
    value.checkpoint = lambda: None  # type: ignore[method-assign]
    value.draft_open_answers = draft_open_answers  # type: ignore[method-assign]
    value.drop_stale_questions = lambda observation, navigated: None  # type: ignore[method-assign]
    value.finish_prepare = finish_prepare  # type: ignore[method-assign]
    value.log = lambda *args, **kwargs: None  # type: ignore[method-assign]
    monkeypatch.setattr(
        agent_module,
        "build_observation",
        lambda _inspection: observations.pop(0),
    )

    status = asyncio.run(value.prepare("https://example.com/o/job"))

    assert status == "pending_approval"
    # The hidden tab is opened before the plan is finished, so the candidate
    # reviews the real fields instead of three invisible uploads.
    assert ("click", "apply-tab", "") in value.tools.calls
    assert finished == [ready]


def test_hidden_application_tab_is_opened_before_looking_for_submit(
    monkeypatch,
) -> None:
    value = agent()

    async def no_sleep(seconds: float) -> None:
        return None

    monkeypatch.setattr(agent_module.asyncio, "sleep", no_sleep)

    # Recruitee keeps the whole form in a hidden tab. Its file inputs are
    # still read, so the page looked like a form with only an upload field.
    hidden = FormObservation(
        url="https://example.com/o/job",
        title="Job details",
        text="",
        fields=[
            field(
                "cv",
                "CV or resume",
                kind="file",
                action="upload",
                required=True,
                visible=False,
            )
        ],
        buttons=[
            FormButton(element_id="apply-tab", text="Apply", kind="button"),
            FormButton(element_id="share", text="Share job", kind="button"),
        ],
    )
    ready = FormObservation(
        url="https://example.com/o/job",
        title="Application",
        text="",
        fields=[
            field("name", "Full name", required=True),
            field(
                "cv",
                "CV or resume",
                kind="file",
                action="upload",
                required=True,
            ),
        ],
        buttons=[
            FormButton(
                element_id="send",
                text="Send",
                kind="button",
                is_submit=True,
            )
        ],
    )
    reads = [hidden, ready]

    async def read() -> FormObservation:
        return reads.pop(0)

    value._read = read  # type: ignore[method-assign]
    value.log = lambda *args, **kwargs: None  # type: ignore[method-assign]

    observation = asyncio.run(value._await_form())

    assert ("click", "apply-tab", "") in value.tools.calls
    assert value._submit(observation).text == "Send"
    assert reads == []


def test_a_page_that_never_loaded_is_not_a_missing_button() -> None:
    from services.agent_applications.agent import _no_submit_reason

    blank = FormObservation(url="https://example.com/apply", title="", text="")
    loaded = FormObservation(
        url="https://example.com/apply",
        title="Apply",
        text="",
        fields=[field("first-name", "First Name", required=True)],
    )

    assert "never finished loading" in _no_submit_reason(blank)
    assert "submit button" in _no_submit_reason(loaded)


def test_submit_still_stops_if_the_site_keeps_the_field_empty() -> None:
    value = agent()
    tools = SubmitPage(keep_values=False)
    value.tools = tools
    approved_name(value)

    async def read() -> FormObservation:
        return submit_page(tools)

    value._read = read  # type: ignore[method-assign]

    try:
        asyncio.run(value._settle_and_verify())
    except FormChanged as exc:
        assert "First Name" in str(exc)
    else:
        raise AssertionError("a field the site never accepted must stop submit")


class PhonePage(FakeTools):
    """A site that reformats phone numbers as soon as they are typed."""

    def __init__(self, formatted: str = "+234 906 563 7151") -> None:
        super().__init__()
        self.formatted = formatted
        self.value = ""

    async def fill_field(self, element_id: str, value: str) -> ActionResult:
        if element_id == "phone":
            self.value = self.formatted
        return await super().fill_field(element_id, value)


def phone_observation(tools: PhonePage) -> FormObservation:
    phone = field("phone", "Phone", kind="tel", required=True)
    phone.value = tools.value
    return FormObservation(
        url="https://example.com/apply",
        title="Apply",
        text="",
        fields=[phone],
    )


def approved_phone(value: Agent) -> None:
    phone = field("phone", "Phone", kind="tel", required=True)
    value.fields[phone.key] = value.entry(
        phone, "+2349065637151", "profile", "filled"
    )


def test_site_phone_formatting_is_not_a_different_answer() -> None:
    value = agent()
    phone = field("phone", "Phone", kind="tel", required=True)
    phone.value = "+234 906 563 7151"
    entry = value.entry(phone, "+2349065637151", "profile", "filled")

    assert value.matches(phone, entry) is True


def test_a_genuinely_different_phone_is_still_a_change() -> None:
    value = agent()
    phone = field("phone", "Phone", kind="tel", required=True)
    phone.value = "+234 906 563 7152"
    entry = value.entry(phone, "+2349065637151", "profile", "filled")

    assert value.matches(phone, entry) is False


def test_submit_accepts_a_phone_the_site_reformatted() -> None:
    value = agent()
    tools = PhonePage()
    value.tools = tools
    approved_phone(value)

    async def read() -> FormObservation:
        return phone_observation(tools)

    value._read = read  # type: ignore[method-assign]

    observation = asyncio.run(value._settle_and_verify())

    assert tools.calls == [("fill", "phone", "+2349065637151")]
    assert observation.fields[0].value == "+234 906 563 7151"


def test_submit_stops_when_the_site_shows_a_different_phone() -> None:
    value = agent()
    tools = PhonePage(formatted="+234 906 563 7152")
    value.tools = tools
    approved_phone(value)

    async def read() -> FormObservation:
        return phone_observation(tools)

    value._read = read  # type: ignore[method-assign]

    try:
        asyncio.run(value._settle_and_verify())
    except FormChanged as exc:
        assert "Phone" in str(exc)
    else:
        raise AssertionError("a different phone number must stop submit")


# --- read_outcome: emailed verification codes and honest hand-offs ---------


def greenhouse_observation() -> FormObservation:
    """The AI Squared / Greenhouse page after the submit click."""
    code = field("code", "Security code")
    return FormObservation(
        url="https://job-boards.greenhouse.io/aisquared/jobs/4604010006",
        title="Machine Learning Engineer",
        text=(
            "A verification code was sent to ada@example.com. To submit your "
            "application, enter the 8-character code to confirm you’re a "
            "human."
        ),
        fields=[code],
    )


class Shot:
    """Stand-in for BrowserSession.screenshot_jpeg()."""

    async def screenshot_jpeg(self) -> bytes:
        return b"jpeg"


def code_challenge_with_button() -> FormObservation:
    """The challenge page once the submit button is visible."""
    return FormObservation(
        url=greenhouse_observation().url,
        title="Machine Learning Engineer",
        text=greenhouse_observation().text,
        fields=[field("code", "Security code")],
        buttons=[
            FormButton(
                element_id="code-submit",
                text="Submit application",
                kind="button",
                is_submit=True,
            )
        ],
    )


def plain_form_observation() -> FormObservation:
    return FormObservation(
        url="https://example.com/apply",
        title="Apply",
        text="Tell us about yourself, then submit your application.",
        fields=[field("name", "Full name")],
    )


def test_verification_code_page_is_detected() -> None:
    from services.agent_applications.agent import _verification_challenge

    assert _verification_challenge(greenhouse_observation()) is True
    assert _verification_challenge(plain_form_observation()) is False
    # A postal-code validation error must not look like a code challenge.
    postal = FormObservation(
        url="https://example.com/apply",
        title="Apply",
        text="Enter a valid postal code.",
        fields=[field("postal", "Postal code")],
    )
    assert _verification_challenge(postal) is False


def test_code_submit_button_ignores_resend() -> None:
    from services.agent_applications.agent import _code_submit_button

    observation = code_challenge_with_button().model_copy(
        update={
            "buttons": [
                FormButton(
                    element_id="resend",
                    text="Resend code",
                    kind="button",
                ),
                FormButton(
                    element_id="code-submit",
                    text="Submit application",
                    kind="button",
                    is_submit=True,
                ),
            ]
        }
    )
    picked = _code_submit_button(observation)
    assert picked is not None and picked.element_id == "code-submit"

    # If resending is the only button, there is nothing to submit with: the
    # user must be asked again rather than have the page re-mailed at them.
    only_resend = observation.model_copy(
        update={"buttons": [observation.buttons[0]]}
    )
    assert _code_submit_button(only_resend) is None


def test_code_submit_button_prefers_submit_over_apply() -> None:
    from services.agent_applications.agent import (
        _code_submit_button,
        _code_submit_buttons,
    )

    # Greenhouse keeps an "Apply" button at the top of the job page. It is not
    # the button that sends the code, and clicking it loses the filled boxes.
    observation = code_challenge_with_button().model_copy(
        update={
            "buttons": [
                FormButton(
                    element_id="open-form",
                    text="Apply",
                    kind="button",
                ),
                FormButton(
                    element_id="resend",
                    text="Resend code",
                    kind="button",
                ),
                FormButton(
                    element_id="code-submit",
                    text="Submit application",
                    kind="button",
                    is_submit=True,
                ),
            ]
        }
    )
    picked = _code_submit_button(observation)
    assert picked is not None and picked.element_id == "code-submit"
    ordered = _code_submit_buttons(observation)
    assert [button.element_id for button in ordered] == ["code-submit"]


def test_read_outcome_holds_the_page_and_submits_the_code(
    monkeypatch,
) -> None:
    from services.agent_applications import agent as module

    value = agent()
    finished: dict[str, object] = {}
    held: dict[str, object] = {}
    observations = [
        greenhouse_observation(),
        code_challenge_with_button(),
        # Inspected again after the code is filled, to pick up the now-enabled
        # submit button.
        code_challenge_with_button(),
        FormObservation(
            url="https://job-boards.greenhouse.io/thanks",
            title="Thanks",
            text="Thank you for applying.",
            fields=[],
            signals=PageSignals(confirmation=True),
        ),
    ]

    class Tools(FakeTools):
        async def inspect_page(self) -> object:
            return object()  # build_observation is patched below

        async def allow_submit(self) -> None:
            self.calls.append(("allow", "", ""))

    async def no_sleep(_seconds: float) -> None:
        return None

    monkeypatch.setattr(module.asyncio, "sleep", no_sleep)
    monkeypatch.setattr(
        module,
        "build_observation",
        lambda _inspection: observations.pop(0),
    )
    monkeypatch.setattr(
        module.store,
        "hold_for_code",
        lambda conn, app, plan, attention, shot=None: held.update(
            plan=plan, attention=attention
        ),
    )
    monkeypatch.setattr(
        module.store,
        "code_state",
        lambda conn, app: {
            "status": "awaiting_code",
            "attention": [{"kind": "code", "answer": "12345678"}],
        },
    )
    monkeypatch.setattr(module.store, "touch", lambda *a, **k: None)
    monkeypatch.setattr(module.store, "notify", lambda *a, **k: None)
    monkeypatch.setattr(module.store, "refresh_attention", lambda *a, **k: [])
    monkeypatch.setattr(module.store, "checkpoint", lambda *a, **k: None)
    monkeypatch.setattr(
        module.store,
        "finish",
        lambda conn, app, status, **cols: finished.update(
            status=status, **cols
        ),
    )
    monkeypatch.setattr(module.store, "event", lambda *a, **k: None)
    value.tools = Tools()
    value.session = Shot()

    assert asyncio.run(value.read_outcome()) == "submitted"
    assert held["attention"][0]["kind"] == "code"
    assert ("fill", "code", "12345678") in value.tools.calls
    assert ("click", "code-submit", "") in value.tools.calls
    assert finished["status"] == "submitted"
    assert finished["attention"] == []


def test_a_refused_code_reports_the_employers_answer(monkeypatch) -> None:
    from services.agent_applications import agent as module

    value = agent()
    events: list[tuple[str, str, dict[str, object]]] = []

    class Tools(FakeTools):
        async def inspect_page(self) -> object:
            return object()  # build_observation is patched below

    async def no_sleep(_seconds: float) -> None:
        return None

    monkeypatch.setattr(module.asyncio, "sleep", no_sleep)
    monkeypatch.setattr(
        module,
        "build_observation",
        lambda _inspection: code_challenge_with_button(),
    )
    monkeypatch.setattr(
        module.store,
        "event",
        lambda conn, app, kind, message, data=None: events.append(
            (kind, message, data or {})
        ),
    )
    value.tools = Tools()
    value.session = Shot()

    assert asyncio.run(value._submit_code("12345678")) is None
    kind, message, data = events[-1]
    assert kind == "code"
    assert message == "The employer did not accept the code."
    # The employer's own answer is kept, so a refusal is never guessed at.
    submissions = data["submissions"]
    assert submissions[0]["status"] == 422
    assert submissions[0]["code"] == "invalid-security-code"
    assert data["submit_disabled"] is None


def test_read_outcome_hands_off_when_there_is_no_code_box(monkeypatch) -> None:
    from services.agent_applications import agent as module

    value = agent()
    finished: dict[str, object] = {}
    human_check = FormObservation(
        url="https://example.com/apply",
        title="Apply",
        text="Please confirm you’re a human before continuing.",
        fields=[],
    )

    class Tools:
        async def inspect_page(self) -> object:
            return object()

    class Shot:
        async def screenshot_jpeg(self) -> bytes:
            return b"jpeg"

    async def no_sleep(_seconds: float) -> None:
        return None

    monkeypatch.setattr(module.asyncio, "sleep", no_sleep)
    monkeypatch.setattr(module, "build_observation", lambda _i: human_check)
    monkeypatch.setattr(
        module.store,
        "finish",
        lambda conn, app, status, **cols: finished.update(status=status, **cols),
    )
    monkeypatch.setattr(module.store, "event", lambda *a, **k: None)
    value.tools = Tools()
    value.session = Shot()

    assert asyncio.run(value.read_outcome()) == "unconfirmed"
    assert finished["status"] == "unconfirmed"
    assert finished["result"]["outcome"] == "verification_code"
    assert "It went through" in str(finished["error"])


def test_read_outcome_closes_the_page_when_no_code_is_entered(
    monkeypatch,
) -> None:
    from services.agent_applications import agent as module

    value = agent()
    finished: dict[str, object] = {}

    class Tools:
        async def inspect_page(self) -> object:
            return object()

    class Shot:
        async def screenshot_jpeg(self) -> bytes:
            return b"jpeg"

    async def no_sleep(_seconds: float) -> None:
        return None

    monkeypatch.setattr(module.asyncio, "sleep", no_sleep)
    monkeypatch.setattr(
        module, "build_observation", lambda _i: greenhouse_observation()
    )
    monkeypatch.setattr(module.store, "hold_for_code", lambda *a, **k: None)
    monkeypatch.setattr(module.store, "notify", lambda *a, **k: None)
    monkeypatch.setattr(module.settings, "AGENT_CODE_WAIT_SECONDS", 0)
    monkeypatch.setattr(module.store, "refresh_attention", lambda *a, **k: [])
    monkeypatch.setattr(module.store, "checkpoint", lambda *a, **k: None)
    monkeypatch.setattr(
        module.store,
        "finish",
        lambda conn, app, status, **cols: finished.update(status=status, **cols),
    )
    monkeypatch.setattr(module.store, "event", lambda *a, **k: None)
    value.tools = Tools()
    value.session = Shot()

    assert asyncio.run(value.read_outcome()) == "unconfirmed"
    assert finished["result"]["outcome"] == "code_timeout"
    assert "security code was not entered" in str(finished["error"]).lower()
    assert "Try again" in str(finished["error"])


def test_read_outcome_says_the_form_was_not_accepted(monkeypatch) -> None:
    from services.agent_applications import agent as module

    value = agent()
    finished: dict[str, object] = {}

    class Tools:
        async def inspect_page(self) -> object:
            return object()

    class Shot:
        async def screenshot_jpeg(self) -> bytes:
            return b"jpeg"

    async def no_sleep(_seconds: float) -> None:
        return None

    monkeypatch.setattr(module.asyncio, "sleep", no_sleep)
    monkeypatch.setattr(
        module,
        "build_observation",
        lambda _inspection: plain_form_observation(),
    )
    monkeypatch.setattr(
        module.store,
        "finish",
        lambda conn, app, status, **cols: finished.update(
            status=status, **cols
        ),
    )
    monkeypatch.setattr(module.store, "event", lambda *args, **kwargs: None)
    value.tools = Tools()
    value.session = Shot()

    assert asyncio.run(value.read_outcome()) == "unconfirmed"
    assert finished["result"]["outcome"] == "form_still_present"
    assert "did not accept" in str(finished["error"])
    assert "It went through" in str(finished["error"])


def test_read_outcome_names_a_captcha_instead_of_the_form(monkeypatch) -> None:
    """A challenge the candidate can see is worth saying; a form is not."""
    from services.agent_applications import agent as module

    value = agent()
    finished: dict[str, object] = {}
    observation = FormObservation(
        url="https://example.com/apply",
        title="Apply",
        text="Submit your application",
        fields=[
            FormField(
                element_id="name",
                key="name:text",
                label="Name",
                kind="text",
                action="fill",
            )
        ],
        buttons=[
            FormButton(
                element_id="submit",
                text="Submit application",
                kind="button",
                is_submit=True,
            )
        ],
        signals=PageSignals(captcha=True),
    )

    class Tools:
        async def inspect_page(self) -> object:
            return object()

    class Shot:
        async def screenshot_jpeg(self) -> bytes:
            return b"jpeg"

    async def no_sleep(_seconds: float) -> None:
        return None

    monkeypatch.setattr(module.asyncio, "sleep", no_sleep)
    monkeypatch.setattr(
        module, "build_observation", lambda _inspection: observation
    )
    monkeypatch.setattr(module.store, "event", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        module.store,
        "finish",
        lambda conn, app, status, **cols: finished.update(
            status=status, **cols
        ),
    )
    value.tools = Tools()
    value.session = Shot()

    assert asyncio.run(value.read_outcome()) == "captcha"
    assert "CAPTCHA" in str(finished["error"])
    assert finished["result"]["outcome"] == "captcha"
    # The candidate is shown the page with the puzzle on it, not an old one.
    assert finished["screenshot"]


def test_read_outcome_admits_it_cannot_confirm_without_claiming_failure(
    monkeypatch,
) -> None:
    from schemas.agent import FormObservation
    from services.agent_applications import agent as module

    value = agent()
    finished: dict[str, object] = {}
    gone = FormObservation(
        url="https://example.com/thanks",
        title="Thanks",
        text="Thank you for your interest.",
        fields=[],
    )

    class Tools:
        async def inspect_page(self) -> object:
            return object()

    class Shot:
        async def screenshot_jpeg(self) -> bytes:
            return b"jpeg"

    async def no_sleep(_seconds: float) -> None:
        return None

    monkeypatch.setattr(module.asyncio, "sleep", no_sleep)
    monkeypatch.setattr(module, "build_observation", lambda _i: gone)
    monkeypatch.setattr(
        module.store,
        "finish",
        lambda conn, app, status, **cols: finished.update(
            status=status, **cols
        ),
    )
    monkeypatch.setattr(module.store, "event", lambda *args, **kwargs: None)
    value.tools = Tools()
    value.session = Shot()

    assert asyncio.run(value.read_outcome()) == "unconfirmed"
    assert finished["result"]["outcome"] == "no_confirmation"
    assert "probably went through" in str(finished["error"])


def test_verification_code_is_detected_even_without_a_visible_field() -> None:
    from schemas.agent import FormObservation
    from services.agent_applications.agent import _verification_challenge

    # Some sites put the code input inside an iframe the inspector cannot see.
    observation = FormObservation(
        url="https://example.com/verify",
        title="Verify",
        text="A verification code was sent to ada@example.com.",
        fields=[],
    )

    assert _verification_challenge(observation) is True


def test_wrong_code_is_asked_again_instead_of_sent_for_review(
    monkeypatch,
) -> None:
    from services.agent_applications import agent as module

    value = agent()
    finished: dict[str, object] = {}
    rejected = greenhouse_observation().model_copy(
        update={"errors": ["That code is invalid."]}
    )

    class Tools:
        async def inspect_page(self) -> object:
            return object()

    class Shot:
        async def screenshot_jpeg(self) -> bytes:
            return b"jpeg"

    async def no_sleep(_seconds: float) -> None:
        return None

    monkeypatch.setattr(module.asyncio, "sleep", no_sleep)
    monkeypatch.setattr(module, "build_observation", lambda _i: rejected)
    monkeypatch.setattr(
        module.store,
        "finish",
        lambda conn, app, status, **cols: finished.update(status=status),
    )
    monkeypatch.setattr(module.store, "event", lambda *a, **k: None)
    value.tools = Tools()
    value.session = Shot()

    # After a code is entered the page still asking means "try again", not
    # "the employer rejected your application".
    assert asyncio.run(value.read_outcome(allow_code=False)) == "challenge"
    assert finished == {}


class FailingCombobox(FakeTools):
    """A dropdown that keeps rejecting the candidate's answer."""

    async def select_combobox(
        self, element_id: str, value: str
    ) -> ActionResult:
        self.calls.append(("combobox", element_id, value))
        return ActionResult(
            ok=False,
            message=f"Option '{value}' is not available.",
            options=["Lagos", "Abuja", "Port Harcourt"],
        )


def _answered_city_agent() -> tuple[Agent, FormField, FormObservation]:
    value = agent()
    value.tools = FailingCombobox()
    city = field(
        "city",
        "Location (City)",
        kind="combobox",
        action="combobox",
        required=True,
    )
    value.attention = [
        AttentionItem(
            id="q-city",
            kind="question",
            field_key=city.key,
            label=city.label,
            question=f"What should I put for “{city.label}”?",
            answer="Lagos, Nigeria",
        )
    ]
    observation = FormObservation(
        url="https://example.com",
        title="Form",
        text="",
        fields=[city],
    )
    return value, city, observation


def test_a_failed_choice_hands_off_instead_of_asking_again() -> None:
    value, city, observation = _answered_city_agent()

    first = asyncio.run(value.settle(observation))
    assert first == [city]
    # The candidate's answer is still there: the site, not the answer, is
    # the problem. Re-asking would just produce the same rejected value.
    assert value.pending() == []

    second = asyncio.run(value.settle(observation))
    assert second == []
    assert value.fields[city.key].status == "failed"
    # The real choices are kept so the review screen can show a picker.
    assert value.fields[city.key].options == [
        "Lagos",
        "Abuja",
        "Port Harcourt",
    ]

    manual = [item for item in value.attention if item.kind == "manual"]
    assert len(manual) == 1
    assert manual[0].field_key == city.key
    assert "Lagos" in (manual[0].why or "")
    assert value.blocked(city) is True

    # Once handed off, the field is not sent back to the model.
    assert asyncio.run(value.settle(observation)) == []
    assert value.tools.calls.count(("combobox", "city", "Lagos, Nigeria")) == 2


def test_a_retry_forgets_stale_fill_errors() -> None:
    value, city, _observation = _answered_city_agent()
    value.warnings = [
        f"Could not fill “{city.label}”: timeout",
        f"I could not fill “{city.label}” automatically.",
        "Check the CV dates.",
    ]
    value.attention.append(
        AttentionItem(
            id="m-city",
            kind="manual",
            field_key=city.key,
            label=city.label,
            question=f"I could not fill “{city.label}”.",
        )
    )

    value._reset_failures()

    assert value.warnings == ["Check the CV dates."]
    assert all(item.kind != "manual" for item in value.attention)
    assert value.blocked(city) is False


def test_finish_prepare_reports_failed_when_only_a_handoff_remains(
    monkeypatch,
) -> None:
    from services.agent_applications import agent as module

    value, _city, observation = _answered_city_agent()
    asyncio.run(value.settle(observation))
    asyncio.run(value.settle(observation))
    finished: dict[str, object] = {}
    logged: list[tuple[str, str]] = []

    class Shot:
        async def screenshot_jpeg(self) -> bytes:
            return b"jpeg"

        async def save_storage_state(self) -> dict[str, object]:
            return {}

    monkeypatch.setattr(module.store, "refresh_attention", lambda *a: [])
    monkeypatch.setattr(module.store, "checkpoint", lambda *a, **k: None)
    monkeypatch.setattr(module.store, "event", lambda *a, **k: None)
    monkeypatch.setattr(
        module.store,
        "finish",
        lambda conn, app, status, **cols: finished.update(status=status),
    )
    value.session = Shot()
    value.log = lambda kind, message, data=None: logged.append((kind, message))

    assert asyncio.run(value.finish_prepare(observation)) == "failed"
    assert finished == {"status": "failed"}
    assert logged and logged[0][0] == "failed"
    # Nothing was put back on the questions screen.
    assert [item for item in value.pending() if item.kind == "question"] == []


def test_an_invalid_select_answer_is_reasked_with_the_real_choices() -> None:
    value = agent()
    consent = field(
        "consent",
        "Data privacy consent",
        kind="select",
        action="select",
        required=True,
        options=[
            FormOption(value="ack", label="I Acknowledge"),
            FormOption(value="no", label="I Do Not Acknowledge"),
        ],
    )
    value.attention = [
        AttentionItem(
            id="q-consent",
            kind="question",
            field_key=consent.key,
            label=consent.label,
            question=f"What should I put for “{consent.label}”?",
            answer="Yes",
        )
    ]
    observation = FormObservation(
        url="https://example.com",
        title="Form",
        text="",
        fields=[consent],
    )

    todo = asyncio.run(value.settle(observation))

    # The old answer is cleared and the site's real choices are attached, so
    # the UI shows a picker instead of the free-text box that failed.
    assert todo == []
    item = value.attention[0]
    assert item.answer is None
    assert item.options == ["I Acknowledge", "I Do Not Acknowledge"]
    assert item.id in value._reopened


def test_essay_fields_are_recognised_and_factual_ones_are_not() -> None:
    assert _is_open_answer(
        field("why", "Why do you want to join us?", kind="textarea", required=True)
    )
    assert _is_open_answer(
        field(
            "exp",
            "What are your relevant experiences for this role?",
            required=True,
        )
    )
    assert _is_open_answer(
        field("proj", "What is your best project?", required=True)
    )
    assert not _is_open_answer(
        field("loc", "Current location", required=True)
    )
    assert not _is_open_answer(
        field("sal", "Salary expectations", required=True)
    )
    assert not _is_open_answer(
        field("name", "Full name", required=True)
    )


def test_essay_questions_are_written_instead_of_asked(monkeypatch) -> None:
    value = agent()
    value._api_key = "test-key"
    value.cv_text = "Ada built a payments API in Python at Acme."
    why = field(
        "why", "Why do you want to join us?", kind="textarea", required=True
    )
    spike = field(
        "spike",
        "What is your spike (idiosyncratic strength)?",
        kind="textarea",
        required=True,
    )
    salary = field("salary", "Salary expectations", required=True)
    value.attention = [
        AttentionItem(
            id="why-q",
            kind="question",
            field_key=why.key,
            label=why.label,
            question=f"What should I put for “{why.label}”?",
        ),
        AttentionItem(
            id="spike-q",
            kind="question",
            field_key=spike.key,
            label=spike.label,
            question=f"What should I put for “{spike.label}”?",
        ),
    ]
    observation = FormObservation(
        url="https://example.com",
        title="Form",
        text="",
        fields=[why, spike, salary],
    )
    seen: dict[str, list[str]] = {}

    def fake_generate_json(**kwargs: object) -> dict[str, object]:
        payload = json.loads(str(kwargs["input"]))
        seen["questions"] = [
            question["element_id"] for question in payload["questions"]
        ]
        return {
            "answers": [
                {
                    "element_id": "why",
                    "text": "I have built payment APIs in Python and want to "
                    "do that at a larger scale.",
                },
                {
                    "element_id": "spike",
                    "text": "My spike is turning vague product ideas into "
                    "small, reliable services.",
                },
            ]
        }

    monkeypatch.setattr(agent_module, "generate_json", fake_generate_json)
    monkeypatch.setattr(agent_module.store, "event", lambda *a, **k: None)

    filled = asyncio.run(value.draft_open_answers(observation))

    assert filled == 2
    # Salary is sensitive, so it is still the candidate's to answer.
    assert seen["questions"] == ["why", "spike"]
    assert ("fill", "why", value.fields[why.key].value) in value.tools.calls
    assert value.fields[why.key].status == "draft"
    assert value.fields[spike.key].status == "draft"
    # The stale questions are gone because the agent answered them.
    assert value.attention == []


def test_cover_letter_upload_is_recognised_from_name_or_section() -> None:
    from services.agent_applications.agent import (
        _document_kind,
        _is_open_answer,
    )

    by_section = field(
        "letter",
        "Attach",
        kind="file",
        action="upload",
        required=False,
        section="Cover Letter",
    )
    resume = field(
        "resume",
        "Attach",
        kind="file",
        action="upload",
        required=True,
        section="Resume/CV",
    )
    textarea = field(
        "letter-text",
        "Cover Letter",
        kind="textarea",
        required=False,
    )

    assert _document_kind(by_section) == "cover_letter"
    assert _document_kind(resume) == "cv"
    # A cover-letter box must never become a generated essay question.
    assert not _is_open_answer(textarea)


def test_two_unlabelled_uploads_split_cv_and_cover_letter() -> None:
    value = agent()
    resume = FormField(
        element_id="resume",
        key="resume:file",
        label="Attach",
        kind="file",
        action="upload",
        required=True,
    )
    letter = FormField(
        element_id="letter",
        key="letter:file",
        label="Attach",
        kind="file",
        action="upload",
        required=False,
    )
    observation = FormObservation(
        url="https://example.com",
        title="Form",
        text="",
        fields=[resume, letter],
    )

    kinds = value.file_kinds(observation)

    assert kinds == {resume.key: "cv", letter.key: "cover_letter"}


def test_optional_cover_letter_slot_triggers_generation(monkeypatch) -> None:
    value = agent()
    value._api_key = "test-key"
    value.fields = {}
    value.doc = lambda kind: (
        {"version": 1, "content": "CV"} if kind == "cv" else None
    )
    letter = field(
        "letter",
        "Attach",
        kind="file",
        action="upload",
        required=False,
        section="Cover Letter",
    )
    observation = FormObservation(
        url="https://example.com",
        title="Form",
        text="",
        fields=[letter],
    )
    added: list[tuple[str, str]] = []

    def fake_generate_letter(*args: object, **kwargs: object):
        return "Dear Hiring Team,\n\nI am interested.\n", []

    def fake_add_doc(
        conn: object,
        application_id: object,
        kind: str,
        content: str,
        origin: str,
        notes: list[str],
        pdf: bytes | None = None,
    ) -> int:
        added.append((kind, origin))
        return 1

    monkeypatch.setattr(
        agent_module.documents, "generate_cover_letter", fake_generate_letter
    )
    monkeypatch.setattr(agent_module.store, "add_doc", fake_add_doc)
    monkeypatch.setattr(agent_module.store, "event", lambda *a, **k: None)

    value.ensure_documents(observation)

    # The slot is optional, but it exists, so the letter is prepared for it.
    assert ("cover_letter", "generated") in added


# --- a submit whose result cannot be read is not a failure -----------------


def test_unreadable_submit_is_recorded_as_an_unknown_outcome(monkeypatch) -> None:
    value = agent()
    captured: dict[str, object] = {}

    def fake_finish(
        conn: object,
        application_id: object,
        status: str,
        **columns: object,
    ) -> None:
        captured["status"] = status
        captured.update(columns)

    monkeypatch.setattr(agent_module.store, "finish", fake_finish)
    monkeypatch.setattr(value, "log", lambda *args, **kwargs: None)

    value._record_unreadable_submit(TimeoutError("Timeout 30000ms exceeded"))

    assert captured["status"] == "unconfirmed"
    result = captured["result"]
    assert isinstance(result, dict)
    assert result["outcome"] == "submit_unreadable"
    message = captured["error"]
    assert isinstance(message, str)
    # The candidate must be told the submit was clicked, not that it failed.
    assert "may already have gone through" in message
    assert "second time" in message
