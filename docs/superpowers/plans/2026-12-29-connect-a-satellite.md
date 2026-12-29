# Build plan: connect another satellite

Dec 29, 2026

After this step, the people who receive the project can send radar images from their own satellite to the backend, and Sentinel-1 keeps working as today. They can add, replace or remove a satellite without changing any code. This works for radar satellites. It does not work for camera satellites, and the government satellites I found in Kazakhstan and Azerbaijan are camera satellites.

It comes before step 5 of the approved [Caspian backend design](../specs/2026-12-28-caspian-backend-design.md).

## Result

Built on 29 December 2026, version 3.4.0, and live since 13:54 UTC. All tasks are done, and all 669 tests pass. The guide for the owner of a satellite is [connect-a-satellite.md](../../connect-a-satellite.md).

| Claim | Result |
| --- | --- |
| Nothing changes for us | Yes. All 160 finds in the 52 Sentinel-1 images are exactly the same as before, with their outlines, numbers and pictures |
| Another satellite goes through the whole chain | Yes. The ICEYE image of 736 MB was in after 19 seconds. 89% of its sea could be judged, and it has one find of 1.15 km². To me that one looks like calm water between small islands |
| A real slick is found through the new way | Yes. The three pieces of August 2025 were found each time, together 49.5, 48.8 and 48.8 km² instead of 48.9 |
| Wrong images are refused | Yes. Each got a sentence that says what is wrong, and nothing was stored. With a wrong key the file is not even read |
| Changing the satellite is only a setting | Yes. New images came in with the new key, and all old results still answered |
| Someone who does not know the project can connect | Yes. A fresh reviewer with only the guide needed about 5 minutes and no help |
| The live backend has enough memory | Yes, by the measure on my machine: at most 468 MB for the 736 MB image, and 534 MB for the most awkward file I could make |

On the live backend every address answers. Sending answers “not set up on this server” until somebody sets `SATELLITE_KEYS`. The access of the API to the image storage there is set, but only the first image with a real key will prove it.

**The review.** One fresh reviewer read the whole code and tried it with files made to break it. Nothing was critical. I corrected all six important findings, each with a test:

- `power` instead of `amplitude` cannot always be noticed. Such an image looks normal and has wrong finds: the ICEYE image had five instead of one. The answer now shows how bright the sea is in the file, and the guide says what is normal.
- Empty parts that the file does not mark as empty counted as sea.
- Too few or wrong control points put an image in the wrong place without a word. Above 200 m of error it is refused now.
- A correct file with an unusual map could end in a server error.
- A tiny file that unpacks into a very wide image used 1.7 GB of memory.
- A full disk gave wrong answers.

**Decisions I made while building**

| Decision | What it costs if it is wrong |
| --- | --- |
| The area of an image is a simple outline around its data. Holes and dents count as missing sea | An image cut along a dented border shows a smaller judged share than it has |
| A square of 40 m counts as sea if at least half of its pixels are above 0. In `db`, 0 and everything below -100 are empty | Very dark water in images with the noise taken out can show small holes |
| An image of more than 128,000 km² of the watched sea is refused, because it would stop the worker, also for Sentinel-1 | A very large image must be cut into parts |
| A file whose single tiles unpack to over 200 MB is refused | Such a rare file must be written again with a free tool |
| An upload ends after 5 minutes | A slow connection must send a smaller file |
| A misspelled part of the call is refused, not ignored | The sender must correct it |
| A key that is used for two jobs opens only the more powerful one: admin, then reviewer, then satellite | That satellite cannot send until it gets a key of its own |
| One wrong entry in `SATELLITE_KEYS` stops the sending of all satellites | All wait until the setting is corrected. The log says what is wrong |
| A camera image that somebody declares as radar with four layers is not noticed | It gives wrong finds under that satellite's name |

**Small faults I left for later**

- `/health` says that sending is `ready` when a key is set, even if no image storage is connected.
- Scale and offset values that are only in the tags of a GeoTIFF are not read. The guide says so.
- During the update, the old version answered one call with an error, as after step 4. It lasted a few seconds.

## What works right away, and what does not

A radar satellite sends its own radio waves and measures what comes back. Oil makes the sea smooth, so less comes back and the place looks dark. That works at night and through clouds. A camera satellite takes photos in sunlight. Our detector reads only radar.

