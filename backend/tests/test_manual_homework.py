"""Manual group homework must respect role, group and lesson boundaries."""

from sqlalchemy.orm import Session

from app.models import Assignment, Draft


def test_admin_can_create_manual_homework_and_student_sees_it(setup):
    s = setup
    path = f"/groups/{s['group']}/assignments/manual"
    auth = {"Authorization": "Bearer " + s["users"]["admin"]}
    response = s["client"].post(
        path,
        headers=auth,
        json={"lesson_id": s["lesson"], "text": "Решить № 4", "subgroups": []},
    )
    assert response.status_code == 201, response.text
    aid = response.json()["assignment_id"]
    with Session(s["engine"]) as db:
        assignment = db.get(Assignment, aid)
        assert assignment.text == "Решить № 4"
        draft = db.get(Draft, assignment.draft_id)
        assert draft.status == "approved"
        assert draft.decided_by == s["users"]["admin"]
        assert draft.model_output["kind"] == "manual"
    student = {"Authorization": "Bearer " + s["users"]["student"]}
    rows = s["client"].get(f"/groups/{s['group']}/assignments", headers=student).json()
    assert any(row["id"] == aid for row in rows)


def test_manual_homework_forbidden_or_bad_lesson_is_not_published(setup):
    s = setup
    path = f"/groups/{s['group']}/assignments/manual"
    body = {"lesson_id": s["lesson"], "text": "Задание"}
    assert (
        s["client"]
        .post(
            path,
            json=body,
            headers={"Authorization": "Bearer " + s["users"]["student"]},
        )
        .status_code
        == 403
    )
    headers = {"Authorization": "Bearer " + s["users"]["admin"]}
    for lid, expected in [(s["past"], 422), (s["other_lesson"], 404)]:
        assert (
            s["client"]
            .post(path, json={**body, "lesson_id": lid}, headers=headers)
            .status_code
            == expected
        )
    assert (
        s["client"].get(f"/groups/{s['group']}/assignments", headers=headers).json()
        == []
    )
