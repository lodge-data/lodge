# ESPN connector

The ESPN connector reads ESPN's public data for basketball, football,
baseball, hockey and soccer leagues. It writes each final game, and
optionally every play, each player's box score, the teams, each team's season
record and conference, each team's season roster and ESPN's win probability,
into DataTables. It can start from games you name or from whole seasons, in
which case it finds every team, roster and game ESPN has for the season. No
credentials are needed.

Each request goes through Lodge's egress guard and may only reach
`https://site.api.espn.com` (games) or `https://sports.core.api.espn.com`
(seasons, teams, schedules and rosters). A redirect to any other host is
refused.

## 1. Add the connector

1. Type: **ESPN**.
2. `league`: the ESPN sport and league, written as in an ESPN web address.
   The default is `basketball/mens-college-basketball`. Examples:

   | League | `league` |
   | --- | --- |
   | Men's college basketball | `basketball/mens-college-basketball` |
   | Women's college basketball | `basketball/womens-college-basketball` |
   | NBA, WNBA | `basketball/nba`, `basketball/wnba` |
   | College football, NFL | `football/college-football`, `football/nfl` |
   | MLB, college baseball | `baseball/mlb`, `baseball/college-baseball` |
   | NHL | `hockey/nhl` |
   | Premier League, MLS | `soccer/eng.1`, `soccer/usa.1` |

   Any other league ESPN serves under these five sports works too. A
   connector loads one league, and every event id must belong to it.
3. `seed_mode` chooses what a sync loads:
   - `season`: everything ESPN has for each season in `seasons`, a list of
     ESPN season years (`2024` is the 2023-24 college basketball season and
     the 2024 NFL season) or `"current"` for the season ESPN is in now. At
     most 5 seasons per sync. See section 6. Set `load_games` to `false` to
     read only the teams and rosters, which takes minutes instead of the
     quarter hour or more a full college season's games take.
   - `list`: `seed_items` holds ESPN event ids. An event id is the number in
     an ESPN game link, for example `401638610` in
     `espn.com/mens-college-basketball/game/_/gameId/401638610`.
   - `datatable`: `seed_datatable_id` is a table in the same project and
     `seed_column` is its column of event ids. Integer, decimal (`401638610.0`)
     and text ids are all accepted. Blank cells are skipped. Any other value
     fails the sync and the error names it.
   - `dates`: `start_date` and `end_date` (both included, at most 366 days
     apart) select every game ESPN's scoreboard lists on those days. Only
     final games are loaded. Scheduled, postponed and in-progress games are
     listed in the sync result under `not_final` and loaded by a later sync.
     For college leagues ESPN's scoreboard lists only ranked games unless a
     group is named, so `scoreboard_group` defaults to all of Division I
     (`50`) for college basketball and FBS (`80`) for college football. Set
     it to `81` for FCS, or to another ESPN group number.
4. `include_plays` (default `true`): write the plays table. ESPN publishes no
   play-by-play for soccer, so a soccer connector must set it to `false`.
5. `incomplete_games` (default `fail`, and `skip` for `season`): what happens
   when ESPN cannot provide a requested table for a game, or a season roster
   it lists. See section 7.
6. Table names. Each table is written only when it is named, except the
   plays and games tables, which are written whenever games are loaded:

   | Setting | Table | Default name |
   | --- | --- | --- |
   | `output_table_name` | plays | `espn_plays` |
   | `games_table_name` | games | `espn_games` |
   | `teams_table_name` | teams | none, not written |
   | `player_stats_table_name` | player box scores | none, not written |
   | `win_probability_table_name` | win probability | none, not written |
   | `rosters_table_name` | season rosters | none, not written |
   | `team_seasons_table_name` | each team per season (`season` mode only) | none, not written |

7. `video_id` (optional, `list` mode with exactly one game): a project video
   of the game, written on that game's row in the games table.

A `list` or `datatable` sync loads at most 1,000 distinct games. A list or
column that names more is refused. It is never read in part. `dates` and
`season` have no game limit. A date range holding more than 1,000 games is
written 100 games at a time into the same tables, so load a whole season with
one connector instead of one per week. If such a sync stops partway, the games
already written stay, and running it again fills in the rest.

