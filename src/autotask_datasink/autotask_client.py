"""Autotask REST API client: zone detection, header auth, filtered queries with
cursor-based pagination, and retry/backoff on transient failures."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from typing import Any

import httpx
from tenacity import (
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

logger = logging.getLogger(__name__)

ZONE_INFO_URL = (
    "https://webservices.autotask.net/atservicesrest/v1.0/zoneInformation"
)


class AutotaskError(RuntimeError):
    pass


class RetryableError(AutotaskError):
    """Transient error (429 / 5xx / network) worth retrying."""


def _is_retryable_status(status: int) -> bool:
    return status == 429 or 500 <= status < 600


class AutotaskClient:
    """Minimal Autotask REST client focused on read/query operations.

    Usage::

        with AutotaskClient(username, secret, integration_code) as client:
            for record in client.query_all("Tickets", filters=[...]):
                ...
    """

    def __init__(
        self,
        username: str,
        secret: str,
        integration_code: str,
        *,
        base_url: str | None = None,
        page_size: int = 500,
        timeout: float = 60.0,
    ) -> None:
        self._username = username
        self._page_size = min(max(page_size, 1), 500)
        self._headers = {
            "ApiIntegrationCode": integration_code,
            "UserName": username,
            "Secret": secret,
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        self._client = httpx.Client(timeout=timeout, headers=self._headers)
        self._base_url = base_url.rstrip("/") if base_url else None

    def __enter__(self) -> "AutotaskClient":
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def close(self) -> None:
        self._client.close()

    # --- zone detection ----------------------------------------------------

    @property
    def base_url(self) -> str:
        if self._base_url is None:
            self._base_url = self._detect_zone()
        return self._base_url

    @retry(
        retry=retry_if_exception_type(RetryableError),
        stop=stop_after_attempt(5),
        wait=wait_exponential(multiplier=1, min=2, max=30),
        reraise=True,
    )
    def _detect_zone(self) -> str:
        logger.info("Detecting Autotask API zone for %s", self._username)
        try:
            resp = httpx.get(
                ZONE_INFO_URL,
                params={"user": self._username},
                headers={"Accept": "application/json"},
                timeout=30.0,
            )
        except httpx.HTTPError as exc:  # network-level
            raise RetryableError(str(exc)) from exc
        if _is_retryable_status(resp.status_code):
            raise RetryableError(f"zoneInformation returned {resp.status_code}")
        if resp.status_code != 200:
            raise AutotaskError(
                f"zoneInformation failed ({resp.status_code}): {resp.text[:200]}"
            )
        url = resp.json().get("url", "").rstrip("/")
        if not url:
            raise AutotaskError("zoneInformation response missing 'url'")
        # url looks like https://webservicesN.autotask.net/atservicesrest
        logger.info("Autotask API zone: %s", url)
        return url

    # --- connection test ---------------------------------------------------

    def test_connection(self) -> dict[str, Any]:
        """Verify credentials by resolving the zone and querying one company."""
        base = self.base_url
        page = self._query_page(
            "Companies", {"filter": [_all_filter()], "MaxRecords": 1}
        )
        return {"base_url": base, "sample_count": len(page.get("items", []))}

    # --- querying ----------------------------------------------------------

    def _query_url(self, api_name: str) -> str:
        return f"{self.base_url}/v1.0/{api_name}/query"

    @retry(
        retry=retry_if_exception_type(RetryableError),
        stop=stop_after_attempt(5),
        wait=wait_exponential(multiplier=1, min=2, max=30),
        reraise=True,
    )
    def _post(self, url: str, body: dict[str, Any]) -> dict[str, Any]:
        try:
            resp = self._client.post(url, json=body)
        except httpx.HTTPError as exc:
            raise RetryableError(str(exc)) from exc
        return self._handle(resp)

    @retry(
        retry=retry_if_exception_type(RetryableError),
        stop=stop_after_attempt(5),
        wait=wait_exponential(multiplier=1, min=2, max=30),
        reraise=True,
    )
    def _get(self, url: str) -> dict[str, Any]:
        try:
            resp = self._client.get(url)
        except httpx.HTTPError as exc:
            raise RetryableError(str(exc)) from exc
        return self._handle(resp)

    @staticmethod
    def _handle(resp: httpx.Response) -> dict[str, Any]:
        if _is_retryable_status(resp.status_code):
            raise RetryableError(
                f"{resp.request.method} {resp.request.url} -> {resp.status_code}"
            )
        if resp.status_code >= 400:
            raise AutotaskError(
                f"{resp.request.method} {resp.request.url} -> "
                f"{resp.status_code}: {resp.text[:300]}"
            )
        return resp.json()

    def _query_page(self, api_name: str, body: dict[str, Any]) -> dict[str, Any]:
        return self._post(self._query_url(api_name), body)

    def query_all(
        self,
        api_name: str,
        *,
        filters: list[dict[str, Any]] | None = None,
    ) -> Iterator[dict[str, Any]]:
        """Yield every record for ``api_name`` matching ``filters``, following
        Autotask's cursor pagination (``pageDetails.nextPageUrl``) past the
        500-record-per-query limit."""
        body = {
            "filter": filters or [_all_filter()],
            "MaxRecords": self._page_size,
        }
        page = self._query_page(api_name, body)
        page_num = 1
        while True:
            items = page.get("items", []) or []
            logger.info(
                "%s: page %d fetched (%d records)", api_name, page_num, len(items)
            )
            yield from items
            next_url = (page.get("pageDetails") or {}).get("nextPageUrl")
            if not next_url:
                break
            page = self._get(next_url)
            page_num += 1


def _all_filter() -> dict[str, Any]:
    """A filter that matches every record (Autotask requires >= 1 filter)."""
    return {"op": "gte", "field": "id", "value": 0}


def incremental_filter(field: str, since_iso: str) -> list[dict[str, Any]]:
    return [{"op": "gte", "field": field, "value": since_iso}]
