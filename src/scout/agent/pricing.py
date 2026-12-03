"""Token pricing, used to report cost per company.

These are first-party Claude API list prices in USD per million tokens. They are here
for reporting only and will drift, so an unknown model yields ``None`` rather than a
wrong number -- the evaluation report should never show an invented cost.

Cache *writes* are billed above the base input rate; the standard five-minute multiplier
is applied below. Treat reported cost as a close estimate, not an invoice.

Costs are stored and shown in USD, the currency the API bills in. One formatter, so the
dashboard, the command line and the case study cannot drift into three house styles.
"""

from __future__ import annotations

CACHE_WRITE_MULTIPLIER = 1.25

# Web search is billed per request rather than per token -- $10 per 1,000 searches --
# so it has to be added separately or it vanishes from a token-only tally.
WEB_SEARCH_USD_PER_REQUEST = 0.01

PRICES_PER_MTOK: dict[str, dict[str, float]] = {
    "claude-opus-5-5": {"input": 4.00, "output": 20.00, "cache_read": 0.20},
    "claude-opus-5": {"input": 5.00, "output": 25.00, "cache_read": 0.50},
    "claude-sonnet-5-5": {"input": 2.00, "output": 10.00, "cache_read": 0.10},
    "claude-haiku-5-5": {"input": 0.10, "output": 0.50, "cache_read": 0.01},
}


def estimate_cost_usd(
    *,
    model: str,
    input_tokens: int,
    output_tokens: int,
    cache_read_tokens: int = 0,
    cache_write_tokens: int = 0,
    web_searches: int = 0,
) -> float | None:
    """Estimated USD cost, or None if we do not have prices for this model."""
    rates = PRICES_PER_MTOK.get(model)
    if rates is None:
        return None
    per_token = 1_000_000.0
    tokens = (
        input_tokens * rates["input"]
        + output_tokens * rates["output"]
        + cache_read_tokens * rates["cache_read"]
        + cache_write_tokens * rates["input"] * CACHE_WRITE_MULTIPLIER
    ) / per_token
    return tokens + web_searches * WEB_SEARCH_USD_PER_REQUEST


def format_usd(usd: float | None, *, dash: str = "-") -> str:
    """A cost as dollars, with enough decimals to be worth reading.

    Always dollars, never cents. Two units in one column is what makes a table of costs
    hard to read: "3.4c" beside "$1.97" asks the reader to convert before they can tell
    which is larger, and a total in dollars under a list in cents reads as an error.
    One unit, and more decimals when the number is small.

    A dash, not a zero, for an unknown cost: a model with no published price yields
    None, and a free run is not the same claim as an unmeasured one.
    """
    if usd is None:
        return dash
    size = abs(usd)
    if size == 0:
        # Zero is zero, not four decimal places of it.
        return "$0.00"
    places = 2 if size >= 1 else 3 if size >= 0.1 else 4
    return f"${usd:.{places}f}"
