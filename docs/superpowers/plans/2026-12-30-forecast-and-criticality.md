# Build plan: where the oil goes, and how critical it is

Dec 30, 2026

After this step, every confirmed oil slick gets a forecast for the next 1, 2, 3 or 7 days: where the oil can be, which shore or dry seabed it can reach, and when. From that the backend calculates how critical the slick is, from 0 to 100, and shows each number behind it.

It is step 5 of the approved [Caspian backend design](../specs/2026-12-28-caspian-backend-design.md). You approved it on 30 December 2026 and added a 7-day view. This text has both.

## Result

Built on 30 December 2026 as version 3.6.0. The API now answers where the oil of a confirmed slick can go within 1, 2, 3 or 7 days, and how critical the slick is.

| Claim | Pass mark | Result | Passed? |
| --- | --- | --- | --- |
| The physics is right | Within 2 km of OpenDrift after 3 days | At most 0.3 km after 3 days and 0.4 km after 7, from four places with the same wind | Yes |
| Oil never crosses land | No path crosses land | None around the Absheron and Tupkaragan peninsulas | Yes |
| The same question gives the same answer | Every number is equal | Equal | Yes |
| The area is honest | At least 80% of a slick that is seen later is inside | 8 slicks seen twice: 7 lie completely inside, one to 32%. On average 91% | Yes, but mostly for the first 12 hours |
| The August spill still fits | All of it inside | 96% after 84 hours | **Almost.** The first try said 100% |
| The dry seabed map is right | 27 of 30 places | 30 of 30. Three of them are reeds, not dry ground | Yes |
| Each place has a source | All | All 44 | Yes |
| The live backend can carry it | Under 1 minute, and room for it in 1 GB | 22 to 28 seconds in a test with real wind, most of it to load the wind. At most 340 MB | Yes, after a repair, see below |

**The slicks that were seen twice.** I searched 5,271 radar images since 2024 for passes over the same sea within three days, and looked through 866 small pictures. In eight cases the same shape is there again: seven after 12 hours, one after 36 hours. I chose them by their look, before calculating any forecast. In five I am sure that it is the same slick, in three only fairly sure. The one that misses is one of those three. I left out a place at 38.69 N 49.44 E, where a slick is there on every second image, because something leaks there all the time.

In these eight cases the oil moved differently from the wind alone, by 0.11 metres a second towards each side. The forecast allows for 0.1. So that number was right and stays. It was chosen from the August spill, before these slicks were known.

| First seen (UTC) | Place | Hours until the second image | Is it the same slick? | Inside the possible area |
| --- | --- | --- | --- | --- |
| 2024-08-15 14:36 | 40.12 N 50.77 E | 12 | Likely | 32% |
| 2025-05-25 14:28 | 38.05 N 52.83 E | 12 | Sure | 100% |
| 2025-06-11 14:36 | 38.63 N 50.94 E | 12 | Sure | 100% |
| 2025-06-23 14:36 | 37.34 N 50.44 E | 12 | Sure | 100% |
| 2026-07-14 14:27 | 37.45 N 52.98 E | 12 | Likely | 100% |
| 2026-09-12 14:27 | 38.08 N 53.11 E | 12 | Sure | 100% |
| 2026-10-17 02:41 | 38.48 N 50.88 E | 36 | Likely | 100% |
| 2026-11-23 14:27 | 37.86 N 52.84 E | 12 | Sure | 100% |

**What this does not show.** The label `not_validated` stays, for four reasons: seven of the eight cases cover only 12 hours, all eight lie south of the area that we watch, nobody confirmed that they are oil, and I judged the shapes myself. The proof run over 14 days will add slicks from our own area.

**Against OpenDrift.** Both programs got the same wind of August 2025, no current and the same spreading. This is how far the middles of the two clouds are apart:

| Start | After 1 day | After 3 days | After 7 days |
| --- | --- | --- | --- |
| 42.0 N 50.5 E | 0.01 km | 0.11 km | 0.09 km |
| 38.2 N 51.6 E | 0.10 km | 0.19 km | 0.37 km |
| 44.4 N 48.6 E | 0.03 km | 0.09 km | 0.31 km |
| 45.8 N 52.0 E | 0.09 km | 0.31 km | 0.39 km |

**What the review found.** One fresh Claude read all the code and tried to break it. It found the physics right. These points were wrong and are repaired, each with a test that failed before:

