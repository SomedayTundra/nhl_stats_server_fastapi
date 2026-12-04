# Wildcard standings: each conference's top three per division, then everyone else in that
# conference ranked for the two wildcard spots.
#
# The NHL API has no wildcard endpoint of its own. NHL.com's wildcard view is drawn from the
# ordinary daily standings (/v1/standings/{date}), which tag every team with its divisionSequence
# and wildcardSequence, so that's what this builds from. The snapshot is stored on the season's
# seasonInfo document as "wildcard", by the daily farm (update_mongodb.py) and on a cache miss by
# GET /api/wildcard/{season_id}.
#
# Only seasons whose manifest entry says wildcardInUse have one: 2013-14 through 2018-19, and
# 2021-22 on. 2019-20 (cut short by COVID, then a 24-team qualifying round) and 2020-21 (four
# realigned divisions, top four in each) didn't use the format.

import time
from datetime import date, timedelta
from typing import Any, Optional

# per-team fields kept from the NHL's standings row, as (our name, the NHL's name). Plain numbers
# come across as-is; the NHL's localized {"default": ...} name objects are flattened below.
_NUMERIC_FIELDS = [
    ("gamesPlayed", "gamesPlayed"),
    ("wins", "wins"),
    ("losses", "losses"),
    ("otLosses", "otLosses"),
    ("points", "points"),
    ("pointPctg", "pointPctg"),
    ("regulationWins", "regulationWins"),
    ("regulationPlusOtWins", "regulationPlusOtWins"),
    ("goalsFor", "goalFor"),
    ("goalsAgainst", "goalAgainst"),
    ("goalDifferential", "goalDifferential"),
    ("l10Wins", "l10Wins"),
    ("l10Losses", "l10Losses"),
    ("l10OtLosses", "l10OtLosses"),
    ("streakCount", "streakCount"),
    ("divisionSequence", "divisionSequence"),
    ("conferenceSequence", "conferenceSequence"),
    ("wildcardSequence", "wildcardSequence"),
    ("leagueSequence", "leagueSequence"),
]

# how many teams per division qualify on their own; everyone else competes for the wildcards
DIVISION_QUALIFIERS = 3

# the manifest is cached for at most this long. Not forever (unlike season_info.py's copy): the
# NHL moves the season in progress's standingsEnd forward every day, and everything below keys off
# it, so a long-running server holding a days-old manifest would think the season had ended
MANIFEST_TTL_S = 60 * 60
_manifest_cache: dict[str, Any] = {"fetched_at": 0.0, "seasons": []}


def season_manifest_entry(nhl_client, season_id: int) -> Optional[dict[str, Any]]:
    if time.monotonic() - _manifest_cache["fetched_at"] > MANIFEST_TTL_S or not _manifest_cache["seasons"]:
        _manifest_cache["seasons"] = nhl_client.standings.season_standing_manifest()
        _manifest_cache["fetched_at"] = time.monotonic()
    for season in _manifest_cache["seasons"]:
        if season["id"] == season_id:
            return season
    return None


def _default_text(value: Any) -> Optional[str]:
    if isinstance(value, dict):
        return value.get("default")
    return value


def _team_row(team: dict[str, Any]) -> dict[str, Any]:
    row: dict[str, Any] = {
        "teamAbbrev": _default_text(team.get("teamAbbrev")),
        "teamName": _default_text(team.get("teamName")),
        "teamCommonName": _default_text(team.get("teamCommonName")),
        "placeName": _default_text(team.get("placeName")),
        "teamLogo": team.get("teamLogo"),
        "teamLogoDark": team.get("teamLogoDark"),
        "streakCode": team.get("streakCode"),
        # x/y/z/p/e once a team has clinched or been eliminated; absent until then
        "clinchIndicator": team.get("clinchIndicator"),
    }
    for ours, theirs in _NUMERIC_FIELDS:
        row[ours] = team.get(theirs)
    # the NHL leaves pointPctg out entirely while it's zero (a winless start)
    if row["pointPctg"] is None:
        row["pointPctg"] = 0.0
    return row


