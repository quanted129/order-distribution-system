import logging

import httpx

from app.core import config

logger = logging.getLogger(__name__)


async def _fetch_from_geocoder(
    address: str, client: httpx.AsyncClient
) -> tuple[float, float] | None:
    base_url = config.YANDEX_GEOCODER_URL
    query_params = {
        "apikey": config.YANDEX_API_KEY,
        "geocode": address if "беларусь" in address.lower() else f"Беларусь, {address}",
        "format": "json",
    }

    try:
        response = await client.get(base_url, params=query_params)
        response.raise_for_status()
        data = response.json()
        members = data["response"]["GeoObjectCollection"]["featureMember"]
        if not members:
            logger.warning("Coordinates could not be resolved for address: %s", address)
            return None
        lon, lat = map(float, members[0]["GeoObject"]["Point"]["pos"].split())
        logger.debug("Resolved coordinates for \"%s\": (%f, %f)", address, lat, lon)
        return lat, lon
    except httpx.HTTPError as err:
        logger.error("Geocoder HTTP connection: %s", err)
        return None
    except ValueError, KeyError, TypeError:
        logger.exception("Invalid geocoder response for address: %s", address)
        return None


async def get_coordinates(
    address: str, client: httpx.AsyncClient | None = None
) -> tuple[float, float] | None:
    if client is not None:
        return await _fetch_from_geocoder(address, client)

    async with httpx.AsyncClient() as new_client:
        return await _fetch_from_geocoder(address, new_client)
