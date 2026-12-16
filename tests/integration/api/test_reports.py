"""Reports through the API: narrative, on-demand PDF, schedules, scheduled generation,
notification and download."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from sensorsense import notify
from sensorsense.notify import NotificationResult
from sensorsense.services.reports import service as reports

from .conftest import API, create
from .test_verdicts import placeholders  # noqa: F401


class Recorder:
    name = "fake"

    def __init__(self):
        self.events = []

    def send(self, event):
        self.events.append(event)
        return NotificationResult(self.name, True, "ok")


@pytest.fixture(scope="module")
def dam(client):
    return create(client, "Report Dam", "dam", seed=6)


def test_narrative_and_pdf(client, dam, placeholders):  # noqa: F811
    url = f"{API}/assets/{dam['id']}/report"
    n = client.get(url + "/narrative").json()
    assert n["author"] == "template" and n["kind"] == "status"
    assert [x["heading"] for x in n["sections"]][0] == "Summary"
    r = client.get(url + "/pdf")
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf"
    assert r.content.startswith(b"%PDF")
    assert client.get(url + "/narrative", params={"kind": "nope"}).status_code == 422
    assert client.get(f"{API}/assets/nope/report/pdf").status_code == 404
    from sensorsense.assistant.tools import run_tool

    tool = run_tool("status_report", {"asset_id": dam["id"]})
    assert tool["sections"][0]["text"] == n["sections"][0]["text"]


def test_schedule_runs_notifies_and_downloads(client, dam, placeholders):  # noqa: F811
    aid = dam["id"]
    url = f"{API}/assets/{aid}/report-schedules"
    created = client.post(url, json={"cadence": "weekly", "hour_utc": 5})
    assert created.status_code == 201, created.text
    sch = created.json()
    assert datetime.fromisoformat(sch["next_run"]).weekday() == 0
    assert [x["id"] for x in client.get(url).json()] == [sch["id"]]
    assert client.post(url, json={"cadence": "hourly"}).status_code == 422

    rec = Recorder()
    notify.set_notifiers([rec])
    try:
        assert reports.run_due(datetime.now(UTC)) == []               # not due yet
        done = reports.run_due(datetime.now(UTC) + timedelta(days=8))
    finally:
        notify.set_notifiers(None)
    assert len(done) == 1 and rec.events[0].kind == "report.generated"
    listed = client.get(f"{API}/assets/{aid}/reports").json()
    assert listed[0]["id"] == done[0] and listed[0]["schedule_id"] == sch["id"]
    pdf = client.get(f"{API}/assets/{aid}/reports/{done[0]}/pdf")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    assert client.get(f"{API}/assets/{aid}/reports/rp-nope/pdf").status_code == 404
    after = client.get(url).json()[0]
    assert after["last_run"] and after["last_error"] is None
    assert datetime.fromisoformat(after["next_run"]) > datetime.now(UTC) + timedelta(days=8)

    assert client.delete(f"{url}/{sch['id']}").status_code == 204
    assert client.get(url).json() == []
    assert client.delete(f"{url}/{sch['id']}").status_code == 404


def test_gistm_pack_on_a_tailings_facility(client, placeholders):  # noqa: F811
    tsf = create(client, "Report TSF", "tailings", seed=8)
    assert tsf["type"] == "tailings"
    url = f"{API}/assets/{tsf['id']}/report"
    n = client.get(url + "/narrative", params={"kind": "gistm"}).json()
    assert n["kind"] == "gistm"
    heads = [x["heading"] for x in n["sections"]]
    assert heads[:2] == ["Summary", "Scope and limits"]
    assert any(h.startswith("Requirement 7.3") for h in heads)
    assert "not a conformance assessment" in n["sections"][1]["text"]
    r = client.get(url + "/pdf", params={"kind": "gistm"})
    assert r.status_code == 200 and r.content.startswith(b"%PDF")