| What they bring | What happens |
| --- | --- |
| Nothing. They stay with Sentinel-1 | Works as today, also when Europe adds the next Sentinel-1 |
| Another radar satellite, in images at least about 30 km wide | Works after the three steps below. How often the finds are right is unknown until people have judged some, because I tuned the detector on Sentinel-1 only |
| Radar images only a few kilometres wide | Mostly refused. The detector compares each place with 12 km of sea around it |
| Radar in L-band, or without VV | It goes through, but oil is harder to see. The contrast between oil and water is [lowest in L-band](https://marinespecies.org/traits/wiki/Oil_spill_monitoring), and VV is the usual choice for oil |
| A camera satellite | Refused with a clear reason. It needs a second detector, daylight, a clear sky and example photos of real oil from that camera. That is a project of its own |
| Another sea | Refused. The backend knows only the Kazakh waters and the Kuryk to Baku route |

L-band and VV are settings of a radar: the length of its waves, and their direction when they leave and come back.

## Which satellites the governments here have

| Country | Satellites | Kind |
| --- | --- | --- |
| Kazakhstan | KazEOSat-1, KazEOSat-2 and KazSTSat in use, three KazEOSat-MR planned for 2027 | Camera. Radar is [being developed](https://www.gov.kz/org/kazcosmos/activities/5?lang=en), and I found no date for it |
| Azerbaijan | Azersky, [lost in April 2023](https://en.wikipedia.org/wiki/Azersky). Two Azersky-2, planned for [2026 and 2028](https://azertag.az/en/xeber/azerbaijan_to_launch_two_satellites_into_orbit_in_2026_and_2028-2773615). I found no report of a launch | [Camera](https://www.iai.co.il/press/iai-and-the-space-agency-of-the-republic-of-azerbaijan-azercosmos-announce-groundbreaking-agreement-on-azersky-2-program/) |

So for now, extra radar images would come from a company or a partner country, not from their own satellite. It is worth asking them before anyone promises something.

## What a first try showed

I tried the uncertain part in a throwaway test, outside the repository. The Finnish company ICEYE gives away a radar image of the northern Caspian from 4 September 2026.

The approved plan shows a picture here: that ICEYE image after it was put on our map grid.

| Question | Result of the try |
| --- | --- |
| Can the backend use an image from another satellite? | Yes. The file of 736 MB was on our grid in 10 seconds, and the detector ran on it without a change |
| Does it land at the right place? | Yes. The same bright platform near the Kashagan field is within 45 m of its place in three Sentinel-1 images. That is about one pixel |
| Could the sea be judged? | Yes, 89% of 10,535 km². There was one find of 1.2 km². To me it looks like calm water between small islands, not oil |
| Is our known slick still found when it comes in a foreign format? | Yes. I rewrote the image of 16 August 2025 in three ways, with other pixels, another map and other units. The three pieces add up to 49.1, 48.8 and 48.9 km². Today it is 48.9 km² |
| What changes? | Weak finds close to the limits come and go. The three versions had 9, 10 and 12 finds instead of 10 |
| What was refused? | A free image of Baku from the company Capella. It is 5 km wide and shows no sea that we watch |

One image proves that we can read and place another satellite's image. It does not prove that we find oil in it.

## What I need from you

- [ ] Read this plan and tell me if I can start.

Nothing else is needed to build it. There is no new account and no new monthly cost.

If you can, send these questions to the people who will receive the project. The answers do not hold up the building.

1. Is your satellite a radar satellite (SAR) or a camera?
2. If it is radar: which band, and is there VV?
3. How wide is one image, and how large is one pixel?
4. Can you give the images as GeoTIFF, with the calibration number?
5. Can your system call a web address after each new image?
6. Can we get one example image of the Caspian?

## How they connect it

Both ways lead into the same chain.

```text
Sentinel-1      -> the worker fetches it   -> \
                                               same map grid -> detector -> a person answers -> incident
their satellite -> their system sends it   -> /
```

1. **Give the satellite a name and a key.** They write `kazsar-1:their-long-key` into the setting `SATELLITE_KEYS` of the service `api`. The name appears in the results.
2. **Send each new image with one call.** Their system does this after every image:

   ```bash
   curl -X POST -T image.tif -H "X-API-Key: $KEY" \
     "https://<address>/api/v1/images?captured_at=2027-03-01T02:43:00Z&polarisation=VV&values=amplitude&factor=0.00000123"
   ```

3. **Read the answer.** It comes within about a minute: stored, with the image's ID, or refused, with a sentence that says why. The finds then appear in the same list as ours.

| Part of the call | What it means |
| --- | --- |
| `image.tif` | One radar image as GeoTIFF, the usual file for maps. It must say where on Earth it lies |
| `captured_at` | When the satellite took it, in UTC. We need it for the wind at that hour |
| `polarisation` | `VV` or `HH`. A camera image has none |
| `values` | What the numbers in the file are: `db`, `power` or `amplitude` |
| `factor` | The calibration number from the satellite's own data sheet or metadata. Left out, it is 1 |
| `band`, `noise_db` | If wanted: which layer of the file to read, and below which brightness the satellite sees only its own noise |

**To change the satellite**, they add the new name and key and take out the old one. Everything the old one found stays. **To work without Sentinel-1**, they set `SENTINEL_1` to `off` in the service `worker`. Then no Copernicus login is needed.

## Choices I made

Tell me if you want any of them different.

| Choice | Why | What it costs |
| --- | --- | --- |
| Their system sends the images to us. Our backend does not fetch them from their server | I do not know their server, and every space agency has its own language and login. Receiving a file works with all of them, and I can test it completely | Someone on their side writes one small call. When we know their server, fetching can be added as a second way |
| Sentinel-1 stays on beside their satellite | More satellites mean shorter gaps. In December 2026, Sentinel-1 once left the Kuryk to Baku route unseen for 10.5 days | None. It can be switched off |
| Each satellite has its own key, and the name of the key is the name in the results | Nobody can send images under another name, and one key can be taken away alone | A new satellite means changing the setting, and the API restarts for about a minute |
| Same detector and same numbers, except one rule: “this sea is too dark to judge” | Its limit of −26 dB was measured on Sentinel-1. Other radars have another brightness | For others the rule works only if they send `noise_db`. Without it, there can be more false finds in calm water |
| Every image says whether the detector was tested on its satellite, and `/satellites` counts the answers for each | Nobody should take an untested satellite for a proven one | The frontend should show it |
| The image is checked and converted while their system waits | They learn at once if something is wrong | The API takes one image at a time. A second one is told to come back in 30 seconds |
| We keep only our copy with pixels of 40 m | 736 MB become 11 MB | Finer details are gone from our side. They have the original |
| A file may have up to 1 GB | [Railway ends an upload after 5 minutes](https://docs.railway.com/networking/public-networking/specs-and-limits), so 1 GB needs 27 Mbit/s | A slow connection must shrink the image first. The guide gives the command. Pixels finer than 20 m do not help us anyway |

## What changes in the API

Nothing is removed or renamed. The version becomes 3.4.0.

| Address | Change |
| --- | --- |
| `POST /images` | New, needs a satellite key. Takes one image |
| `GET /satellites` | New. For each satellite: how many images, the time of the last one, how many finds are oil, not oil, unsure or waiting, and whether the detector was tested on it |
| `GET /images`, `GET /images/{id}`, `GET /candidates` | `platform` can now be another satellite. New field `detector_tested` |
| `GET /health` | Says whether Sentinel-1 is on, and whether satellite keys are set up |

## How we prove it

The results go into this document, also when they are weak.

| Claim | Test | Pass mark |
| --- | --- | --- |
| Nothing changes for us | All 52 Sentinel-1 images of my test copy are checked again | The same 160 finds as before |
| Another satellite goes through the whole chain | I send the ICEYE image to my test copy with the call from the guide | It is stored, checked, listed under its own name, and a find in it can be answered |
| A real slick is found through the new way | The image of 16 August 2025, sent in three foreign formats | The three pieces every time, together within 5% of 48.9 km² |
| Wrong images are refused | A colour photo, a file without a place, uncalibrated numbers, another sea, a time in the future, a wrong key | Each gets a sentence that says what is wrong, and nothing is stored |
| Changing the satellite is only a setting | On my test copy: Sentinel-1 off, the old key out, a new one in | New images come in, and all old results still answer |
| Someone who does not know the project can connect | A fresh reviewer follows only the guide | They get an image through without asking |
| The live backend has enough memory | The 736 MB image, measured on my machine | Under 700 MB of the 1 GB |

On the live backend I can check only that nobody without a key gets in. The first real image there comes from the people who have the satellite.

## What can still go wrong

- **Their satellite is a camera.** Then this step does not help them, and they stay with Sentinel-1. The first question above settles it.
- **More false finds.** The detector was tuned on Sentinel-1. After about 20 answered finds, `/satellites` shows how it does on theirs. Tuning it for them belongs to step 6.
- **A wrong time in the call.** We cannot see it, and then we use the wind of the wrong hour. Such an image stays until someone removes it by hand.
- **Two satellites see the same slick on the same day.** That makes two finds and two incidents, as with two Sentinel-1 images today.
- **More images mean more finds** for the people who answer.

## Build tasks

This part is for the builder. Each task starts with tests that fail, ends with the whole suite green, and is one or more commits on the branch `connect-a-satellite`. Paths are inside `KazakhAI_ML_Gemini/` unless they start with `docs/`.

**Rules for every task**

- Backend only. No value is ever invented: what nobody sent or measured is `null`.
- Sentinel-1 gives exactly the same results as before. `DETECTOR` stays `dark-patch-3`.
- Files that are sent are untrusted. They are opened only with the GeoTIFF driver, from a temporary folder that is always removed.
- Keys never appear in a log, an answer, the repo or a chat.
- No new library.
- Every refusal is one plain sentence that says what to change.

**What the reviewer of the code should look at first**

1. Someone without a key sends a large file. Expected: 401 before the file is read, and nothing is written. Task 5.
2. A file that is not what it says: a VRT that points to other files, a tiny file with a billion pixels, a file cut off in the middle. Expected: refused, no other file is opened, and memory stays under 700 MB. Tasks 1 and 5.
3. The same image is sent twice, or twice at the same moment. Expected: one image, and both answers name the same ID. Tasks 3 and 5.
4. An image that is rotated on the map, so its corners are empty. Expected: the corners do not count as sea that could not be judged. Task 1.
5. Another satellite passes within 10 minutes of Sentinel-1. Expected: finds of two satellites are never joined into one incident, so no area counts twice. Task 3.

### Task 1: any radar image on our grid

Files: `src/images/received.py`, `tests/test_received.py`.

- `place_on_grid(source: Path, target: Path, *, values: str, factor: float, band: int) -> Placed`, with `Placed(footprint: dict, sea_area_km2: float, valid_share: float)`. It raises `ReceivedError`, whose message is safe to show. On an error no `target` is left.
- To power: `db` is `10 ** (value / 10)`, `power` is `factor * value`, `amplitude` is `factor * value ** 2`.
- No data: NaN, the file's own no-data value or mask, and 0 in `power` and `amplitude` if the file declares none.
- The place comes from the map projection, or from ground control points if there is none. ICEYE's files have only those.
- Read in strips. Blocks of pixels are averaged in power to just under 40 m, then warped once (bilinear) to EPSG:32639 on the 40 m grid of `src/area`. GDAL's cache is 32 MB.
- The footprint is the outline of the pixels with data. `sea_part(footprint)` gives the bounds and the sea. Land and coast become 0 with `sea_mask`.
- The target is like the files of `radar.py`: uint16, `dB = value / 500 - 60`, 0 is no data, deflate, tiled. It has one band.
- Refused: not a GeoTIFF, no place on the map, a colour photo (red, green and blue bands), complex numbers, a band that is not there, pixels over 100 m, more than 2,000,000,000 pixels, less than 25 km² of watched sea, `valid_share` under 0.01, and a median brightness of the sea outside -45 to +5 dB (“The numbers do not look calibrated. Check `values` and `factor`.”).
- Tests, on a made sea with a dark line of known size: each unit gives the same levels within 0.1 dB. A file in degrees, one in EPSG:32640 with 20 m pixels, one with 75 m pixels and one with only control points each keep the line's area within 5% and its middle within 80 m. A file turned by 20° has `valid_share` above 0.98. Each refusal has a test with its sentence. A made image of 20,000 by 18,000 pixels stays under 700 MB.

### Task 2: one rule per satellite

Files: `src/detection/detector.py`, `src/detection/check.py`, `tests/test_detector.py`, `tests/test_check.py`.

- `find_patches(..., calm_db: Optional[float] = CALM_DB)`. With `None`, only the share of normal sea decides about calm water.
- `tested_on(platform: str) -> bool` is true for names that start with `sentinel-1`.
- `check_image` passes `CALM_DB` for those, and the image's `noise_db` for all others.
- Tests: with the default every old test passes unchanged. A sea at -30 dB is calm water for Sentinel-1. For another satellite it is judged without `noise_db`, and left out with `noise_db=-28`.

### Task 3: storing

Files: `src/storage/migrations/004_satellites.sql`, `src/storage/db.py`, `src/review.py`, `tests/test_storage.py`, `tests/test_review.py`.

- `images` gets `noise_db` and `original_sha256`, both `null` for Sentinel-1. `worker_status` gets `sentinel_1 BOOLEAN NOT NULL DEFAULT TRUE`.
- `add_received(row: dict, saved: SavedFile, now: datetime) -> bool` stores the image as `stored` together with its waiting check, in one transaction. False if the ID is there already.
- The ID is `{name}_{YYYYMMDDTHHMMSS}_{12 hex}`. The last part is the SHA-256 of the file's own SHA-256 and all parameters of the call, so a corrected call makes a new image. `published_at` is the time we received it.
- `satellites() -> list[dict]`: one row per `platform`.
- `candidates_of_pass` and the joining in `src/review.py` also ask for the same `platform`. Another satellite answers 409.
- Tests: two threads store the same image and one row is left. A database of version 3.3.0 with finds and incidents is brought up to date and keeps them.

### Task 4: satellite keys

Files: `api/auth.py`, `tests/test_satellite_key.py`, `tests/test_reviewer_key.py`.

- `SATELLITE_KEYS` follows the rules of `REVIEWER_KEYS`, with one shared function for both. In addition, a name may not start with `sentinel-1`, and no key may be in two settings.
- `require_satellite(...) -> str` returns the name. No setting or a wrong one answers 503, a missing or wrong key 401.
- Tests: a satellite key opens neither reviewing nor `/admin`, and theirs do not open sending. Each wrong setting closes only its own door, and no part of a key is in the log or the answer.

### Task 5: the API

Files: `api/app.py`, `tests/test_sending_api.py`, `tests/test_images_api.py`, `tests/test_routes.py`.

- `POST /api/v1/images` takes the file as the plain body. The key, the parameters and the announced size are checked before the body is read. Bytes are counted while they arrive, and more than 1 GB answers 413.
- `polarisation` is `VV` or `HH`, and is written into the stored file. Anything else is refused with a sentence about camera images.
- `captured_at` needs a time zone, and lies between 1 April 2021, when the wind archive begins, and five minutes from now.
- One image at a time. A second call answers 503 with `Retry-After: 30`. The conversion runs in a thread, so other addresses keep answering.
- 201 for a new image, 200 for a known one, 422 with the sentence of `ReceivedError`, 503 if there is no storage.
- `GET /api/v1/satellites`, `detector_tested` and the two fields of `/health` as in “What changes in the API”. A satellite with a key and no image yet is listed with 0 images.
- `/docs` can send a file with the button **Authorize**.
- Tests: each line above. After every refusal the bucket, the table and the temporary folder are empty.

### Task 6: Sentinel-1 on or off

Files: `src/worker.py`, `tests/test_worker.py`.

- `SENTINEL_1` is `on` or `off`, and `on` when it is not set. Any other text counts as `on` and is reported.
- `off`: no search, no download, no login needed. Checks, weather and risk go on. The command for a past period says that Sentinel-1 is off, and still checks what is stored.
- Tests: with `off` and no Copernicus login a received image is checked, and `last_error` stays empty.

### Task 7: real run

- Every row of “How we prove it” except the reader of the guide, on the test copy.
- Look at every find of the ICEYE image, and write down what it looks like.

### Task 8: guides and going live

Files: `docs/connect-a-satellite.md`, `frontend_integ.md`, `README.md`, `docs/deploy-railway.md`, `KazakhAI_ML_Gemini/README.md`, the design document.

- `docs/connect-a-satellite.md` is written for people who have never seen the project: the three steps, the call, a short Python example, how to find `values` and `factor` with ICEYE as the worked example, how to shrink a file, each refusal and its cure, how to change the satellite, and what a camera satellite would need.
- The hosting guide gives the service `api` access to the bucket, and explains `SATELLITE_KEYS` and `SENTINEL_1`.
- One review of the whole branch by a fresh reviewer, who also connects a satellite from the guide alone. One round of fixes, then the pull request.
- Before the merge, the service `api` on Railway gets access to the bucket through references, without anyone typing a password. After the merge: every address once, 503 for sending without `SATELLITE_KEYS`, and the memory of both services.
