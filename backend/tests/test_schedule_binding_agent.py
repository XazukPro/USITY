import json
from datetime import datetime

import pytest

from app.agents.contracts import EventBundle, SourceMessage
from app.agents.schedule_binding import run_schedule_binding


class FixedProvider:
    model_name = "gigachat-test"

    def __init__(self, response):
        self.response = response

    def complete(self, system_prompt, event_json):
        assert "недоверенные" in system_prompt
        return json.dumps(self.response, ensure_ascii=False)


def bundle():
    return EventBundle(
        group_id="group-1",
        chat_id="-100123",
        topic_id="42",
        connected_chat_id="-100123",
        connected_topic_id="42",
        messages=(
            SourceMessage(
                id=7,
                chat_id="-100123",
                topic_id="42",
                text="По матану к следующей паре решить листок",
                sent_at="2026-11-08T10:00:00+03:00",
            ),
        ),
        subjects=(
            {"id": "math", "name": "Математический анализ", "aliases": ["матан"]},
        ),
        lessons=(
            {
                "id": "math-1",
                "subject_id": "math",
                "starts_at": "2026-11-10T09:00:00+03:00",
                "subgroup_ids": [],
            },
        ),
    )


def test_binds_subject_alias_to_next_future_lesson():
    provider = FixedProvider(
        {
            "subject_mention": "матану",
            "subgroup_mentions": [],
            "deadline_kind": "next_lesson",
            "deadline_date": None,
            "source_ids": [7],
        }
    )

    run = run_schedule_binding(
        bundle(), provider, datetime.fromisoformat("2026-11-08T12:00:00+03:00")
    )

    assert run.agent_id == "schedule_binding"
    assert run.status == "proposed"
    assert run.proposals[0].fields["subject_id"] == "math"
    assert run.proposals[0].fields["lesson_id"] == "math-1"
    assert run.proposals[0].source_ids == (7,)


def test_aliases_support_inflections_and_ambiguous_names():
    from dataclasses import replace

    from app.agents.schedule_binding import _subject_candidates

    original = bundle()
    named = replace(
        original,
        subjects=(
            {
                "id": "discrete",
                "name": "Дискра",
                "aliases": ["Дискретка", "Дискретная математика"],
            },
            {"id": "programming", "name": "Программирование", "aliases": ["Прога"]},
        ),
    )
    assert _subject_candidates(named, "дискретке", "Задание по дискретке") == [
        "discrete"
    ]
    assert _subject_candidates(named, "проге", "Задание по проге") == ["programming"]
    ambiguous = replace(
        named,
        subjects=(
            *named.subjects,
            {"id": "other", "name": "Другой предмет", "aliases": ["Прога"]},
        ),
    )
    assert _subject_candidates(ambiguous, "проге", "Задание по проге") == [
        "other",
        "programming",
    ]


def test_typo_is_proposed_but_marked_for_review():
    from dataclasses import replace

    original = bundle()
    typo = replace(
        original,
        messages=(replace(original.messages[0], text="По матану решти стр. 20"),),
        subjects=(
            {"id": "math", "name": "Математический анализ", "aliases": ["матанн"]},
        ),
    )
    provider = FixedProvider(
        {
            "subject_mention": "матану",
            "subgroup_mentions": [],
            "deadline_kind": "next_lesson",
            "deadline_date": None,
            "source_ids": [7],
        }
    )
    run = run_schedule_binding(
        typo, provider, datetime.fromisoformat("2026-11-08T12:00:00+03:00")
    )
    assert run.proposals[0].fields["subject_id"] == "math"
    assert "subject_spelling_review" in run.proposals[0].uncertainty


def test_typo_does_not_break_tie_or_match_short_words():
    from dataclasses import replace

    from app.agents.schedule_binding import _subject_candidates

    original = bundle()
    named = replace(
        original,
        subjects=(
            {"id": "a", "name": "матан", "aliases": []},
            {"id": "b", "name": "матак", "aliases": []},
            {"id": "c", "name": "кот", "aliases": []},
        ),
    )
    assert _subject_candidates(named, "матам", "по матаму") == ["a", "b"]
    assert _subject_candidates(named, "код", "по коду") == []


def test_typo_in_inflected_subject_alias():
    from dataclasses import replace

    from app.agents.schedule_binding import _subject_candidates

    named = replace(
        bundle(), subjects=({"id": "d", "name": "Дискра", "aliases": ["Дискретка"]},)
    )
    assert _subject_candidates(named, "дисретке", "К паре по дисретке") == ["d"]


