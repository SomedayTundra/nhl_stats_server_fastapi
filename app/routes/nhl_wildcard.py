import logging
from typing import Any

from fastapi import APIRouter, HTTPException
from nhlpy import NHLClient
from nhlpy.http_client import NHLApiException

from app.lib.wildcard import refresh_wildcard, season_manifest_entry

############################
# LOGGING
#
logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")

############################
# FAST API ROUTER
#
router = APIRouter(prefix="/api/wildcard", tags=["nhl_wildcard"])

############################
# MONGO DB CLIENT
#
from app.constants import mongo_db_constants as mongo

############################
# NHL API CLIENT
#
nhl_client = NHLClient()


############################
# ROUTE:  "/api/wildcard/{season_id}"
#
# season_id is the two-year seasonId (e.g. 20262027).
#
# Returns that season's wildcard standings (see app/lib/wildcard.py): the end of its regular
# season, or yesterday's while it's still being played:
#   {"seasonId": 20262027, "date": "2026-12-03", "final": false,
#    "conferences": [{"name": "Western", "abbrev": "W",
#                     "divisions": [{"name": "Central", "abbrev": "C", "teams": [...top three]}, ...],
#                     "wildcard": [...the rest of the conference, in wildcard order]},
#                    {...Eastern}]}
#
# A season that didn't use the wildcard format (before 2013-14, 2019-20, 2020-21) or hasn't
# started answers 200 with an empty conferences list, the same way /api/playoffs answers an
# unplayed postseason with no series.
#
# Reads the seasonInfo document's "wildcard" first. The daily farm keeps it current, so the NHL
# API is only called when it's missing or older than the date above, and the result is stored.
#
@router.get("/{season_id}")
async def get_wildcard(season_id: int) -> dict[str, Any]:
    empty = {"seasonId": season_id, "date": None, "final": False, "conferences": []}

    try:
        season = season_manifest_entry(nhl_client, season_id)
        if season is None:
            raise HTTPException(status_code=404, detail=f"seasonId {season_id} not found in the NHL season manifest")

        collection_season_info = mongo.client[mongo.DB_NAME_NHL_STATS][mongo.COLLECTION_SEASON_INFO]
        wildcard = refresh_wildcard(collection_season_info, nhl_client, season)
    except NHLApiException as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail=f"NHL API had no standings for {season_id}: {exc.message}",
        )

    if wildcard is None:
        return empty
    return {"seasonId": season_id, **wildcard}
