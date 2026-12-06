from schemas.browser import ElementInfo, OptionInfo, PageInspection, PageSignals
from services.agent_applications import facts
from services.agent_applications.form import build_observation


def element(**kwargs) -> ElementInfo:
    return ElementInfo(**kwargs)


def test_form_groups_radios_and_separates_buttons() -> None:
    inspection = PageInspection(
        url="https://example.com/apply",
        title="Apply",
        text="Application form",
        ready_state="complete",
        errors=["Please fix this"],
        signals=PageSignals(captcha=True),
        elements=[
            element(
                id="name",
                tag="input",
                type="text",
                label="Full name",
                name="name",
                required=True,
                value="Ada Lovelace",
            ),
            element(
                id="email",
                tag="input",
                type="email",
                label="Email",
                name="email",
            ),
            element(
                id="auth-yes",
                tag="input",
                type="radio",
                label="Yes",
                name="authorized",
                value="yes",
                required=True,
                section="Work authorization",
            ),
            element(
                id="auth-no",
                tag="input",
                type="radio",
                label="No",
                name="authorized",
                value="no",
                section="Work authorization",
            ),
            element(
                id="remote",
                tag="div",
                role="radio",
                label="Remote",
                name="workplace",
            ),
            element(
                id="office",
                tag="div",
                role="radio",
                label="Office",
                name="workplace",
                checked=True,
            ),
            element(
                id="remote-input",
                tag="input",
                type="checkbox",
                label="Remote",
                name="remote",
                checked=True,
            ),
            element(
                id="remote-label",
                tag="label",
                type="checkbox",
                label="Remote",
                text="Remote",
                checked=True,
            ),
            element(
                id="country",
                tag="select",
                label="Country",
                name="country",
                required=True,
                value="us",
                options=[
                    OptionInfo(value="us", label="United States"),
                    OptionInfo(value="ca", label="Canada"),
                ],
            ),
            element(
                id="cv",
                tag="input",
                type="file",
                label="CV",
                name="cv",
                accept=".pdf",
                required=True,
            ),
            element(
                id="letter",
                tag="textarea",
                label="Cover letter",
                name="cover_letter",
                maxlength=500,
            ),
            element(id="next", tag="button", text="Next"),
            element(
                id="submit",
                tag="button",
                text="Submit application",
            ),
            element(id="apply", tag="a", text="Apply for this job"),
            element(id="site", tag="a", text="Company site"),
        ],
    )

    observation = build_observation(inspection)

    assert observation.errors == ["Please fix this"]
    assert observation.signals.captcha is True
    assert [field.label for field in observation.fields] == [
        "Full name",
        "Email",
        "Work authorization",
        "workplace",
        "Remote",
        "Country",
        "CV",
        "Cover letter",
    ]

    name, email, authorized, workplace, remote, country, cv, letter = (
        observation.fields
    )
    assert name.value == "Ada Lovelace"
    assert authorized.kind == "radio"
    assert authorized.action == "radio"
    assert authorized.required is True
    assert [option.label for option in authorized.options] == ["Yes", "No"]
    assert authorized.sensitive is True
    assert workplace.action == "click"
    assert workplace.value == "Office"
    assert remote.kind == "checkbox"
    assert remote.action == "checkbox"
    assert remote.value == "yes"
    assert country.options[0].label == "United States"
    assert country.value == "us"
    assert cv.action == "upload"
    assert letter.maxlength == 500
    assert [field.pos for field in observation.fields] == sorted(
        field.pos for field in observation.fields
    )

    assert [(button.text, button.is_submit) for button in observation.buttons] == [
        ("Next", False),
        ("Submit application", True),
        ("Apply for this job", False),
        ("Company site", False),
    ]


def test_form_names_duplicate_fields_and_skips_buttons() -> None:
    inspection = PageInspection(
        url="https://example.com",
        title="Form",
        text="",
        ready_state="complete",
        elements=[
            element(id="a", tag="input", type="text", label="Role"),
            element(id="b", tag="input", type="text", label="Role"),
            element(id="c", tag="button", text="Continue"),
        ],
    )

    observation = build_observation(inspection)

    assert [field.key for field in observation.fields] == [
        "role:text",
        "role:text#2",
    ]
    assert observation.buttons[0].is_submit is False


def test_facts_are_conservative() -> None:
    assert facts.fact_for_label("E-mail address") == "email"
    assert facts.fact_for_label("Current employer") == "current_company"
    assert facts.classify("Are you authorized to work here?") == (
        "work authorization"
    )
    assert facts.classify("Expected salary") == "compensation"
    assert facts.classify("First name") is None
    assert facts.is_personal_label("LinkedIn URL") is True
    assert facts.ungrounded_numbers(
        "Increased revenue 42% and served 1,200 users.",
        "Increased revenue and served users.",
    ) == ["1,200", "42%"]


