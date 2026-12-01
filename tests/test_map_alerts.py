"""Tests for reading the outage map alert (banner)."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from peco import AlertResults, BadJSONError, HttpError, PecoOutageApi
from peco.const import API_URL, SCHEDULED_ALERT_DATA_URL, SCHEDULED_ALERTS_URL

# Trimmed from the live responses of 2026-11-28, while PECO showed a banner.
ALERT_DEPLOYMENT_ID = "f1a6a906-401b-448d-ad50-365ea46dfa18"
ALERT_ID = "6efaeb59-ac02-4b1f-b3ff-9ed0ab7213c0"
CONTENT = (
    "<p>\u200bPECO crews are working around the clock to restore service."
    "<br />You can check your restoration status "
    '<a href="https://www.peco.com">online</a>. We thank you for your patience.</p>'
)


def _alert(**changes: Any) -> dict[str, Any]:
    alert = {
        "id": ALERT_ID,
        "archived": None,
        "startTime": "2026-11-27T21:00:00.000+00:00",
        "endTime": None,
        "position": "TOP",
        "data": [{"localeCode": "EN-US", "bannerTitle": "Outage Map Banner"}],
    }
    alert.update(changes)
    return alert


def _listing(*alerts: dict[str, Any]) -> dict[str, Any]:
    return {"_embedded": {"scheduledAlertResourceList": list(alerts)}}


def _current_state(alert_deployment_id: str | None) -> dict[str, Any]:
    return {"controlCenter": {"alertDeploymentId": alert_deployment_id}}


BANNER_STATE = _current_state(ALERT_DEPLOYMENT_ID)

ALERT_DATA = {
    "data": [
        {"localeCode": "EN-US", "bannerTitle": "Outage Map Banner", "content": CONTENT},
    ],
}


class _Response:
    def __init__(self, status: int, body: Any) -> None:
        self.status = status
        self._body = body

    async def json(self, **kwargs: Any) -> Any:
        return self._body

    async def __aenter__(self) -> _Response:  # noqa: PYI034
        return self

    async def __aexit__(self, *args: object) -> None:
        return None


class _Session:
    """Stands in for aiohttp.ClientSession: answers GETs from a URL map."""

    def __init__(self, responses: dict[str, tuple[int, Any]]) -> None:
        self.responses = responses
        self.requested: list[str] = []

    def get(self, url: str) -> _Response:
        self.requested.append(url)
        status, body = self.responses[url]
        return _Response(status, body)


def _get_alerts(responses: dict[str, tuple[int, Any]]) -> tuple[AlertResults, _Session]:
    session = _Session(responses)
    result = asyncio.run(PecoOutageApi().get_map_alerts(session))  # type: ignore[arg-type]
    return result, session


def test_active_banner() -> None:
    """The active banner's title and plain-text content are returned."""
    result, session = _get_alerts(
        {
            API_URL: (200, BANNER_STATE),
            SCHEDULED_ALERTS_URL: (200, _listing(_alert())),
            SCHEDULED_ALERT_DATA_URL.format(ALERT_ID): (200, ALERT_DATA),
        },
    )
    assert result.alert_title == "Outage Map Banner"
    assert result.alert_content == (
        "PECO crews are working around the clock to restore service.\n\n"
        "You can check your restoration status online. "
        "We thank you for your patience."
    )
    assert session.requested == [
        API_URL,
        SCHEDULED_ALERTS_URL,
        SCHEDULED_ALERT_DATA_URL.format(ALERT_ID),
    ]


def test_no_alert_deployment() -> None:
    """With no alert deployment, no alert requests are made.

    This is the outage map's normal state between storms; the scheduled alerts
    endpoint then answers 400 Bad Request, so it must not be called.
    """
    result, session = _get_alerts({API_URL: (200, _current_state(None))})
    assert result == AlertResults(alert_content="", alert_title="")
    assert session.requested == [API_URL]


@pytest.mark.parametrize(
    "listing",
    [
        {},
        _listing(),
        _listing(_alert(archived=True)),
        _listing(_alert(startTime="2999-01-01T00:00:00.000+00:00")),
        _listing(_alert(endTime="2000-01-01T00:00:00.000+00:00")),
    ],
    ids=["no-embedded", "empty", "archived", "not-started", "ended"],
)
def test_no_active_banner(listing: dict[str, Any]) -> None:
    """No active scheduled alert gives a blank alert, without asking for text."""
    result, session = _get_alerts(
        {API_URL: (200, BANNER_STATE), SCHEDULED_ALERTS_URL: (200, listing)},
    )
    assert result == AlertResults(alert_content="", alert_title="")
    assert session.requested == [API_URL, SCHEDULED_ALERTS_URL]


def test_banner_with_end_time_in_future() -> None:
    """A banner whose end time is still ahead is shown."""
    later = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    result, _ = _get_alerts(
        {
            API_URL: (200, BANNER_STATE),
            SCHEDULED_ALERTS_URL: (200, _listing(_alert(endTime=later))),
            SCHEDULED_ALERT_DATA_URL.format(ALERT_ID): (200, ALERT_DATA),
        },
    )
    assert result.alert_title == "Outage Map Banner"


def test_http_error() -> None:
    """A bad status from the alert list raises HttpError."""
    with pytest.raises(HttpError):
        _get_alerts(
            {
                API_URL: (200, BANNER_STATE),
                SCHEDULED_ALERTS_URL: (400, {"status": 400}),
            },
        )


def test_alert_data_missing() -> None:
    """Alert text in an unexpected shape raises BadJSONError."""
    with pytest.raises(BadJSONError):
        _get_alerts(
            {
                API_URL: (200, BANNER_STATE),
                SCHEDULED_ALERTS_URL: (200, _listing(_alert())),
                SCHEDULED_ALERT_DATA_URL.format(ALERT_ID): (200, {"data": []}),
            },
        )
