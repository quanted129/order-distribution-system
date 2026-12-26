import logging

import httpx

from app.core import config

logger = logging.getLogger(__name__)


async def _fetch_from_osrm(
    coordinates: list[tuple[float, float]], client: httpx.AsyncClient
) -> tuple[list[list[float]], list[list[float]]] | None:
    coords_str = ";".join(f"{lon},{lat}" for lat, lon in coordinates)
    url = f"{config.OSRM_TABLE_URL}{coords_str}"
    params = {"annotations": "duration,distance"}
    try:
        response = await client.get(url=url, params=params)
        response.raise_for_status()
        data = response.json()
        if data.get("code") == "Ok":
            logger.debug(
                "Built distance and duration matrices with size %d",
                len(data["durations"]),
            )
            return data["durations"], data["distances"]
        else:
            logger.error(
                "Could not build distance matrix due to error: %s (code: %s).",
                data.get("message"),
                data.get("code"),
            )
            return None
    except httpx.HTTPError as err:
        logger.error("OSRM HTTP connection: %s", err)
        return None
    except ValueError, KeyError, TypeError:
        coords_str_readable = "; ".join(
            f"{lat:.5f}, {lon:.5f}" for lat, lon in coordinates
        )
        logger.exception("Invalid OSRM response for coords: %s", coords_str_readable)
        return None


async def get_osrm_matrices(
    coordinates: list[tuple[float, float]], client: httpx.AsyncClient | None = None
) -> tuple[list[list[float]], list[list[float]]] | None:
    if client is not None:
        return await _fetch_from_osrm(coordinates, client)

    async with httpx.AsyncClient() as new_client:
        return await _fetch_from_osrm(coordinates, new_client)