def test_readiness_requires_cv_and_positioning() -> None:
    assert facts.readiness(None) == [
        "Upload your CV in your profile.",
        "Add a headline, current title or summary to your profile.",
    ]
    assert facts.readiness(
        {
            "cv_data": "CV",
            "headline": "Engineer",
        }
    ) == []


def test_generic_upload_labels_fall_back_to_the_field_name() -> None:
    inspection = PageInspection(
        url="https://example.com/apply",
        title="Apply",
        text="",
        ready_state="complete",
        elements=[
            element(
                id="resume",
                tag="input",
                type="file",
                label="Attach",
                name="resume",
            ),
            element(
                id="cover_letter",
                tag="input",
                type="file",
                label="Attach",
                name="cover_letter",
            ),
            element(
                id="question_1",
                tag="input",
                type="file",
                label="Attach",
                name="question_20460799004",
            ),
        ],
    )

    observation = build_observation(inspection)

    # The real name wins over the repeated "Attach" button label; an opaque
    # question id keeps the visible label rather than becoming "Question ...".
    assert [field.label for field in observation.fields] == [
        "Resume",
        "Cover Letter",
        "Attach",
    ]


def test_lever_card_questions_use_the_visible_question_text() -> None:
    # Lever renders the question in a sibling .application-label and gives the
    # control an opaque name such as cards[1dd0c1f9…][field1]. Without the
    # question text the agent could not tell an essay from a radio group, and
    # three different radio groups all looked like "SOME GROUND RULES".
    inspection = PageInspection(
        url="https://jobs.lever.co/example/apply",
        title="Apply",
        text="Application form",
        ready_state="complete",
        errors=[],
        signals=PageSignals(),
        elements=[
            element(
                id="essay",
                tag="textarea",
                question="Why do you want to work at Palantir?",
                name="cards[1dd0c1f9][field1]",
                required=True,
                section="SUPPLEMENTARY QUESTIONS",
            ),
            element(
                id="office-yes",
                tag="input",
                type="radio",
                label="Yes! ✅",
                question="Are you ok with coming to the office average 1x per week?",
                name="cards[b78c2c28][field0]",
                value="Yes! ✅",
                required=True,
                section="SOME GROUND RULES IN VWGDS",
            ),
            element(
                id="office-no",
                tag="input",
                type="radio",
                label="Please no 👎",
                question="Are you ok with coming to the office average 1x per week?",
                name="cards[b78c2c28][field0]",
                value="Please no 👎",
                required=True,
                section="SOME GROUND RULES IN VWGDS",
            ),
            element(
                id="permit-yes",
                tag="input",
                type="radio",
                label="Indeed! 🚀",
                question="Do you have permission to work in Portugal?",
                name="cards[b78c2c28][field1]",
                value="Indeed! 🚀",
                required=True,
                section="SOME GROUND RULES IN VWGDS",
            ),
            element(
                id="permit-no",
                tag="input",
                type="radio",
                label="Not yet 😵",
                question="Do you have permission to work in Portugal?",
                name="cards[b78c2c28][field1]",
                value="Not yet 😵",
                required=True,
                section="SOME GROUND RULES IN VWGDS",
            ),
        ],
    )

    observation = build_observation(inspection)
    by_label = {field.label: field for field in observation.fields}

    essay = by_label["Why do you want to work at Palantir?"]
    assert essay.kind == "textarea"
    assert essay.key.startswith("why do you want to work at palantir")

    office = by_label["Are you ok with coming to the office average 1x per week?"]
    permit = by_label["Do you have permission to work in Portugal?"]
    assert office.key != permit.key
    assert [option.label for option in office.options] == ["Yes! ✅", "Please no 👎"]
    assert [option.label for option in permit.options] == [
        "Indeed! 🚀",
        "Not yet 😵",
    ]


def test_hidden_upload_field_is_marked_invisible() -> None:
    # Recruitee keeps its whole application form inside a hidden tab. The
    # native file inputs are still collected because uploaders often hide
    # them, so the field has to remember that it could not be seen.
    inspection = PageInspection(
        url="https://example.com/o/job",
        title="Job details",
        text="",
        ready_state="complete",
        signals=PageSignals(),
        elements=[
            element(
                id="cv",
                tag="input",
                type="file",
                label="CV or resume",
                name="candidate.cv",
                required=True,
                visible=False,
            ),
            element(
                id="name",
                tag="input",
                type="text",
                label="Full name",
                name="candidate.name",
            ),
        ],
    )

    observation = build_observation(inspection)
    by_id = {field.element_id: field for field in observation.fields}

    assert by_id["cv"].visible is False
    assert by_id["name"].visible is True
