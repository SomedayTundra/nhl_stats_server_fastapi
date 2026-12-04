###################################################
# STORES THE END-OF-SEASON WILDCARD STANDINGS ON EACH
# FINISHED SEASON'S seasonInfo DOCUMENT
#
# The daily farm (update_mongodb.py) only keeps the current season's "wildcard" up to date. This
# fills in the seasons before it: every finished season whose manifest entry says wildcardInUse
# (2013-14 through 2018-19, and 2021-22 on). One NHL API call per season, and a season that
# already has its final snapshot is skipped, so it's safe to re-run.
#
# Run from the repo root; writes to whatever MONGO_URI points at (localhost by default):
#     python -m app.scripts.backfill_wildcard                       # every wildcard season
#     python -m app.scripts.backfill_wildcard 20132014 20142015     # just these
#
###################################################

import argparse

from dotenv import load_dotenv
from nhlpy import NHLClient

load_dotenv()

from app.constants import mongo_db_constants as mongo
from app.lib.wildcard import refresh_wildcard


def main():
    parser = argparse.ArgumentParser(description="Backfill seasonInfo.wildcard for finished seasons.")
    parser.add_argument("season_ids", type=int, nargs="*", help="seasonIds to backfill (default: all wildcard seasons)")
    args = parser.parse_args()

    nhl_client = NHLClient()
    manifest = {s["id"]: s for s in nhl_client.standings.season_standing_manifest()}
    collection_season_info = mongo.client[mongo.DB_NAME_NHL_STATS][mongo.COLLECTION_SEASON_INFO]

    season_ids = args.season_ids or sorted(sid for sid, s in manifest.items() if s.get("wildcardInUse"))
    for season_id in season_ids:
        if season_id not in manifest:
            print(f"{season_id}: not in the NHL season manifest, skipped")
            continue
        season = manifest[season_id]
        if not season.get("wildcardInUse"):
            print(f"{season_id}: didn't use the wildcard format, skipped")
            continue

        wildcard = refresh_wildcard(collection_season_info, nhl_client, season)
        if wildcard is None:
            print(f"{season_id}: the NHL had no standings for it")
            continue
        teams = sum(
            len(c["wildcard"]) + sum(len(d["teams"]) for d in c["divisions"])
            for c in wildcard["conferences"]
        )
        print(f"{season_id}: stored as of {wildcard['date']}{' (final)' if wildcard['final'] else ''}, "
              f"{len(wildcard['conferences'])} conferences, {teams} teams")


if __name__ == "__main__":
    main()