ESPN answers HTTP 403 when it has had many requests in a short time. The sync
then holds all its requests and tries again after 15 seconds, one minute and
three minutes before it gives up.

## 2. The games and teams tables

The games table has one row per game, primary key `espn_event_id`:
`game_name`, `game_date` and `start_time` (US Eastern), `sport`, `league`
(the league slug, for example `nba`), `season` (ESPN's season year),
`season_type` (`preseason`, `regular`, `postseason`, or empty for soccer,
whose season types name no phase), `venue`, `home_team_id`, `home_team`,
`away_team_id`, `away_team`, `home_score`, `away_score` and `video_id`.

The teams table has `league`, `espn_team_id`, `name`, `abbreviation` and
`color`, keyed by league and team id. Each league gets its own teams table,
even when a connector is reused. Repeated games update the same team row.
Teams from earlier games remain. A `season` sync writes every team of the
season, not only teams that played. Map the teams table before mapping games and
plays that reference teams. On those mapping steps, set
`require_resolved_relationships` to stop the step if any referenced team is
missing.

## 3. The plays table

One row per play. Each sport has its own plays table, because each sport has
its own columns and key. Every sport shares these columns:

| Column | Type | Meaning |
| --- | --- | --- |
| `game_id` | text | ESPN event id |
| `sequence` | integer | ESPN play sequence number |
| `feed_index` | integer | Position of the play in ESPN's feed for the latest load of that game, from 0. Sort by it for the order the game happened in |
| `play_id` | text | ESPN play id. Win probability joins on it |
| `period` | integer | Half, quarter, inning or period, from 1, then each overtime |
| `clock_display` | text | Game clock as ESPN shows it, e.g. `12:34`. Empty in baseball |
| `clock_seconds` | number | The clock display in seconds: time left in basketball and football, time elapsed in hockey |
| `team_id`, `team_name` | text | Team the play belongs to, empty for period ends and other team-less plays. In football, the offense |
| `home_team_id`, `home_team_name` | text | Home team |
| `away_team_id`, `away_team_name` | text | Away team |
| `type_text` | text | ESPN play type, e.g. `JumpShot`, `Pass Reception`, `Strike Looking` |
| `text` | text | Play description |
| `scoring_play` | boolean | Whether the play scored |
| `score_value` | integer | Points scored on the play. Empty when ESPN gives none, as in football |
| `home_score`, `away_score` | integer | Score after the play |
| `league` | text | League slug, e.g. `mens-college-basketball` |

Each sport adds its own columns and key:

- **Basketball**, key `(game_id, sequence)`: `shooting_play`, and for a
  field-goal attempt `shot_x` and `shot_y` in feet. `shot_x` runs across the
  court (25 is the basket), `shot_y` out from the baseline of the basket
  attacked. Free throws and attempts ESPN did not locate are empty. Men's
  college games have two halves, women's college and pro games four
  quarters.
- **Football**, key `(game_id, play_id)`: `drive_id`, `drive_index`,
  `offense_team_id`, `down`, `distance`, `yard_line`, `yards_to_endzone`,
  `down_distance_text` (e.g. `3rd & 6 at OSU 29`), `possession_text`,
  `end_yard_line`, `stat_yardage`, `scoring_type`, `is_turnover` and
  `is_penalty`. ESPN repeats sequence numbers in football, so plays are keyed
  by play id.
- **Baseball**, key `(game_id, play_id)`: one row per pitch and play event,
  with `half_inning` (`top`, `bottom`, `mid`, `end`), `at_bat_id`,
  `at_bat_pitch_number`, `outs`, `balls`, `strikes`, `pitch_type`,
  `pitch_velocity`, `pitch_x`, `pitch_y`, `hit_x`, `hit_y`, `bat_side` and
  `summary_type`. There is no game clock.
- **Hockey**, key `(game_id, sequence)`: `rink_x` and `rink_y`, where on the
  rink the event happened in feet from center ice, and `strength`.

Every id is text, so a play without a team never turns the id columns into
numbers.

## 4. Player box scores and win probability

The player stats table is long: one row per player, stat group and stat,
keyed by `(game_id, athlete_id, stat_group, stat)`, so every sport shares one
shape. Columns: `game_id`, `league`, `team_id`, `athlete_id`, `athlete_name`,
`position`, `starter`, `stat_group` (`game` for basketball and soccer,
`passing`, `batting`, `pitching` and so on elsewhere), `stat` (ESPN's stat
name, e.g. `points`), `stat_label` (e.g. `PTS`), `value_text` exactly as ESPN
shows it (`5-10`, `+3`, `12:31`) and `value_number`, the same value as a
number when it is one. Players who did not play have no rows.

The win probability table has one row per play ESPN scores, keyed by
`(game_id, play_id)`: `league`, `feed_index`, `home_win_probability` and
`tie_probability`, both from 0 to 1. Join it to the plays table on
`game_id` and `play_id`. ESPN publishes win probability for basketball,
football and baseball, not for hockey or soccer.

## 5. Season rosters

The rosters table lists who was on a team in a season, one row per athlete,
keyed by
`(league, season, espn_team_id, athlete_id)`. A `season` sync lists every
team ESPN has a roster for. A game sync lists the two teams of each loaded
game, in that game's season. `season` is ESPN's season year,
for example `2024` for the 2023-24 college basketball season. `athlete_id`
matches the player stats table, so box scores join to rosters on it.

Which athletes a team had is historical: a 2024 game gets the 2023-24 roster,
not today's. ESPN does not keep an athlete's details per season, though. For
any season it returns the athlete's details as they are today, so a player
who was a freshman in 2023-24 reads `Senior` three years later. Those columns
are named for it:

| Column | Meaning |
| --- | --- |
| `athlete_name`, `first_name`, `last_name` | Name |
| `birth_city`, `birth_state`, `birth_country`, `date_of_birth` | Hometown and date of birth |
| `bats`, `throws` (baseball), `shoots` (hockey) | Handedness, `L` or `R` |
| `current_jersey`, `current_position`, `current_position_name` | Jersey and position today |
| `current_class_year`, `current_experience_years` | Class today (college only: Freshman to Senior), and years played |
| `current_height_inches`, `current_weight_pounds`, `current_display_height`, `current_display_weight` | Size today |
| `current_headshot_url` | ESPN's current headshot |
| `current_as_of` | The date the `current_*` values were read |

Each sync reads each team's roster once, even when the team plays several
loaded games, and a later sync reads it again, so `current_*` values follow
ESPN. Rosters cost one request per athlete (up to about 250 for an MLB team),
eight at a time. A team ESPN has no roster for that season, such as most
college baseball teams, makes each of its games refused like any other
missing table (section 7) in a game sync. In a `season` sync it is normal:
ESPN lists every college it has ever scheduled, most below Division I
without a roster, and those teams are listed in the sync result under
`teams_without_roster`. Each roster row traces back to the ESPN roster URL it
was listed at.

## 6. Whole seasons

A `season` sync reads, for each season in turn:

1. Every team ESPN files under the season: its season team list joined with
   its group tree, since each can miss a team the other has (a school new to
   Division I). Men's college basketball 2024 has 928 teams.
2. Each team's season record, written to the team seasons table when it is
   named, and to the teams table when that is named.
3. Each team's roster, when the rosters table is named.
4. Each team's schedule, preseason through postseason. Every game on any
   team's schedule is the season's games: 6,249 for men's college basketball
   2024, 334 for the NFL in 2024.
5. Each game, written `100` at a time with its plays and the other per-game
   tables. A game that is not final yet (scheduled, postponed) is counted
   under `games_not_final` and loaded by a later sync of the season, so a
   scheduled sync of `"current"` keeps the season up to date.

The team seasons table has one row per team per season, keyed by
`(league, season, espn_team_id)`:

| Column | Meaning |
| --- | --- |
| `display_name`, `short_name`, `location`, `team_name`, `abbreviation`, `slug` | Names that season |
| `color`, `alternate_color`, `logo_url` | Colors (hex, no `#`) and ESPN's logo |
| `is_active` | Whether ESPN marks the team active |
| `group_id`, `group_name`, `group_short_name`, `group_is_conference` | The team's group that season: its conference in college (`Big Ten Conference`), its division in the NFL, NBA, NHL and MLB (`NFC South`). Teams outside Division I read `Non-NCAA Division I` |
| `venue_name`, `venue_city`, `venue_state` | Home venue |

The group is that season's, so a school that changed conference reads its
old conference in earlier seasons.

A full season of men's college basketball is about 16,000 requests: some 4
minutes to read its teams and rosters and 15 to 25 more for its games. The
sync result lists each season with its counts of teams, rosters, athletes,
`teams_without_roster`, and games listed, loaded, not final and skipped.

## 7. When a game is refused

Every game is fetched and checked before any row is written. A game is
refused when:

- ESPN has no game with that event id in the connector's league (HTTP 404),
  or the summary names a different league.
- the game is not final, for example scheduled or in progress.
- ESPN has no play-by-play, box score, win probability or season roster for
  it and that table was requested.
- the play-by-play is incomplete: no play reaches the final score, or a play
  shows a score past it. ESPN sometimes appends stale corrections after the
  final whistle. Those are kept, since a play reached the final score.
- a play or box score row is malformed: no id, an unreadable clock, a team
  not in the game, a repeated play, or the wrong number of stat values.

With `incomplete_games: fail` (the default), one refused game fails the
sync, the error names each refused game and why, and no table changes. With
`incomplete_games: skip`, the other games are written and the sync result
lists each skipped game and its reason under `skipped`. In a game sync, a
sync where every game is refused still fails.

Every season has games ESPN never fully filed: men's college basketball 2024
has 195 of its 6,249 without complete play-by-play. A `season` sync
therefore defaults to `skip` and lists them. With `fail` set explicitly, a
`season` sync writes as it goes, so it stops at the batch holding
the refused game: the season's teams and rosters and the earlier batches stay
written, and re-running the season upserts them. A roster ESPN lists but
cannot give whole (an athlete it lists but does not return) is treated the
same way. With `skip` it is listed under `skipped_rosters`.

ESPN's box scores for NFL preseason games list a QBR stat they give no value
for. Those games load without a QBR row.

Refusals are marked `config_invalid` and are not retried. ESPN rate limits
(429), server errors (5xx) and dropped connections get up to three attempts
per request, then fail the sync as transient.

## 8. Re-running and provenance

Rows are upserted by each table's key. Loading a game again commits one new
table transaction per table and adds no duplicate rows. A worker retry of the
same sync job commits nothing new. Plays already in the table that ESPN no
longer lists for a game stay in the table, with the `feed_index` of the load
that last saw them.

Each loaded game records a lineage edge from the connector to each game
table it wrote, scoped to the rows whose game id is that event, with the ESPN
URL it was read from. Each team and team season traces to the ESPN season
team record it came from. A game sync's result lists every game with its
source URL and its play, player stat and win probability row counts. A
`season` sync's result lists each season's counts instead (section 6).

## 9. Use it in a pipeline

Add the connector as a `connector_sync` node with `dispatch_mode:
"pipeline"`. To take event ids from an earlier step, bind that step's output
table to the seed:

```json
{
  "node_key": "espn_plays",
  "node_type": "connector_sync",
  "dependencies": [{"node_key": "games"}],
  "config": {
    "connector_id": "<connector id>",
    "dispatch_mode": "pipeline",
    "skip_border_ontology": true,
    "input_bindings": [
      {"upstream_node_key": "games", "asset_kind": "datatable", "config_field": "seed_datatable_id"}
    ]
  }
}
```

The connector's own `seed_column` names the event id column of the bound
table. A bound table replaces the connector's saved `seed_datatable_id` for
that run. `skip_border_ontology` lets the run succeed while the tables have
no ontology mapping. Leave it out once they are mapped.

## 10. Connections made as ESPN College Basketball

Connections, tables and pipeline steps created with the earlier
`espn_basketball` connector were moved to `espn` by migration 0842. Their
league gained its sport (`mens-college-basketball` became
`basketball/mens-college-basketball`), and their plays, games and teams
tables keep syncing in place. The next sync adds the `play_id` and `sport`
columns.
