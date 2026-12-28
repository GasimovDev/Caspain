# Build plan, step 3: first detector

Dec 28, 2026

After this step the backend checks every stored radar image by itself and outlines dark patches that could be oil. It calls them possible slicks, never oil, because a person confirms them in step 4. This plan carries out step 3 of the approved [Caspian backend design](../specs/2026-12-28-caspian-backend-design.md).

## What you will be able to see

- Each image in `GET /images` gets a result: **possible slicks**, **nothing found**, **not reliable** or **failed**, with the reason. The word “clean” is never used.
- Each possible slick has an outline on the map, its size in km², the wind at that hour and a score from 0 to 100 that sorts the list.
- Each result says how much of the sea could be checked. Ice, calm water, strong wind and the shore strip are left out and counted.
- The images already stored on Railway are checked too, without a new download.

## What a first try showed

I tried the method on our 20 real images in a throwaway test, outside the repository. It finds two slicks that are on the published maps of August 2025, it follows them only in part, and it also marks places that may not be oil.


The approved plan shows a picture here: the radar image of 16 August 2025 and the outlines of the first try.

| Question | Result of the try |
| --- | --- |
| Does it find the slick of 16 August 2025? | Yes, in 4 pieces with 50 km² together. All of them lie within 1 km of the line on the [map by Kazakhstan Gharysh Sapary](https://disasterscharter.org/activations/oil-spill-in-kazakhstan-activation-983-), which gives 82 km² |
| How much of that line does it follow? | About a third of its 150 km. Nearly half of the line lies in calm water, where the rules below say that nobody can judge |
| Does it find the slick of 17 August 2025? | Yes. Its largest patch, 52 km² off Aktau, is “possible oil” on the map by the Asian Institute of Technology. 82% of the patch lies within 1 km of their line |
| Does the score put them first? | Of the 88 patches in the 11 August images, pieces of the 16 August slick are 1st and 3rd. The 17 August patch is among the first seven |
| How many patches per image in calm summer weather? | 8 on average, between 0 and 18 |
| How many in the 9 December images? | 1 in total. 6 of the 9 images could hardly be checked, almost always because of ice |
| How long does one image take? | Up to 6 seconds and 500 MB of memory on my test machine |

Both maps call themselves preliminary and not checked in the field. My numbers are kind to the method, because I chose its settings while looking at the same images. The fair count comes from images it has not seen, see “How we prove it”.

## What I need from you

- [ ] Read this plan and tell me if I can start.

There is no new account, no new password and no new monthly cost.

## How the detector decides

Oil makes the sea smoother, so less radar comes back and the place looks dark. The detector looks for places that are darker than the sea around them. It uses fixed rules and no training.

1. **Take out the grain.** Radar images are grainy, so it averages small squares of 240 m.
2. **Compare with the neighbours.** Each point is compared with the usual brightness of the sea in a 12 km square around it.
3. **Outline.** It joins points that send back at least 30% less signal (1.5 dB) than the sea around them. One place inside must send back less than half (3 dB), and the average must be at least 44% less (2.5 dB).
4. **Leave out what nobody can judge.** The first 3 km from the shore, places right beside land that is newer than our map, places with ice, wind under 2 or over 12 m/s, and large calm areas.
5. **Drop the small and the huge ones.** A patch must have between 1 and 300 km² and be at most 6 km wide.
6. **Give a score.** Five things count equally: how dark it is, how alone it stands, how long and thin it is, how good the wind is, and its size. The score sorts the list. It is not a chance of being oil.
7. **Give the image a result.** With at least one patch it is “possible slicks”. With none, it is “nothing found” if at least half of the sea could be checked, and “not reliable” if less.

## Choices I made

Tell me if you want any of them different.

| Choice | Why | What it costs |
| --- | --- | --- |
| Wind and ice come from the American weather service NOAA (its model is called GFS), not from Open-Meteo | It is [open to the public and can be used as desired](https://registry.opendata.aws/noaa-gfs-bdp-pds), so nothing has to be bought before the handover. It also has ice, and I tested it for August 2025 and for today | The values are for squares of about 28 km. `/weather` stays on Open-Meteo for now |
| The existing worker does the checks | No third program to pay for and watch | A check needs about 500 MB of memory for a few seconds. Railway’s limit on your plan is 1 GB |
| Only the VV channel of the radar is used | In the VH channel 14 to 44% of the points have no signal at all | None now. Step 6 can use both |
| The first 3 km from the shore are left out | The sea has fallen since our 2021 shoreline, and dry strips look like oil | Oil close to the coast or in a harbour is not found. The published map of 18 August 2025 shows possible oil right up to the shore, so this is a real loss |
| Patches under 1 km² are left out | Below that, grain and small waves give too many false patches | Small spills are not found |
| Each result keeps the version of the detector | Step 6 can then be compared with this one on the same images | None |
| One new library, SciPy | It does the outlining, and it is free for any use | About 110 MB more on the server |

## What changes in the API

Nothing is removed or renamed. The version becomes 3.2.0.

| Address | Change |
| --- | --- |
| `GET /images` and `GET /images/{image_id}` | `checked_for_oil` becomes `true` after the check. New part `check`: state, result, reason, share of the sea that could be checked, what was left out, wind range, number of possible slicks, detector version, time |
| `GET /images/{image_id}` | New list `possible_slicks`: outline, centre, size in km², length, how much darker, wind, score |
| `GET /images?result=...` | New filter by result |
| `POST /detect/segment` | Returns the stored result of the image you name. It still answers 404 for an image that has not been checked |
| `GET /health`, `GET /stats` | Detector version, number of images waiting for a check, checks that failed, number of possible slicks |
| `GET /incidents` | No change. It stays empty until a person confirms a slick, which is step 4 |

## How we prove it

The results go into this document, also when they are weak.

| Claim | Test | Pass mark |
| --- | --- | --- |
| It finds a real spill | Run the finished detector on the images of 16 and 17 August 2025 and compare with the published maps of [Charter activation 983](https://disasterscharter.org/activations/oil-spill-in-kazakhstan-activation-983-) | Our outlines overlap theirs on both days, and our areas stand beside theirs |
| We know how often it is wrong | Run it on about 24 images it has not seen, from April, July and October 2026. I choose the days before I look, and I look at every patch by hand | Patches per image are counted and published, with my judgement: likely, unlikely or cannot tell |
| The same over 30 days in a row | The live backend collects them by itself until 27 January 2027 | The same count for those 30 days |
| It runs by itself | Leave it on at Railway after the merge | Each new image is checked within 3 hours of appearing in the catalogue, or the failure is recorded |

The 24 images cost about 2,400 of the free Copernicus units. By my own count we have used about 4,000 of the 10,000 for December, and what is left expires on 31 December.

## Build tasks

This part is for the builder. Each task starts with tests that fail, ends with the whole suite green, and is one or more commits on the branch `first-detector`. All paths are inside `KazakhAI_ML_Gemini/`.

**Rules for every task**

- Backend only. No value is ever invented: missing weather means waiting, not a default.
- The words “oil” and “clean” are not used for an unconfirmed result.
- Versions are fixed in `requirements-server.txt`. New: `scipy==1.18.1`.
- One check uses under 600 MB and under 60 seconds on the largest image.
- The numbers below live as named constants at the top of `src/detection/detector.py`, with `DETECTOR = "dark-patch-1"`.

### Task 1: wind and ice at the time of an image

Files: `src/detection/conditions.py`, `tests/test_conditions.py`, one recorded real answer in `tests/data/`.

- `conditions_at(when: datetime) -> Conditions`, with `wind_ms`, `ice_share`, `transform` and `source`. It raises `WeatherNotReady` when no file is there yet.
- Source: `https://noaa-gfs-bdp-pds.s3.amazonaws.com/`, file `gfs.t{run}z.pgrb2.0p25.f{hour}`. Only the three needed messages are fetched, by their byte range in the `.idx` file: `UGRD` and `VGRD` at 10 m, and `ICEC` at the surface.
- `Conditions.on_grid(bounds, step_m) -> (wind_ms, ice_share)` puts both on the image’s grid.
- Tests: 02:43:53 uses run 00 and hour 3. 14:29 uses run 12 and hour 2. 23:40 uses run 00 of the next day. A missing run falls back to the one 6 hours earlier, twice at most. After that, `WeatherNotReady`. A damaged file gives an error and no numbers.

### Task 2: the detector

Files: `src/detection/detector.py`, `tests/test_detector.py`.

- `find_patches(vv, wind_ms, ice_share) -> Detection`. A pure function: levels in, `patches`, `left_out` and `checkable_share` out. `vv` is the stored band on the 40 m grid, where 0 is no data and 1 is the darkest level.
- Work on 80 m pixels, averaged in power and not in dB. Smoothing 3 by 3. Background: mean dB in 151 by 151 pixels, three rounds, using only points between 4 dB brighter and 2 dB darker than the last background.
- Outline: connected points over 1.5 dB, with one over 3 dB, at least 1 km².
- Left out: `shore` under 3 km, `ice` from 15%, `wind` under 2 or over 12 m/s, `calm_water`. Calm water means that under 80% of the surrounding sea is usable background, or over 10% of the sea within 7 km is dark as well, or the patch is over 300 km² or over 6 km wide. A patch is dropped when over half of it lies in left-out sea.
- Score: 100 times the mean of five parts, each limited to 0 to 1. Darkness `(dB - 1.5) / 2.5`, alone `1 - dark share around / 0.10`, thin `(length / width - 1) / 9`, wind `min((w - 2) / 2, (12 - w) / 4)`, size `log10(km²) / 1.5`.
- Tests on a made sea with radar grain and a fixed seed: a line of 20 by 0.8 km, 5 dB darker, gives one patch with its area within 25%. A quiet sea gives none. A patch of 0.5 km² gives none. A calm area of 30 by 30 km gives none and counts as `calm_water`. Ice, strong wind, weak wind and shore are each left out and counted. Level 1 counts as dark and level 0 as no data. The largest image stays under the memory limit.

### Task 3: storing the results

Files: `src/storage/migrations/002_checks.sql`, `src/storage/db.py`, `tests/test_storage.py`.

- Table `image_checks`, one row per image: `state` (waiting, checking, done, failed), `attempts`, `next_try_at`, `started_at`, `last_error`, `result` (possible\_slicks, nothing\_found, not\_reliable), `checkable_share`, `left_out`, `wind_low_ms`, `wind_high_ms`, `weather_source`, `detector`, `checked_at`.
- Table `patches`: `patch_id`, `image_id`, `outline` as GeoJSON in longitude and latitude, `centre_lat`, `centre_lon`, `area_km2`, `length_km`, `contrast_db`, `wind_ms`, `score`.
- The migration puts every stored image in the queue, so the ones on Railway are checked without a new download.
- New in `Database`: `claim_check`, `check_done`, `check_failed`, `check_postponed`, `patches_of`, `count_checks`. `check_done` writes the result and its patches in one transaction and replaces older patches of that image. `image_stored` also queues the check.
- Tests: an old database with stored images gets its queue. Two workers never get the same check. A worker that dies in a check gives it back. A second check leaves no old patches.

### Task 4: the worker

Files: `src/detection/check.py`, `src/worker.py`, `tests/test_check.py`, `tests/test_worker.py`.

- `check_image(image) -> CheckResult` opens the stored file, compares its checksum, asks for the conditions and runs the detector.
- `Worker.tick()` does at most one check after its download. `--from` and `--to` also check the images of that period.
- `WeatherNotReady` waits one hour and does not count as an attempt. After 48 hours the check is `failed`. Any other error is tried 3 times.
- Tests: a stored image is checked in the same round. A failing check never stops downloads. Late weather waits. The three results follow the rule in “How the detector decides”.

### Task 5: the API

Files: `api/app.py`, `tests/test_images_api.py`, `tests/test_honest_answers.py`.

- The changes of the table in “What changes in the API”.
- Tests: each of the four results is answered with its fields. An unchecked image says `checked_for_oil: false`. No patch ever appears in `/incidents`. The word “clean” is in no answer.

### Task 6: real run

Files: `tools/draw_check.py`, which draws an image with its outlines for a person to look at.

- Run the 20 stored images, then the comparison with the Charter map, then the 24 new images with the hand count.
- If a setting has to change after that, the August result and the count are both done again and both versions are written down.

### Task 7: guides and going live

Files: `frontend_integ.md`, `README.md`, `docs/deploy-railway.md`, the design document.

- One review of the whole branch by a fresh reviewer, one round of fixes, then the pull request.
- After the merge: read the log on Railway, check that the stored images have results, and call every address once.

## What can still go wrong

- **Look-alikes.** Calm streaks, currents and algae can look exactly like oil. Radar alone cannot tell them apart, which is why step 4 has a person.
- **The slick is longer than the outline.** Faint parts and parts in calm water are missed. A person who sees one piece should look along the line.
- **The wind is a model, not a measurement.** For the slick of 16 August one model says 1.4 to 3.4 m/s and another 4 to 5 m/s. A slick near the limit of 2 m/s can be left out by mistake.
- **Winter in the north.** Under ice nothing can be checked, so from about December to March most northern images will say “not reliable”.
- **The weather files come late or not at all.** Then the image waits and is tried again. After two days it gets “failed” with that reason, and never a guess.

## Result

Built on 28 December 2026. The detector went through three versions, and the numbers of all three are below. The live backend runs `dark-patch-3`.

**The slicks of August 2025.** I compared the outlines with the maps that space agencies published then. The goal was to touch the published slick on both days, and all three versions do.

| Day | What the backend finds of the published slick | Share of the published area within 1 km of ours |
| --- | --- | --- |
| 16 August, 02:43 UTC | 3 pieces, 49 km², all within 1 km of the published line. Two of them have the highest and the fourth highest score of all 62 patches from the 11 images of these two days | 41% |
| 17 August, 14:30 UTC | The patch of 52 km² off Aktau | 43% |

More than half of the published slick is not found, mostly its faint parts. The published maps call themselves preliminary.

**Two finds that are not on those maps.** In the image of 16 August, 02:44 UTC, there is a very dark patch of 46 km² near Oil Rocks (40.45 N, 50.55 E) with a ship or platform in it, and one of 23 km² between platforms at 40.55 N, 50.27 E. They look like oil to me, but nobody has confirmed that.

**How often it is wrong.** I looked at every patch by hand, with a rule written down before I looked: “likely” is a narrow or sharply edged dark shape that stands alone or starts at a ship or platform.

| Images | Version | Patches | Likely | Cannot tell | Unlikely | Unlikely per image |
| --- | --- | --- | --- | --- | --- | --- |
| 24 from April, July and October 2026 | 1 | 206 | 6 | 22 | 178 | 7.4 |
| The same 24 | 2 | 61 | 6 | 17 | 38 | 1.6 |
| The same 24 | 3 | 67 | 6 | 17 | 44 | 1.8 |
| 8 fresh ones from May and September 2026 | 2 | 20 | 0 | 5 | 15 | 1.9 |
| The same 8 | 3 | 27 | 0 | 6 | 21 | 2.6 |

The six likely ones are all in the images of 11 October 2026 around the platforms near Baku. The 8 fresh images give the fairest number, because I chose the rules of version 2 while looking at the 24. With about 90 images a month, expect about 230 patches a month that a person will probably reject. Step 6 has to bring that down.

**What changed between the versions**

1. Version 1 had too many false patches. Version 2 also asks for 2.5 dB on average inside a patch, and leaves out patches right beside a bright area of 1 km² or more. That is land that has come out of the water since our map of 2021.
2. The reviewer found that version 2 missed slicks wider than about 2.5 km, although this plan promises 6 km. A dark area over a fifth of the 12 km square made its surroundings count as calm water. In version 3 it is half, which is what a slick of 6 km fills. This found the two patches near Oil Rocks, and it costs 0.4 more patches per image.

**The review.** One fresh reviewer read the whole code and found nothing critical and three important points. All three are fixed:

- Slicks wider than 2.5 km, as above.
- An image with only 4% data said “nothing found, 100% checked”. Now missing data counts as sea that nobody judged, and `left_out` has `no_data`.
- The largest possible image needed more memory than I had tested. Now the whole check is tested at that size and needs 594 MB.

**Decisions I made while building**

| Decision | What it costs if it is wrong |
| --- | --- |
| Surroundings darker than -26 dB count as calm water, a rule this plan did not have | A slick in very quiet water is reported as “could not be judged” |
| The 3 km from the shore are measured from the mainland and from islands of 10 km² and more, not from platforms and small islands | More false patches near small islands |
| Weather on land squares is replaced by the weather of the nearest sea | The wind right at the coast is a little less exact |
| A weather service that is down counts as “not ready yet”, for up to 48 hours | A wrong address would show as failed only after two days. The reason is visible before |
| The newest image is checked first | After a long pause old images wait longest |
| When the image store is away, the check waits and uses up no attempt | None seen |
| The number of a patch is never used again | A link to a patch stops working when its image is checked again |
| An image that was not checked has `possible_slicks: null`, not an empty list, and a check that was given up says `failed` | The frontend must handle both. The guide says so |
| April had only 1 image on the chosen days and July 4, so I took the first 8 images from the 10th of each month | The images are less spread over the month |

**Small faults I left for later.** None of them loses an image.

- If the weather index is there but its file is not, one of three attempts is used up.
- If the image store lists files but does not deliver them for more than 71 minutes, that check is given up until someone starts it again with `--from` and `--to`.
- If the worker is stopped at the wrong second, that check waits for an hour.
- The two days for missing weather also run while the worker is off.
- The weather file is not asked whether it holds the field we wanted. That matters only if NOAA’s index does not fit its file.
- An address with a NUL character in it answers 500 instead of 404.
- An image without a single point of data says wind 0 instead of nothing.
- Old images are not checked again by themselves when the detector changes. Step 6 needs that.