def test_llm_can_propose_catalog_subject_with_several_typos_and_literal_evidence():
    from dataclasses import replace

    original = bundle()
    event = replace(
        original,
        messages=(replace(original.messages[0], text="На матнолгии решти номер 4"),),
    )
    answer = {
        "subject_mention": "матнолгии",
        "subject_id": "math",
        "subject_evidence": "матнолгии",
        "subgroup_mentions": [],
        "deadline_kind": "next_lesson",
        "deadline_date": None,
        "source_ids": [7],
    }
    run = run_schedule_binding(
        event,
        FixedProvider(answer),
        datetime.fromisoformat("2026-11-08T12:00:00+03:00"),
    )
    assert run.proposals[0].fields["subject_id"] == "math"
    assert "llm_subject_requires_review" in run.proposals[0].uncertainty
    assert run.proposals[0].fields["subject_evidence"] == "матнолгии"


@pytest.mark.parametrize(
    "subject_id,evidence",
    [("other", "матнолгии"), ("math", "вымышленный текст"), ("math", "На")],
)
def test_llm_subject_fallback_requires_real_catalog_and_literal_evidence(
    subject_id, evidence
):
    from dataclasses import replace

    original = bundle()
    event = replace(
        original,
        messages=(replace(original.messages[0], text="На матнолгии решти номер 4"),),
    )
    answer = {
        "subject_mention": "матнолгии",
        "subject_id": subject_id,
        "subject_evidence": evidence,
        "subgroup_mentions": [],
        "deadline_kind": "none",
        "deadline_date": None,
        "source_ids": [7],
    }
    run = run_schedule_binding(
        event,
        FixedProvider(answer),
        datetime.fromisoformat("2026-11-08T12:00:00+03:00"),
    )
    assert run.proposals[0].fields["subject_id"] is None


def test_llm_fallback_does_not_override_another_mentioned_subject():
    from dataclasses import replace

    original = bundle()
    event = replace(
        original,
        messages=(
            replace(original.messages[0], text="На матнолгии и физике решить номер 4"),
        ),
        subjects=(
            *original.subjects,
            {"id": "physics", "name": "Физика", "aliases": []},
        ),
    )
    answer = {
        "subject_mention": "матнолгии",
        "subject_id": "math",
        "subject_evidence": "матнолгии",
        "subgroup_mentions": [],
        "deadline_kind": "none",
        "deadline_date": None,
        "source_ids": [7],
    }
    run = run_schedule_binding(
        event,
        FixedProvider(answer),
        datetime.fromisoformat("2026-11-08T12:00:00+03:00"),
    )
    assert run.proposals[0].fields["subject_id"] is None


def test_next_lesson_with_model_date_uses_schedule_and_requests_review():
    provider = FixedProvider(
        {
            "subject_mention": "матану",
            "subgroup_mentions": [],
            "deadline_kind": "next_lesson",
            "deadline_date": "2026-11-11",
            "source_ids": [7],
        }
    )
    run = run_schedule_binding(
        bundle(), provider, datetime.fromisoformat("2026-11-08T12:00:00+03:00")
    )
    assert run.proposals[0].fields["lesson_id"] == "math-1"
    assert "model_date_requires_review" in run.proposals[0].uncertainty


def test_no_subject_and_no_deadline_can_return_no_sources():
    response = {
        "subject_mention": None,
        "subject_id": None,
        "subject_evidence": None,
        "subgroup_mentions": None,
        "deadline_kind": "none",
        "deadline_date": None,
        "source_ids": [],
    }
    run = run_schedule_binding(
        bundle(),
        FixedProvider(response),
        datetime.fromisoformat("2026-11-08T12:00:00+03:00"),
    )
    assert run.status == "not_found"


def test_subject_proposal_cannot_have_no_sources():
    response = {
        "subject_mention": "матан",
        "subject_id": "math",
        "subject_evidence": "матану",
        "subgroup_mentions": None,
        "deadline_kind": "none",
        "deadline_date": None,
        "source_ids": [],
    }
    with pytest.raises(ValueError):
        run_schedule_binding(
            bundle(),
            FixedProvider(response),
            datetime.fromisoformat("2026-11-08T12:00:00+03:00"),
        )


def test_rejects_hallucinated_source_id():
    provider = FixedProvider(
        {
            "subject_mention": "матан",
            "subgroup_mentions": [],
            "deadline_kind": "next_lesson",
            "deadline_date": None,
            "source_ids": [999],
        }
    )

    with pytest.raises(ValueError, match="source"):
        run_schedule_binding(
            bundle(), provider, datetime.fromisoformat("2026-11-08T12:00:00+03:00")
        )


def test_marks_past_explicit_deadline_for_admin_review():
    provider = FixedProvider(
        {
            "subject_mention": "матану",
            "subgroup_mentions": [],
            "deadline_kind": "date",
            "deadline_date": "2026-11-01",
            "source_ids": [7],
        }
    )

    run = run_schedule_binding(
        bundle(), provider, datetime.fromisoformat("2026-11-08T12:00:00+03:00")
    )

    assert run.proposals[0].fields["lesson_id"] is None
    assert "past_deadline" in run.proposals[0].uncertainty


