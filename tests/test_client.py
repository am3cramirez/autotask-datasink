import httpx
import respx

from autotask_datasink.autotask_client import (
    AutotaskClient,
    incremental_filter,
)

ZONE = "https://webservices.autotask.net/atservicesrest/v1.0/zoneInformation"
BASE = "https://webservices2.autotask.net/atservicesrest"


@respx.mock
def test_zone_detection_and_pagination():
    respx.get(ZONE).mock(
        return_value=httpx.Response(200, json={"url": BASE})
    )
    query_url = f"{BASE}/v1.0/Tickets/query"
    next_url = f"{BASE}/v1.0/Tickets/query?page=2"
    respx.post(query_url).mock(
        return_value=httpx.Response(
            200,
            json={
                "items": [{"id": 1}, {"id": 2}],
                "pageDetails": {"nextPageUrl": next_url},
            },
        )
    )
    respx.get(next_url).mock(
        return_value=httpx.Response(
            200,
            json={"items": [{"id": 3}], "pageDetails": {"nextPageUrl": None}},
        )
    )

    with AutotaskClient("u@example.com", "secret", "code") as client:
        records = list(client.query_all("Tickets"))

    assert [r["id"] for r in records] == [1, 2, 3]
    assert client.base_url == BASE


@respx.mock
def test_auth_headers_sent_on_query():
    respx.get(ZONE).mock(return_value=httpx.Response(200, json={"url": BASE}))
    route = respx.post(f"{BASE}/v1.0/Companies/query").mock(
        return_value=httpx.Response(
            200, json={"items": [], "pageDetails": {"nextPageUrl": None}}
        )
    )
    with AutotaskClient("u@example.com", "secret", "code123") as client:
        list(client.query_all("Companies"))

    request = route.calls.last.request
    assert request.headers["ApiIntegrationCode"] == "code123"
    assert request.headers["UserName"] == "u@example.com"
    assert request.headers["Secret"] == "secret"


@respx.mock
def test_retries_then_succeeds_on_500():
    respx.get(ZONE).mock(return_value=httpx.Response(200, json={"url": BASE}))
    route = respx.post(f"{BASE}/v1.0/Companies/query")
    route.side_effect = [
        httpx.Response(500, text="boom"),
        httpx.Response(200, json={"items": [{"id": 9}], "pageDetails": {}}),
    ]
    with AutotaskClient("u@example.com", "secret", "code") as client:
        records = list(client.query_all("Companies"))
    assert [r["id"] for r in records] == [9]
    assert route.call_count == 2


def test_incremental_filter_shape():
    f = incremental_filter("lastActivityDate", "2024-01-01T00:00:00+00:00")
    assert f == [
        {"op": "gte", "field": "lastActivityDate", "value": "2024-01-01T00:00:00+00:00"}
    ]