- **Memory.** After a few forecasts, the worker kept so much memory that the next large radar image needed 1,210 MB. The server has 1,024 MB, so it would have stopped. Now the same test needs at most 714 MB.
- **Old slicks looked like emergencies of today.** Now the active ones come first in the list, and the ranking of threatened ports and platforms has only active ones.
- **A second person who only agreed** deleted the forecast for some minutes. Now it stays, because nothing about the slick changed.
- **Two addresses** showed the steps up to day 7 without the warning. Now they have it.
- **Small ones:** the areas now hold only oil that still floats. The first step is the outline of the slick itself. A line of 14 km in the open sea off Iran was land by mistake, where two files of the water map meet. A number in the settings that would break the forecast is refused at the start. A slick from before the wind archive says so instead of waiting for ever.

**One thing to know about the score.** The protected zone of the northern Caspian covers about 49,000 km². So every slick there gets the full 100 for "time until a sensitive place", which is 20 points more in the criticality.

**What changed while building**

- **Seven days.** You added them. Days 4 to 7 have one step a day and always a warning.
- **The coast** comes from five months of photos, June to October 2026, because storm water on the flats of the north looked like sea in a single month.
- **Places:** 44 in all. The port of Prorva is left out, because the sea is more than 3 km away from it now. For the power plant of Aktau the list has its sea water intake. The open map has no outline of the Astrakhan reserve and only a part of the Hazar reserve, so the forecast does not name them.
- **Areas are only in the forecast addresses.** The list of incidents would have become very large with them.
- **An old forecast is thrown away at once** when an answer adds a piece to the incident or takes one away. For some minutes there is none, and the answer says so.

## What works today, and what will be new

| | Today | After this step |
| --- | --- | --- |
| Forecast | None. The hackathon version showed 30 days with an invented wind and an invented current | 1, 2, 3 or 7 days with the real wind forecast |
| Its answer | | An area, and the chance for each stretch of shore. Never one exact line |
| Dry seabed | Not known to the backend | A map of it. The forecast names the parts that oil could reach |
| Criticality | Empty | 0 to 100, with critical, high, moderate or low, and the five numbers behind it |
| Ports, platforms, protected areas | 21 places from the hackathon. Some positions are wrong: Oil Rocks by 42 km, Kuryk by 21 km | Places with a source for each |

## What a first try showed

