"""Public player metadata feed used by the ICC's own profile/search pages."""

from __future__ import annotations

import math
import os
from concurrent.futures import ThreadPoolExecutor

import httpx

from backend.providers.icc_rankings import ICCRankingsProvider


class ICCProfilesProvider:
    BASE_URL = "https://assets-icc.sportz.io/cricket/v2/player"
    PAGE_SIZE = 500

    def fetch_catalog(self) -> list[dict]:
        params = {
            "client_id": os.getenv("ICC_RANKINGS_CLIENT_ID", ICCRankingsProvider.DEFAULT_CLIENT_ID),
            "lang": "en", "feed_format": "json", "pagination": "true",
            "page_size": str(self.PAGE_SIZE),
        }
        with httpx.Client(timeout=25.0) as client:
            def page(number):
                response = client.get(self.BASE_URL, params={**params, "page_number": str(number)})
                response.raise_for_status()
                body = response.json()
                if not isinstance(body.get("data"), list):
                    raise ValueError("ICC profile catalog returned an unexpected payload")
                return body

            first = page(1)
            expected = int(first["meta"]["count"])
            rows = list(first["data"])
            # Two concurrent requests keep this offline import modest. Profile
            # views read the database and never call the upstream service.
            with ThreadPoolExecutor(max_workers=2) as pool:
                for body in pool.map(page, range(2, math.ceil(expected / self.PAGE_SIZE) + 1)):
                    rows.extend(body["data"])
        if len(rows) != expected or len({row["id"] for row in rows}) != expected:
            raise ValueError("ICC profile catalog pagination was incomplete or duplicated")
        return rows
