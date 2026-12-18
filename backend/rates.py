"""Fetch daily foreign-exchange rates from a free public service.

The rates are cached in the fx_rates table and refreshed at most once a day,
on the first visit to the exchange page. If the service can't be reached, the
last saved rates are kept, so the page always works. The provider needs no API
key. It is read from the FX_RATES_URL environment variable, defaulting to
open.er-api.com, whose response has base INR: each rates[CODE] value is how many
units of CODE you get for one rupee, so 1 / value is the price in rupees per unit.
"""
import json
import os
import urllib.request
from decimal import Decimal, InvalidOperation

DEFAULT_URL = "https://open.er-api.com/v6/latest/INR"
RATE_INR = Decimal("0.0001")


def provider_url():
    return os.environ.get("FX_RATES_URL", DEFAULT_URL)


def parse_rates(payload, codes):
    """Turn a provider response (base INR) into {code: rupees per unit}.

    Returns None if the response is missing or unusable, so the caller can keep
    the last saved rates.
    """
    if not isinstance(payload, dict):
        return None
    if payload.get("result") not in (None, "success"):
        return None
    table = payload.get("rates") or payload.get("conversion_rates")
    if not isinstance(table, dict):
        return None
    out = {}
    for code in codes:
        per_rupee = table.get(code)
        if per_rupee in (None, 0):
            continue
        try:
            value = Decimal(1) / Decimal(str(per_rupee))
        except (InvalidOperation, ZeroDivisionError):
            continue
        if not value.is_finite() or value <= 0:
            continue
        out[code] = value.quantize(RATE_INR)
    return out or None


def fetch_rates(codes, timeout=4):
    """Return {code: rupees per unit} from the live service, or None on any failure."""
    try:
        req = urllib.request.Request(provider_url(), headers={"User-Agent": "mini-bank"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None
    return parse_rates(payload, codes)
