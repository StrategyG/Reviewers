"""Provider price table (Fase 4 / R3.3).

A versioned, dated snapshot of vendor list prices (USD per 1M
tokens, input/output) used to turn recorded token usage into a
money figure. The table lives in ``pricing.json`` next to this
module; ``PROVIDER_PRICING_FILE`` points at a custom file with the
same schema (useful for other vendors served by the
``openai_compatible`` adapter, or for a corrected rate).

Rules, all deliberate:

- The table is loaded once per process and cached; a pricing edit
  needs a server/worker restart (the version stamped on each usage
  row says which table priced it).
- A provider/model with no entry is UNPRICED: :func:`price_call`
  returns ``(None, None)`` and the usage row stores ``cost_usd``
  NULL. A price is never invented, and a missing entry never
  silently prices at zero.
- A malformed custom file fails LOUDLY (``ValueError`` at first
  use): a typo'd price file must not silently zero every cost.
  A missing custom file falls back to the bundled table with a
  warning, so a bad path degrades to known prices instead of
  breaking generation.
- Rates must be non-negative numbers; anything else is a malformed
  file. ``version`` is an opaque string stamped on priced rows.
"""

from __future__ import annotations

import json
import logging
import os
from decimal import Decimal

from app.core.config import settings

logger = logging.getLogger(__name__)

_BUNDLED_PATH = os.path.join(os.path.dirname(__file__), "pricing.json")

_table: dict | None = None
_table_path: str | None = None
_warned_unpriced: set[tuple[str, str]] = set()


def _validate_table(data: dict, *, path: str) -> dict:
    if not isinstance(data, dict):
        raise ValueError(f"pricing file {path}: top level must be an object")
    version = data.get("version")
    if not isinstance(version, str) or not version:
        raise ValueError(f"pricing file {path}: 'version' must be a non-empty string")
    prices = data.get("prices")
    if not isinstance(prices, dict):
        raise ValueError(f"pricing file {path}: 'prices' must be an object")
    for provider, models in prices.items():
        if not isinstance(models, dict):
            raise ValueError(
                f"pricing file {path}: prices[{provider!r}] must be an object"
            )
        for model, rates in models.items():
            if not isinstance(rates, dict):
                raise ValueError(
                    f"pricing file {path}: prices[{provider!r}][{model!r}] "
                    "must be an object"
                )
            for key in ("input_usd_per_1m", "output_usd_per_1m"):
                value = rates.get(key)
                if (
                    not isinstance(value, (int, float))
                    or isinstance(value, bool)
                    or value < 0
                ):
                    raise ValueError(
                        f"pricing file {path}: prices[{provider!r}][{model!r}]"
                        f"[{key!r}] must be a non-negative number"
                    )
    return data


def load_pricing_table(path: str | None = None) -> dict:
    """Load (and cache) the price table.

    ``path`` overrides the configured file for one call (tests);
    otherwise the configured ``PROVIDER_PRICING_FILE`` wins, else
    the bundled ``pricing.json``. The cache is keyed by resolved
    path, so a test that points at a different file gets a fresh
    table. Raises ``ValueError`` on a malformed file.
    """
    global _table, _table_path
    resolved = path or settings.provider_pricing_file or _BUNDLED_PATH
    if _table is not None and _table_path == resolved:
        return _table
    try:
        with open(resolved, encoding="utf-8") as fh:
            data = json.load(fh)
    except FileNotFoundError:
        if path is not None or settings.provider_pricing_file:
            logger.warning(
                "pricing file %s not found; falling back to bundled prices",
                resolved,
            )
            resolved = _BUNDLED_PATH
            with open(resolved, encoding="utf-8") as fh:
                data = json.load(fh)
        else:  # pragma: no cover - the bundled file ships with the repo
            raise
    table = _validate_table(data, path=resolved)
    _table = table
    _table_path = resolved
    return table


def reset_pricing_table() -> None:
    """Drop the cached table (tests)."""
    global _table, _table_path
    _table = None
    _table_path = None
    _warned_unpriced.clear()


def price_call(
    provider_name: str, model_name: str, prompt_tokens: int, completion_tokens: int,
    *, table: dict | None = None,
) -> tuple[Decimal | None, str | None]:
    """Price one provider call.

    Returns ``(cost_usd, pricing_version)``; both ``None`` when the
    provider/model has no price-table entry (unpriced — never an
    invented price). Cost is ``Decimal`` in USD, rounded to 6
    decimal places (the ``provider_usage.cost_usd`` column is
    ``NUMERIC(12, 6)``).
    """
    table = table if table is not None else load_pricing_table()
    rates = (table.get("prices") or {}).get(provider_name, {}).get(model_name)
    if rates is None:
        key = (provider_name, model_name)
        if key not in _warned_unpriced:
            _warned_unpriced.add(key)
            logger.warning(
                "no price for provider %r model %r (pricing version %s); "
                "call recorded with cost NULL",
                provider_name, model_name, table.get("version"),
            )
        return None, None
    cost = (
        Decimal(str(rates["input_usd_per_1m"])) * Decimal(int(prompt_tokens))
        + Decimal(str(rates["output_usd_per_1m"])) * Decimal(int(completion_tokens))
    ) / Decimal(1_000_000)
    return cost.quantize(Decimal("0.000001")), str(table.get("version"))
