import logging
from datetime import datetime, date, timezone as dt_timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

DEAL_PROPERTY_FIELDS = [
    "dealname",
    "dealstage",
    "closedate",
    "createdate",
    "hubspot_owner_id",
    "pipeline",
    "amount",
]


def _safe_decimal(value: Any) -> Optional[Decimal]:
    """Convert a value to Decimal, returning None on failure."""
    if value is None or value == '':
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None


def _safe_date(value: Any) -> Optional[date]:
    """
    Parse a date value. Accepts:
    - ISO-8601 date strings: "2024-01-15"
    - ISO-8601 datetime strings: "2024-01-15T00:00:00Z" (truncates to date)
    - Epoch milliseconds as int or string integer
    Returns None on failure or empty/null input.
    """
    if value is None or value == '':
        return None
    # Try epoch milliseconds first (HubSpot sometimes returns ms timestamps)
    try:
        ms = int(str(value))
        return datetime.fromtimestamp(ms / 1000, tz=dt_timezone.utc).date()
    except (ValueError, TypeError, OSError, OverflowError):
        pass
    # Try ISO-8601 date
    try:
        return date.fromisoformat(str(value)[:10])
    except (ValueError, TypeError):
        return None


def _safe_datetime(value: Any) -> Optional[datetime]:
    """
    Parse a datetime value. Accepts:
    - ISO-8601 datetime strings: "2024-01-15T10:30:00.000Z"
    - Epoch milliseconds as int or string integer
    Returns None on failure or empty/null input.

    Returned datetimes are timezone-aware in UTC so they can be persisted
    by Django with USE_TZ enabled without naive-datetime warnings.
    """
    if value is None or value == '':
        return None
    # Try epoch milliseconds
    try:
        ms = int(str(value))
        return datetime.fromtimestamp(ms / 1000, tz=dt_timezone.utc)
    except (ValueError, TypeError, OSError, OverflowError):
        pass
    # Try ISO-8601, strip trailing Z and handle +00:00
    try:
        s = str(value).replace('Z', '+00:00')
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=dt_timezone.utc)
        return dt
    except (ValueError, TypeError):
        return None


def transform_deal(payload: Dict[str, Any]) -> Dict[str, Any]:
    """
    Transform a raw HubSpot deal API result dict into a flat dict
    for constructing a Deal model instance.

    Args:
        payload: One element from the HubSpot API 'results' list.
                 Expected shape: {"id": "...", "properties": {...}, ...}

    Returns:
        Dict with keys matching Deal model fields (excluding job, _extracted_at,
        _scan_id, _tenant_id which are set by the extraction service).

    This function is pure: same input always produces same output,
    no side effects, no DB access.
    """
    hubspot_deal_id = str(payload.get("id", ""))
    properties = payload.get("properties") or {}

    result = {
        "hubspot_deal_id": hubspot_deal_id,
        "dealname": properties.get("dealname") or None,
        "dealstage": properties.get("dealstage") or None,
        "hubspot_owner_id": properties.get("hubspot_owner_id") or None,
        "pipeline": properties.get("pipeline") or None,
        "amount": _safe_decimal(properties.get("amount")),
        "closedate": _safe_date(properties.get("closedate")),
        "createdate": _safe_datetime(properties.get("createdate")),
        "raw_properties": dict(properties),  # lossless copy of full properties dict
    }

    logger.debug("Transformed deal %s: stage=%s amount=%s",
                 hubspot_deal_id, result["dealstage"], result["amount"])

    return result
