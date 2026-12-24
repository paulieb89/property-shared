"""Postcode lookup client using postcodes.io API.

Free API for UK postcode lookups - no authentication required.
"""

from __future__ import annotations

from typing import Any, Dict, Optional

import httpx

from property_core.models.postcode import PostcodeResult


class PostcodeLookupError(RuntimeError):
    """postcodes.io could not be reached or answered with an error.

    Distinct from "no such postcode": a caller must not report a transport
    failure as a postcode that does not exist.
    """


class PostcodeClient:
    """Client for postcodes.io API."""

    BASE_URL = "https://api.postcodes.io"

    def __init__(self, timeout: float = 10.0):
        self.timeout = timeout

    def lookup(self, postcode: str) -> Optional[PostcodeResult]:
        """Look up a UK postcode.

        Returns:
            PostcodeResult with postcode info including admin_district
            (local authority), or None if not found.
        """
        # Normalize postcode (remove spaces, uppercase)
        postcode_clean = postcode.replace(" ", "").upper()

        with httpx.Client(timeout=self.timeout) as client:
            try:
                resp = client.get(f"{self.BASE_URL}/postcodes/{postcode_clean}")
                if resp.status_code == 404:
                    return None
                resp.raise_for_status()
                data = resp.json()
                result = data.get("result")
                if not result:
                    return None
                return PostcodeResult.from_api_response(result)
            except httpx.HTTPError:
                return None

    def find_local_authority(self, postcode: str) -> Optional[Dict[str, Any]]:
        """Local authority for a postcode, telling "not found" from "lookup failed".

        Returns None only when postcodes.io says the postcode does not exist
        (404). Raises ``PostcodeLookupError`` on a transport failure or any
        other error status, where ``get_local_authority`` would return None.
        The postcode is validated and URL-encoded before it is sent.

        Raises:
            InvalidPostcodeError: the text is not a full UK postcode.
            PostcodeLookupError: the lookup itself failed.
        """
        from urllib.parse import quote

        from property_core.postcode_rules import normalise_postcode

        clean = normalise_postcode(postcode).replace(" ", "")
        try:
            with httpx.Client(timeout=self.timeout) as client:
                resp = client.get(f"{self.BASE_URL}/postcodes/{quote(clean, safe='')}")
        except httpx.HTTPError as err:
            raise PostcodeLookupError(f"postcode lookup failed: {type(err).__name__}") from err
        if resp.status_code == 404:
            return None
        if resp.status_code != 200:
            raise PostcodeLookupError(f"postcode lookup failed: HTTP {resp.status_code}")
        try:
            result = (resp.json() or {}).get("result")
        except ValueError as err:
            raise PostcodeLookupError("postcode lookup failed: unreadable response") from err
        if not result:
            return None
        parsed = PostcodeResult.from_api_response(result)
        return {
            "name": parsed.admin_district,
            "code": parsed.codes.get("admin_district") if parsed.codes else None,
            "region": parsed.region,
            "country": parsed.country,
            "postcode": parsed.postcode,
        }

    def get_local_authority(
        self, postcode: str, *, include_raw: bool = False
    ) -> Optional[Dict[str, Any]]:
        """Get local authority info for a postcode.

        Returns:
            Dict with name, code, region, etc. or None if not found.
            When include_raw=True, includes the full postcodes.io response
            under the 'raw' key.
        """
        result = self.lookup(postcode)
        if not result:
            return None

        data: Dict[str, Any] = {
            "name": result.admin_district,
            "code": result.codes.get("admin_district") if result.codes else None,
            "county": result.admin_county,
            "region": result.region,
            "country": result.country,
            "postcode": result.postcode,
            "latitude": result.latitude,
            "longitude": result.longitude,
            "rural_urban": result.rural_urban,
        }
        if include_raw:
            data["raw"] = result.raw
        return data