**Wind alone is not enough.** I tested the physics on the spill of August 2025, because [published maps](https://disasterscharter.org/activations/oil-spill-in-kazakhstan-activation-983-) show it twice: on 16 August and again on 19 August. I took the wind forecast that was known on 16 August. With wind alone, the oil moves about 15 km. On the maps, the same shape lies about 60 km further north. So a sea current of about 0.17 metres a second carried it, and the wind forecast does not know about that.

The picture of this test is in the published version of this plan, and in the project files as `step-5/august-test.png`.

That it is the same slick is my own reading of its shape. Nobody has confirmed it.

**Nobody offers currents for the Caspian.** I checked seven sources: four from the ocean models of Copernicus, NOAA and the European weather centre, and three sets of measured currents. Six are empty in the Caspian. The seventh has the same near-zero number everywhere. A [review from 2026](https://www.mdpi.com/2077-1312/14/16/1531) says the same. I also tried a small current model of my own, driven by the wind. It gave 1 to 2 centimetres a second at that place, about a tenth of what was needed, so I leave it out. A [Kazakh study](https://bulletin-geography.kaznu.kz/index.php/1-geo/en/article/view/1622) used a similar, professional model for this spill and also found only a small movement.

**So the forecast says openly what it does not know.** It runs 200 times. Each run gets a slightly different effect of the wind and a different unknown current, mostly between 0 and 0.2 metres a second. The answer is the area where 9 of 10 runs end. In the August test, the slick that was seen on 19 August lies inside that area. With wind alone, nothing of it does.

That is a good sign but not yet a proof, because I chose the strength of the unknown current after seeing this spill. The real proof needs other slicks, see “How we prove it”.

## How many days

You said that on the website people could choose the days. They can here too: 1, 2, 3 or 7. The further ahead, the less a forecast says:

| Days ahead | How far off the oil can be because of unknown currents | Area where a slick of 2 to 17 km² can be |
| --- | --- | --- |
| 1 | 19 km | 1,300 to 1,600 km² |
| 2 | 37 km | 4,200 to 4,400 km² |
| 3 | 56 km | 7,300 to 8,500 km² |
| 7 | 130 km | A circle 260 km wide. The sea is about 320 km wide on average |
| 14 and 30 | 260 km and more | The whole middle of the sea |

The first 3 days are the real forecast. After that a new satellite image tells more than any calculation. You asked for 7 days too, so there is a rough view of a week, and the API sends a warning with it that the website must show. The criticality uses only the first 3 days. There is no view of 14 or 30 days: the wind forecast ends after 16 days, and a government expert would see at once that such a forecast is empty.

## Shore and dry seabed

You asked that the forecast says when pollution will go to the dry seabed. It will. Satellites cannot see what is in the ground, but they show where the sea was and is not any more.

I compared a [map of all water since 1984](https://developers.google.com/earth-engine/datasets/catalog/JRC_GSW1_4_GlobalSurfaceWater) with satellite photos of July to September 2026. About 12,000 km² near the coast were under water at times since 1984 and are dry now. That includes some river land. At least 1,000 km² of it fell dry after 2021. Most of it is in the north, near Atyrau and east of Kashagan.

The map is in the published version of this plan, and in the project files as `step-5/dry-seabed.png`.

For each stretch of 5 km of shore, the forecast gives the chance that oil arrives within the chosen days, and the first hours when that is possible. Where the land behind it is dry seabed, it says so. It means “could reach this edge”. How far a storm pushes water and oil over the flat land is not calculated.

## How critical a slick is

The design you approved has five numbers. Each goes from 0 to 100, and the criticality is their average.

| Number | 0 means | 100 means |
| --- | --- | --- |
| Size | No area | 50 km² or more. 12 km² gives 50 |
| Distance to the coast | 100 km or more | At the shore |
| Hours until the coast | Not within 72 hours | Now |
| Hours until a protected area, port, platform or water intake | Not within 72 hours | Now |
| How sure the backend is that it is oil | Not sure (33) | Very sure (100) |

“Until” is the first hour when at least 1 of 10 runs brings at least 2% of the oil there.

The names are those of the hackathon website: **critical** from 80, **high** from 60, **moderate** from 35, below that **low**. One rule is added: a slick of 25 km² or more is always at least high. Without it, the spill of August 2025 would get 35 and be moderate, because it was 90 km from the coast.

| Example | Size | Distance | Coast | Places | Sure | Result |
| --- | --- | --- | --- | --- | --- | --- |
| Spill of August 2025, 49 km² | 99 | 10 | 0 | 0 | 67 | 35, raised to 60: **high** |
| Real find near Baku of 28 December, 17 km², not confirmed | 58 | 93 | 42 | 0 | 67 | 52: **moderate** |
| Invented, 49 km², 3 km off Aktau, wind towards the land | 99 | 97 | 92 | 92 | 67 | 89: **critical** |
| The same with wind towards the sea | 99 | 97 | 80 | 0 | 67 | 69: **high** |

These come from the first try and can change a little. In all four, “sure” is set to medium.

The website had 12 numbers, among them poison, people nearby and damage in dollars. Nobody measured those, so they stay out. All weights are in one settings file, so experts of the government can change them without touching the code.

**Algae and muddy water** get no forecast and no criticality in this version. Algae grow and die, and mud sinks, so the physics of oil would be wrong for them. Blooms in the north also cover thousands of km² each summer and would push every oil slick down the list.

## What I need from you

- [ ] Read this plan and tell me if I can start.
- [ ] When you talk to the receivers, ask one more question: “Does anybody have sea currents for the Caspian, measured or from a three-dimensional model?” Kazhydromet, the ports or the oil companies at Kashagan could have them. With good currents, the areas become much smaller. The model that Kazhydromet uses for its [sea level forecasts](https://kazhydromet.kz/uploads/files_calendar/9683/file_en/6964d6f3425b1middle-30-12-2025-04-01-2026-eng.pdf), MIKE 21, is probably not enough, because the Kazakh study above used it too.

The second point does not hold up the start. There is no new account, no new cost and no new password.

## Choices I made

Tell me if you want any of them different.

| Choice | Why | What it costs |
| --- | --- | --- |
| Areas and chances, no exact line | One line would have been wrong by about 50 km in the August test | The website must draw areas, not only a path |
| Only confirmed oil gets a forecast | You decided that a person confirms first | A find that nobody has judged has no forecast |
| The forecast starts at the time of the image and is made again every 6 hours, until the image is 72 hours old | NOAA publishes a new wind forecast every 6 hours | Numbers can change during the day. The time of the calculation is always shown |
| Our own engine is repaired. The free tool OpenDrift is used only to compare | OpenDrift has a licence (GPL) that would bind the whole product | More tests to write |
| Places come from [OpenStreetMap data](https://docs.overturemaps.org/attribution). Places without a source are removed | The government will check this list first | Some of the 21 places disappear, for example the solar farm. The source must be named on the website: “© OpenStreetMap contributors” |
| Under ice the forecast gives a warning | Oil under ice moves differently, and we cannot calculate it | In winter the north has forecasts with a warning |

## What changes in the API

No address is removed. The version becomes 3.6.0.

| Address | Change |
| --- | --- |
| `GET /incidents/{id}/forecast` and `GET /forecast/trajectory/{id}` | Real answers. New: `?days=1`, `2`, `3` (used without it) or `7`. For every 6 hours, and for every 24 hours after day 3: the centre, the likely area (half of the runs) and the possible area (9 of 10 runs) as GeoJSON. Then the shore stretches with chance, first hour and `dry_seabed`. With 7 days also a `warning` to show |
| `GET /timeline` | Filled with the same steps, up to day 7 |
| `GET /incidents`, `GET /incidents/{id}` | `priority_score`, `urgency_classification` and `coastline_distance_m` are filled. New: `priority_factors` with the five numbers |
| `GET /incidents/{id}/risk`, `GET /oil-gas/risk` | The chance that oil reaches a port, platform or water intake, and when |
| `GET /assets` | Corrected places, each with a new field `source` |
| `GET /health` | `drift_forecast` and `cleanup_priority` become `available`. It says how old the newest wind is |

Every forecast carries the label `wind_only` and `not_validated`. `urgency_classification` becomes one word, `critical`, `high`, `moderate` or `low`, in place of the long English sentence. Oil in tonnes stays empty, because a satellite does not see how thick the oil is.

## How we prove it

The results go into this document, also when they are weak.

| Claim | Test | Pass mark |
| --- | --- | --- |
| The physics is right | Simple cases calculated by hand, and OpenDrift with the same wind and start | The centre is the same within 2 km after 3 days |
| Oil never crosses land | 200 runs around the Absheron and Tupkaragan peninsulas | No path crosses land |
| The same question gives the same answer | The same slick twice | Every number is equal |
| The area is honest | Other slicks that satellites saw twice within 3 days, from the images since 2024. None of them was used to choose the unknown current | At least 80% of the slick seen later is inside the area. If I find fewer than 3 such slicks, the label `not_validated` stays, and I tell you |
| The August spill still fits | The test from above with the finished code | All of it inside the area |
| The dry seabed map is right | 30 places compared by eye with photos | 27 of 30 |
| Each place has a source | Every port, platform and area | All |
| The live backend can carry it | Time and memory of one forecast | Under 1 minute and 200 MB. The first try took 1 second |

## What can still go wrong

- **The real currents are stronger than the forecast allows for.** Near the Absheron peninsula, up to [0.6 have been measured](https://os.copernicus.org/articles/10/459/2014/os-10-459-2014.pdf). Then oil can leave the area. If the other slicks show this, I make the areas larger.
- **The areas are large.** People may expect one line on the map. The guide for the frontend explains how to show an area.
- **Few slicks were seen twice.** Satellites pass the same place only every few days, so the proof can stay thin.
- **The sea falls further.** The map of the dry seabed is from summer 2026 and should be made again each year. The tool for it stays in the repository and needs about 200 of the 30,000 free Copernicus units.

## Build tasks

This part is for the builder. Each task starts with tests that fail, ends with the whole suite green, and is one or more commits on the branch `forecast`. Paths are inside `KazakhAI_ML_Gemini/` unless they start with `docs/`.

**Goal:** a drift forecast of up to 7 days and a criticality of the first 72 hours for every confirmed oil incident, calculated by the worker and served by the API.

**Architecture:** `src/forecasting/` gets four small modules: `wind.py` reads GFS, `coast.py` knows sea, land, dry seabed and places, `drift.py` moves particles and knows nothing of the database, `criticality.py` turns numbers into a score. `run.py` joins them for one incident. The worker calls it, the API only reads.

**Tech stack:** Python 3.12, numpy, scipy, rasterio, PostgreSQL, FastAPI. No new package on the server.

**Rules for every task**

- Backend only. No value is ever invented: what was not measured or calculated is `null`.
- All numbers that a person may want to change are in `src/forecasting/settings.json`: the share of the wind (0.02 to 0.04), its turn to the right (0 to 25 degrees), the unknown current (0.1 m/s for east and for north), the random spread (10 m²/s), 200 runs, 100 particles, steps of 30 minutes, the five weights, the four bands and the 25 km² rule.
- Texts for people say “could reach”, never “will reach”.
- Downloaded files are untrusted. They are opened only with the driver they need.

**What the reviewer of the code should look at first**

1. A person changes an answer while the forecast is being calculated. Expected: the old result is thrown away and never shown for the new pieces. Task 6.
2. NOAA is away, or only half of the hours are there. Expected: the last good forecast stays, with its time, and `/health` says what is missing. Tasks 1 and 6.
3. A slick that touches the shore, or lies in a harbour that the map counts as land. Expected: it starts from the nearest sea within 3 km, and hours until the coast are 0. Task 3.
4. A person asks for 7 days. Expected: the warning is always there, and the criticality is the same as with 3 days. Task 7.
5. An algae or mud incident, a withdrawn one, or one older than 72 hours. Expected: algae, mud and withdrawn incidents have a clear 404 and no score. An older one gets one forecast that is never renewed. Tasks 6 and 7.

### Task 1: the wind of the coming days

Files: `src/forecasting/wind.py`, `src/detection/conditions.py`, `tests/test_wind.py`.

- `wind_for(start, hours, known_at) -> Wind`, with `Wind.at(when, x, y) -> (east, north)` in m/s for arrays in EPSG:32639, and `Wind.source`, `Wind.newest_run`, `Wind.ice_at(when, x, y)`.
- One field every 3 hours, over 7 days, for the box 45 to 56 E and 35 to 48 N. The future comes from the newest run that was complete at `known_at`, the past from the run closest to each hour. Between hours and squares it interpolates.
- The download code of `conditions.py` is shared, not copied.
- Tests: a wind of 10 m/s to the east stays 10 m/s to the east in every place. A run that is not complete falls back to the one before. After 4 runs, `WeatherNotReady` is raised.

### Task 2: sea, land and dry seabed

Files: `tools/build_coast.py`, `src/forecasting/coast.tif`, `src/forecasting/coast.py`, `tests/test_coast.py`.

- `coast.tif`: the whole Caspian in squares of 500 m, EPSG:32639. 0 is land, 1 is sea, 2 is dry seabed. The map holds the whole sea, so oil can never leave it.
- Sea is what is water on photos of at least two of the five months June to October 2026 (one month is enough where water was seen 95% of the time before 2022, because the sun glares on the open sea in some months) and belongs to the one body of water that contains 51.05 E 42.50 N. Dry seabed is land that was water in at least 10% of the time between 1984 and 2021, is connected to today's sea, and lies within 60 km of it.
- `kind_at(x, y) -> ndarray`, `km_to_land(x, y) -> ndarray`, `nearest_sea(x, y, within_m) -> (x, y) | None`.
- Tests: Aktau is land, 51.05 E 42.50 N is sea, 53.145 E 46.288 N is dry seabed, Kara-Bogaz-Gol is not sea.

### Task 3: the drift

Files: `src/forecasting/drift.py`, `tests/test_drift.py`. Deleted: `src/forecasting/simulate_drift.py`, `src/forecasting/caspian_mask.py`.

- `drift(outlines, start, wind, coast, settings, seed) -> Drift`. `Drift` has the places of all particles for every 6 hours until 72 and every 24 hours until 168, and for each particle the hour and square where it stranded.
- A particle starts at a random point inside the outlines. All particles of one run share the share of the wind, the turn and the current.
- Each step is checked in pieces of at most 500 m, so nothing jumps over a spit of land.
- `possible_area(drift, hour, share) -> GeoJSON`: for each starting point the ellipse that holds `share` of its ends, joined together, without land.
- Tests: no wind and no current keeps the centre within 1 km. Wind of 10 m/s with 3% and no turn moves it by 25.9 km a day. The same seed gives equal numbers. No path crosses the Absheron peninsula.

### Task 4: places and shore stretches

Files: `tools/build_places.py`, `src/forecasting/places.geojson`, `src/infrastructure/assets.py`, `src/forecasting/reach.py`, `tests/test_reach.py`, `tests/test_assets.py`.

- `places.geojson`: protected areas as outlines, and ports, terminals, platforms, power plants and water intakes as points, each with `id`, `name`, `kind`, `country` and `source`. The IDs of the 21 old places stay where the place stays.
- `reach(drift, coast, places, settings) -> Reach`: for each shore square of 5 km and each place the chance after 24, 48, 72 and 168 hours, and `first_hour`, the first hour when at least 10% of the runs brought at least 2% of the oil there. A point is reached within 3 km.
- Shore stretches with a chance under 5% are left out.
- Tests: with onshore wind the nearest stretch has the highest chance. A slick inside a protected area reaches it at hour 0. Every place has a source.

### Task 5: the criticality

Files: `src/forecasting/criticality.py`, `tests/test_criticality.py`. Deleted: `src/pipeline/priority_engine.py`, `src/pipeline/oil_gas_risk.py`.

- `criticality(size_km2, km_to_coast, hours_to_coast, hours_to_place, confidence, settings) -> Criticality(score, band, factors, raised_by_size)`.
- Size is `100 * sqrt(size / 50)`, at most 100. Distance is `100 * (1 - km / 100)`. Hours are `100 * (1 - hours / 72)`, and `None` gives 0. Confidence is 100, 67 or 33 for `high`, `medium` or `low`. A missing confidence counts as `low`.
- Tests: the four examples of this plan. 25 km² gives at least 60, and `raised_by_size` says so.

### Task 6: the worker makes the forecast

Files: `src/forecasting/run.py`, `src/worker.py`, `src/review.py`, `src/storage/db.py`, `src/storage/migrations/006_forecast.sql`, `tests/test_forecast_run.py`, `tests/test_worker.py`.

- Migration: `forecasts` gets `hours`, `likely_area` and `possible_area`. A new table `forecast_runs` keeps for each incident when it was made, which wind it used, the settings, the shore stretches, the places and the `review_id` it is based on. `incidents` gets `priority_factors`.
- Every minute the worker looks for one oil incident without a forecast, with a newer answer, or with a newer wind run while it is active. A past incident gets one forecast, with the wind of its days.
- The result is stored in one transaction, and only if the newest `review_id` of the incident is still the same.
- A new answer removes the score and the forecast at once. The worker writes new ones within about 2 minutes. Without a forecast there is no score.
- Tests: an upgrade of a filled database of version 3.5.0. NOAA away keeps the last forecast. An error in one incident does not stop the others.

### Task 7: the API

Files: `api/app.py`, `tests/test_forecast_api.py`, `tests/test_risk.py`, `tests/test_routes.py`.

- The answers in the table “What changes in the API”. `spread_area_km2` is the size of the possible area, and `dispersion_radius_km` the distance from the centre that holds 9 of 10 particles. `active_fraction` and `beached_fraction` are filled, `in_protected_ecosystem_zone` too. `remaining_mass_tons`, `forecast_spread_rate_km2_day`, poison, people and dollars stay `null`. Any other `days` than 1, 2, 3 or 7 gives 422 with the reason. An unknown ID gives 404. An algae or mud incident gives 404 with “There is no forecast for this type of pollution.”
- `risk_score` is the chance in percent after 72 hours. `threat_level` is `CRITICAL` from 50, `HIGH` from 25, `MODERATE` from 10, else `LOW`. `arrival_days` is `first_hour / 24`, or `null` when fewer than 10% of the runs arrive.
- Tests: every field of the old contract is still there. The answer for 7 days stays under 1 MB.

### Task 8: the proof

- Every row of “How we prove it”. The search for slicks that were seen twice uses only catalogue searches, and at most 2,000 Copernicus units for images.
- If the 80% is missed, the unknown current in `settings.json` is raised once, and the result says that this was done.

### Task 9: guides and going live

Files: `frontend_integ.md`, `README.md`, `docs/deploy-railway.md`, the design document.

- The frontend guide gets an example answer and explains how to draw the two areas, the shore stretches and the dry seabed.
- One review of the whole branch by a fresh reviewer, one round of fixes, then the pull request.
- After the merge: every address once, and the first real forecast looked at on the map.

## Sources

- Wind: NOAA GFS, [open data on AWS](https://noaa-gfs-bdp-pds.s3.amazonaws.com/), free for any use.
- Range of the wind effect (1 to 6%, 0 to 25 degrees) and the missing currents: [review of 2026](https://www.mdpi.com/2077-1312/14/16/1531).
- Water since 1984: [JRC Global Surface Water](https://developers.google.com/earth-engine/datasets/catalog/JRC_GSW1_4_GlobalSurfaceWater), source: EC JRC/Google.
- Water in summer 2026: Copernicus Sentinel-2 data.
- Maps of the spill: [Charter activation 983](https://disasterscharter.org/activations/oil-spill-in-kazakhstan-activation-983-).
- Protected areas and ports: [Overture Maps, from OpenStreetMap](https://docs.overturemaps.org/attribution), licence ODbL.