def build_wildcard(standings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    # one entry per conference, West first (the client draws it on the left), each with its
    # divisions (alphabetical, which is how NHL.com lists them too: Central/Pacific,
    # Atlantic/Metropolitan) holding their top three, and the rest of the conference in wildcard
    # order
    conferences: dict[str, dict[str, Any]] = {}
    for team in standings:
        conference_name = team.get("conferenceName") or "NA"
        conference = conferences.setdefault(conference_name, {
            "name": conference_name,
            "abbrev": team.get("conferenceAbbrev"),
            "divisions": {},
            "wildcard": [],
        })
        row = _team_row(team)
        division_sequence = row["divisionSequence"] or 0
        if 1 <= division_sequence <= DIVISION_QUALIFIERS:
            division_name = team.get("divisionName") or "NA"
            division = conference["divisions"].setdefault(division_name, {
                "name": division_name,
                "abbrev": team.get("divisionAbbrev"),
                "teams": [],
            })
            division["teams"].append(row)
        else:
            conference["wildcard"].append(row)

    result = []
    for conference in conferences.values():
        divisions = sorted(conference["divisions"].values(), key=lambda d: d["name"])
        for division in divisions:
            division["teams"].sort(key=lambda t: t["divisionSequence"])
        # wildcardSequence ranks the non-division-qualifiers within the conference; fall back on
        # conferenceSequence, which orders them the same way, should a snapshot ever lack it
        conference["wildcard"].sort(key=lambda t: (t["wildcardSequence"] or 999, t["conferenceSequence"] or 999))
        conference["divisions"] = divisions
        result.append(conference)

    result.sort(key=lambda c: 0 if c["abbrev"] == "W" else (1 if c["abbrev"] == "E" else 2))
    return result


def snapshot_date(season: dict[str, Any], today: Optional[date] = None) -> Optional[str]:
    # the standings date a snapshot of this season should be from: the end of its regular season,
    # or yesterday while it's still being played (today's games aren't over, which is the same
    # reason update_mongodb.py stops at yesterday). The NHL moves an in-progress season's
    # standingsEnd forward to today as the season goes, so the min() handles both cases.
    # None before the season has started.
    today = today or date.today()
    yesterday = (today - timedelta(days=1)).isoformat()
    target = min(season["standingsEnd"], yesterday)
    if target < season["standingsStart"]:
        return None
    return target


def season_is_final(season: dict[str, Any], today: Optional[date] = None) -> bool:
    # a season still being played has standingsEnd == today (see snapshot_date)
    today = today or date.today()
    return season["standingsEnd"] < today.isoformat()


def fetch_wildcard(nhl_client, season: dict[str, Any], today: Optional[date] = None) -> Optional[dict[str, Any]]:
    # the season's wildcard snapshot, straight from the NHL API; None for a season that didn't
    # use the format or hasn't started yet
    if not season.get("wildcardInUse"):
        return None
    target = snapshot_date(season, today)
    if target is None:
        return None

    standings = nhl_client.standings.league_standings(date=target).get("standings") or []
    if not standings:
        return None

    return {
        "date": standings[0].get("date", target),
        "final": season_is_final(season, today),
        "conferences": build_wildcard(standings),
    }


def is_current(cached: Optional[dict[str, Any]], season: dict[str, Any], today: Optional[date] = None) -> bool:
    # a stored snapshot is good as long as it's from the date we'd fetch now and agrees about
    # whether the season is over. Checking both means a finished season is fetched exactly once,
    # an in-progress one once a day, and the day the season ends flips its "final" flag
    if not cached:
        return False
    target = snapshot_date(season, today)
    return (
        target is not None
        and cached.get("date", "") >= target
        and bool(cached.get("final")) == season_is_final(season, today)
    )


def refresh_wildcard(collection_season_info, nhl_client, season: dict[str, Any], today: Optional[date] = None) -> Optional[dict[str, Any]]:
    # the season's wildcard snapshot, fetched and stored on its seasonInfo document only when what's
    # there is missing or out of date. None when the season has no wildcard standings.
    season_id = season["id"]
    document = collection_season_info.find_one({"_id": season_id}, {"wildcard": 1}) or {}
    cached = document.get("wildcard")
    if is_current(cached, season, today):
        return cached

    wildcard = fetch_wildcard(nhl_client, season, today)
    if wildcard is None:
        return None

    collection_season_info.update_one(
        {"_id": season_id},
        {
            "$set": {"seasonId": season_id, "wildcard": wildcard},
            # GET /api/season_info reads these off any seasonInfo document it finds, so a document
            # this creates has to carry them too
            "$setOnInsert": {"startDate": season["standingsStart"], "endDate": season["standingsEnd"]},
        },
        upsert=True,
    )
    return wildcard
