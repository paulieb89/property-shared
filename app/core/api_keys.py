"""REST side of the Rightmove API-key gate.

The gate itself lives in `property_app.access`, so both MCP endpoints and the
REST API share one key list, one counter and one refusal message. Names are
re-exported here for the REST router and existing imports.
"""
from __future__ import annotations

from property_app.access import (  # noqa: F401
    CONTACT_EMAIL,
    CONTACT_URL,
    GATE_MESSAGE,
    KEY_CALLS_TOTAL,
    KEYS_ENV,
    key_id,
    key_is_valid,
    presented_key,
    require_rightmove_key_http,
    require_rightmove_key_mcp,
    restricted_access_granted_http,
)
