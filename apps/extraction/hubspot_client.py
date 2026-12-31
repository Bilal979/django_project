import logging
import time
from dataclasses import dataclass, field
from typing import List, Optional

import requests

from utils.exceptions import HubSpotAuthError, ExternalServiceError

logger = logging.getLogger(__name__)

HUBSPOT_API_BASE_URL = "https://api.hubapi.com"
DEALS_ENDPOINT = "/crm/v3/objects/deals"

DEAL_PROPERTIES = [
    "dealname",
    "amount",
    "dealstage",
    "closedate",
    "createdate",
    "hubspot_owner_id",
    "pipeline",
]


@dataclass
class DealsPage:
    """Represents one page of results from the HubSpot deals API."""
    deals: List[dict] = field(default_factory=list)
    after: Optional[str] = None  # cursor for the next page; None means last page


class HubSpotClient:
    """
    Client for fetching deal records from HubSpot CRM API v3.
    Handles authentication, request construction, response mapping,
    and retry/backoff for transient failures.
    """

    MAX_RETRIES = 3

    def __init__(self, access_token: str, base_url: str = HUBSPOT_API_BASE_URL):
        if not access_token or not access_token.strip():
            raise ValueError("access_token must not be empty")
        self.access_token = access_token
        self.base_url = base_url.rstrip('/')
        self._session = requests.Session()
        self._session.headers.update({
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json",
        })

    def fetch_deals_page(self, after: Optional[str] = None, limit: int = 100) -> DealsPage:
        """
        Fetch one page of deals from HubSpot with retry/backoff.

        Retries up to MAX_RETRIES times on 429, 5xx, connection errors, and timeouts.
        Raises HubSpotAuthError immediately on 401/403 without retrying.

        Args:
            after: Pagination cursor from the previous page. None for first page.
            limit: Number of records per page. Max 100.

        Returns:
            DealsPage with the raw deal dicts and next cursor (None if last page).

        Raises:
            HubSpotAuthError: On 401 or 403 — not retried.
            ExternalServiceError: On other HTTP errors or connection failures after retries.
        """
        url = f"{self.base_url}{DEALS_ENDPOINT}"
        params = {
            "limit": min(limit, 100),
            # A list value makes requests emit one repeated `properties`
            # query parameter per requested property name.
            "properties": DEAL_PROPERTIES,
        }
        if after:
            params["after"] = after

        last_error = None
        total_attempts = self.MAX_RETRIES + 1  # initial attempt + 3 retries

        for attempt in range(total_attempts):
            logger.debug(
                "Fetching HubSpot deals page (attempt %d/%d): after=%s limit=%s",
                attempt + 1, total_attempts, after, limit
            )
            try:
                response = self._session.get(url, params=params, timeout=30)
                self._handle_response_errors(response)

                data = response.json()
                deals = data.get("results", [])
                next_cursor = None
                paging = data.get("paging", {})
                if paging and "next" in paging:
                    next_cursor = paging["next"].get("after")

                logger.debug("Fetched %d deals, next_cursor=%s", len(deals), next_cursor)
                return DealsPage(deals=deals, after=next_cursor)

            except HubSpotAuthError:
                # Auth errors are not retried
                raise

            except ExternalServiceError as exc:
                retryable = exc.status_code is None or exc.status_code == 429 or exc.status_code >= 500
                if not retryable:
                    raise
                last_error = exc
                if attempt + 1 < total_attempts:
                    sleep_time = 0.5 * (2 ** attempt)
                    logger.warning(
                        "HubSpot request failed (attempt %d/%d, status=%s), retrying in %.1fs: %s",
                        attempt + 1, total_attempts, exc.status_code, sleep_time, exc.message
                    )
                    time.sleep(sleep_time)

            except (requests.exceptions.ConnectionError, requests.exceptions.Timeout) as exc:
                last_error = ExternalServiceError(
                    f"Connection/timeout error fetching HubSpot deals: {exc}"
                )
                if attempt + 1 < total_attempts:
                    sleep_time = 0.5 * (2 ** attempt)
                    logger.warning(
                        "HubSpot connection error (attempt %d/%d), retrying in %.1fs: %s",
                        attempt + 1, total_attempts, sleep_time, str(exc)
                    )
                    time.sleep(sleep_time)

        raise last_error

    def _handle_response_errors(self, response: requests.Response) -> None:
        """
        Raise appropriate exceptions based on HTTP status code.
        Does NOT retry — retries are handled by task 4.2's wrapper.
        """
        status = response.status_code
        if status in (401, 403):
            raise HubSpotAuthError(
                f"HubSpot authentication failed (HTTP {status}). "
                "Check your access token."
            )
        if status != 200:
            raise ExternalServiceError(
                f"HubSpot API returned HTTP {status}",
                status_code=status,
            )

    def close(self):
        """Close the underlying requests session."""
        self._session.close()