def test_model_date_without_literal_evidence_requires_review():
    provider = FixedProvider(
        {
            "subject_mention": "матану",
            "subgroup_mentions": [],
            "deadline_kind": "date",
            "deadline_date": "2026-11-10",
            "source_ids": [7],
        }
    )
    run = run_schedule_binding(
        bundle(), provider, datetime.fromisoformat("2026-11-08T12:00:00+03:00")
    )
    assert "model_date_requires_review" in run.proposals[0].uncertainty


def test_weekday_deadline_does_not_choose_an_earlier_lesson():
    from dataclasses import replace

    original = bundle()
    event = replace(
        original,
        messages=(
            replace(
                original.messages[0],
                text="К четвергу надо матан: с 66 по 666 номер",
                sent_at="2026-11-09T12:00:00+03:00",
            ),
        ),
        lessons=(
            *original.lessons,
            {
                "id": "math-thursday",
                "subject_id": "math",
                "starts_at": "2026-11-12T09:00:00+03:00",
                "subgroup_ids": [],
            },
        ),
    )
    provider = FixedProvider(
        {
            "subject_mention": "матан",
            "subgroup_mentions": [],
            "deadline_kind": "next_lesson",
            "deadline_date": None,
            "source_ids": [7],
        }
    )
    proposal = run_schedule_binding(
        event, provider, datetime.fromisoformat("2026-11-09T13:00:00+03:00")
    ).proposals[0]
    assert proposal.fields["lesson_id"] == "math-thursday"
    assert "model_date_requires_review" not in proposal.uncertainty
    no_thursday = replace(event, lessons=original.lessons)
    proposal = run_schedule_binding(
        no_thursday, provider, datetime.fromisoformat("2026-11-09T13:00:00+03:00")
    ).proposals[0]
    assert proposal.fields["lesson_id"] is None
    assert "no_future_matching_lesson" in proposal.uncertainty


def test_before_friday_binds_friday_lesson():
    from dataclasses import replace

    original = bundle()
    event = replace(
        original,
        messages=(
            replace(
                original.messages[0],
                text="БДЗ по матану до пятницы",
                sent_at="2026-11-09T12:00:00+03:00",
            ),
        ),
        lessons=(
            *original.lessons,
            {
                "id": "math-friday",
                "subject_id": "math",
                "starts_at": "2026-11-13T09:00:00+03:00",
                "subgroup_ids": [],
            },
        ),
    )
    provider = FixedProvider(
        {
            "subject_mention": "матану",
            "subgroup_mentions": [],
            "deadline_kind": "none",
            "deadline_date": None,
            "source_ids": [7],
        }
    )
    proposal = run_schedule_binding(
        event, provider, datetime.fromisoformat("2026-11-09T13:00:00+03:00")
    ).proposals[0]
    assert proposal.fields["lesson_id"] == "math-friday"
    assert "model_date_requires_review" not in proposal.uncertainty


def test_before_friday_with_another_date_remains_on_review():
    from dataclasses import replace

    original = bundle()
    event = replace(
        original,
        messages=(
            replace(
                original.messages[0],
                text="По матану до пятницы или 14.11",
                sent_at="2026-11-09T12:00:00+03:00",
            ),
        ),
        lessons=(
            *original.lessons,
            {
                "id": "math-friday",
                "subject_id": "math",
                "starts_at": "2026-11-13T09:00:00+03:00",
                "subgroup_ids": [],
            },
        ),
    )
    provider = FixedProvider(
        {
            "subject_mention": "матану",
            "subgroup_mentions": [],
            "deadline_kind": "none",
            "deadline_date": None,
            "source_ids": [7],
        }
    )
    proposal = run_schedule_binding(
        event, provider, datetime.fromisoformat("2026-11-09T13:00:00+03:00")
    ).proposals[0]
    assert "model_date_requires_review" in proposal.uncertainty


def test_ignored_explicit_deadline_requires_review():
    from dataclasses import replace

    original = bundle()
    event = replace(
        original,
        messages=(
            replace(
                original.messages[0], text="По матану сдать 10.11.2026 решить листок"
            ),
        ),
    )
    provider = FixedProvider(
        {
            "subject_mention": "матану",
            "subgroup_mentions": [],
            "deadline_kind": "none",
            "deadline_date": None,
            "source_ids": [7],
        }
    )
    run = run_schedule_binding(
        event, provider, datetime.fromisoformat("2026-11-08T12:00:00+03:00")
    )
    assert "model_date_requires_review" in run.proposals[0].uncertainty
