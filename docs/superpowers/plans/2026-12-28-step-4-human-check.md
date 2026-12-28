# Build plan, step 4: a person decides

Dec 28, 2026

After this step a person looks at each find and answers oil, not oil or unsure. Only “oil” becomes an incident, so `/incidents` gets its first real entries. This plan carries out step 4 of the approved [Caspian backend design](../specs/2026-12-28-caspian-backend-design.md).

## Result

Built on 28 December 2026, version 3.3.0. All tasks are done, and all 481 tests pass.

| Claim | Result |
| --- | --- |
| The whole chain works on a real spill | Yes, on my test copy. The three pieces of 16 August 2025 (28, 18 and 3 km²) became one incident of 49 km² with its image ID. After the correction it was `withdrawn`, and every address agreed |
| Nothing becomes oil without a person | Yes. Without a key and with a wrong one the answer is 401, and nothing is stored |
| Old finds get their pictures | Yes. All 160 finds in my 52 test images stayed exactly the same and got a picture |
| Two people see the same thing in the pictures | Open. It needs the two reviewers. Step 8 of the [hosting guide](../../deploy-railway.md) says how |
| We know how often the detector is wrong | Open until 27 January 2027 |

**The pictures.** I looked at all 160 once. Grey, size and outline can be read in each. 11 of them lie at the edge of their radar image, so sea fills less than 40% of the picture. “Unsure” is the honest answer there.

**As a reviewer would do it.** I followed the hosting guide in a real browser on the test copy: open `/docs`, press Authorize, paste a key, answer “oil”. The incident was there at once.

**The review.** One fresh reviewer read the whole code, and tried it with 480 answers from 8 people at once while images were checked again. There was no error in the code. It found mistakes in the instructions, and all of them are corrected:

- The docs page did not say how to take a find out of a wrong incident.
- A second reviewer who follows the guide would never see a find that the first one had answered, so the comparison of two people could not work. Now there is a procedure for it.
- The example keys in the guide were long enough to work. Pasted as printed, they would have opened reviewing with keys that everybody can read.

**Decisions I made while building**

| Decision | What it costs if it is wrong |
| --- | --- |
| A find can be taken out into an incident of its own by naming `SLICK-<day of the image>-<patch_id>` | None seen. Without it, a wrong join could not be undone |
| A withdrawn incident keeps its last size and place | Someone could read them as valid. The status says that they are not |
| An incident without a priority counts as 0 in the filters `min_priority` and `max_priority` | `max_priority=20` also shows it. Leaving it out could hide a confirmed slick |
| `total_active_incidents` counts only `active` ones, not `past` ones | None seen |
| An answer with an unknown field is refused | A frontend must not send extra fields |
| A key may hold only English letters, digits and signs, without spaces and commas | A key with other letters must be made again |

**Small faults I left for later.** None of them loses an answer.

- For a few seconds during an update that changes tables, the old version can answer 500 to its first calls.
- Drawing gets slow if one image has very many finds: 12 seconds for 60. The most in my test images was 18.
- A broken character in the wrong field, or a NUL character in an address, answers 500 instead of 422 or 404.
- For step 5: an answer writes the whole incident again, so numbers that are calculated later must be calculated again after it.
- For step 6: when a new detector looks at an old image, it can find an answered slick a second time.

## What you will be able to do

- Open a list of the finds that wait for an answer, newest first.
- Open a picture of each find in the browser: the radar image alone, and beside it the same image with the outline.
- Answer with your own key. An incident appears at once, with the radar image it comes from, who confirmed it and when.
- Change an answer later. Every answer is kept with its name and time.

## What a first try showed

The uncertain part was the picture: can a person judge from it? I drew seven real finds in a throwaway test, outside the repository. In these three, the difference is easy to see.

The approved plan shows a picture here: three finds as a reviewer would see them. The first are dark lines that start at platforms near Baku, on 28 December 2026. The second is a wind shadow with waves in it, near the ice in the north. The third is a stripe of radio interference on 18 September 2026.

| Question | Result of the try |
| --- | --- |
| Can calm water, waves and interference be told apart from a slick? | Yes in these seven, after one change: the grey now follows the sea around the find. With the fixed grey of step 3 the second picture was almost white |
| Is 40 km around the find enough? | Yes for six of them. The third is 79 km long, so the picture grows with the find, up to 120 km |
| How large is a picture? | 90 to 210 KB |
| How long does it take? | Under 2 seconds |

## What I need from you

- [ ] Read this plan and tell me if I can start.

I need two more things only when it goes live, and I will send the exact steps then:

- Two people who answer, and a short work name for each, such as `reviewer-1`. The name is public in the incident, so it should not be a real name unless they want that.
- One new setting on Railway with a key for each of them. You type it there yourself, never in the chat.

There is no new account and no new monthly cost.

## How a review works

1. **The worker draws the picture** when it looks through an image, and stores it together with the find. A find without a picture cannot exist.
2. **The reviewer answers** oil, not oil or unsure, with a note if they want.
3. **Oil** makes an incident at once. Its ID holds the day of the image and the number of the find, for example `SLICK-20261228-559`.
4. **One slick in several pieces** becomes one incident. The reviewer names the incident that the next piece belongs to, and the sizes are added. This works only for pieces that the satellite saw in the same pass, within 10 minutes.
5. **Not oil** takes the find off the list. It is kept, because step 6 learns from it.
6. **Unsure** puts it on a list of its own, for the other reviewer.
7. **A new answer replaces the old one.** If no piece of an incident is oil any more, the incident is `withdrawn`. It leaves the list, but its address still works and says so.

## Choices I made

Tell me if you want any of them different.

| Choice | Why | What it costs |
| --- | --- | --- |
| The answer of one person is enough | With two reviewers, waiting for both would often mean waiting for days | A mistake is public until someone corrects it. The other way is that both must say “oil” |
| Each reviewer has a key of their own, all in one setting called `REVIEWER_KEYS` | We know who answered, and we can take one key away without changing the other | A new reviewer means changing the setting, and the API restarts for about a minute. When the government names more people, a real login is better |
| Notes and the full history of answers can be read only with a key | A note may name a ship or a company before anything is proven | None |
| Finds and pictures can be read without a key, like everything since step 3 | The review screen stays simple, and a picture opens from a link | Anyone who knows the address can see unconfirmed finds |
| Pictures are kept in the database, not in the bucket with the radar images | A find and its picture are saved together or not at all, and the API needs no access to the bucket | About 50 MB a month at 300 finds. [Railway allows](https://docs.railway.com/volumes/reference#size-limits) 0.5 GB on the trial and more on the paid plans |
| An incident is `active` for 72 hours after its image, then `past` | The forecast of step 5 ends after 72 hours. Later, only a new image can tell | `past` does not mean that the oil is gone. The guide says so |
| What we did not measure stays empty (`null`): toxicity, priority, distance to the coast, dollars | Step 5 fills the ones we can really calculate | The frontend must show an incident without these numbers |

## What changes in the API

Nothing is removed or renamed. The version becomes 3.3.0.

| Address | Change |
| --- | --- |
| `GET /candidates` | New. The finds that wait for an answer. `?state=` also shows `oil`, `not_oil`, `unsure` or `all`, and `from`, `to` and `limit` work as in `/images` |
| `GET /candidates/{id}` | New. One find with its outline, its state, and other finds of the same pass within 50 km |
| `GET /candidates/{id}/image` | New. The picture as a PNG |
| `POST /candidates/{id}/review` | New, needs a reviewer key. Takes `answer`, and if wanted `note` and `incident_id` |
| `GET /candidates/{id}/reviews` | New, needs a reviewer key. All answers with name, time and note |
| `GET /incidents`, `GET /incidents/{id}` | Confirmed slicks. New fields `image_id`, `confirmed_by` and `confirmed_at`. `detected_at` is the time of the radar image. The single address also lists the pieces with their outlines |
| `GET /images/{id}` | Each possible slick also has `state` and `incident_id` |
| `GET /stats`, `GET /health` | How many finds wait and how old the oldest is, how many are oil, not oil and unsure, how often two reviewers agree, and whether the reviewer keys are set up |

Until the frontend team has a review screen, reviewers use the page `/docs` of the backend. There they press **Authorize**, paste their key and answer.

## How we prove it

The results go into this document, also when they are weak.

| Claim | Test | Pass mark |
| --- | --- | --- |
| The whole chain works on a real spill | On my test copy, a test reviewer confirms the three pieces of the slick of 16 August 2025, joins them, and then corrects the answer | One incident of 49 km² with its image ID. After the correction it is `withdrawn`, and every address agrees |
| Nothing becomes oil without a person | Tests, and a call on the live backend without a key and with a wrong one | It answers 401, and nothing is stored |
| Two people see the same thing in the pictures | Both reviewers answer the first 20 finds on the live backend without talking about them. I expect 5 to 10 minutes for each | The backend counts how often they agree, and we publish it |
| We know how often the detector is wrong | The answers themselves, until 27 January 2027 | Oil, not oil and unsure per image, counted by the backend. This replaces my count by hand |
| The live backend still has enough memory | Read the worker’s memory after the merge | Under 900 MB of the 1 GB |

From the count in step 3, expect about 10 finds a day, most of them not oil.

## Build tasks

This part is for the builder. Each task starts with tests that fail, ends with the whole suite green, and is one or more commits on the branch `human-check`. All paths are inside `KazakhAI_ML_Gemini/`.

**Rules for every task**

- Backend only. No value is ever invented: what nobody measured is `null`.
- Only a stored answer “oil” makes an incident. Nothing else in the code may insert one.
- The words “oil” and “clean” are not used for a find without an answer.
- Keys never appear in a log, an answer, the repo or a chat.
- No new library. One check stays under 600 MB on the largest image.
- Old answers are never changed or deleted.

**What the reviewer of the code should look at first**

1. Two people answer the same find in the same second. Expected: both answers are kept, the later one counts, and there is one incident at most. Task 3.
2. The image is looked through again while someone has the find open. Expected: 404 with a sentence that says why. An answered find is never deleted. Tasks 2 and 5.
3. A double click sends the same answer twice. Expected: still one incident with the same size. Task 3.
4. The setting is pasted with spaces, an empty part, a key that is too short, or one name twice. Expected: spaces are forgiven. Anything else closes reviewing with a plain reason in the log, without the key, and the rest of the API works. Task 4.
5. A frontend built for 3.2.0 meets the first incident with many `null` fields. Expected: every old address and filter still answers. Task 5.

### Task 1: the picture

Files: `src/detection/picture.py`, `src/detection/check.py`, `tools/draw_check.py`, `tests/test_picture.py`, `tests/test_check.py`.

- `draw(file: rasterio.DatasetReader, outline: dict, others: list[dict]) -> bytes`, a PNG. Outlines are GeoJSON in longitude and latitude.
- The window is a square around the middle of the outline’s box. Its side is 1.3 times the longer side of the box, at least 40 km and at most 120 km. Only this window is read.
- Points are averaged in power to 80 m, or coarser so that a side has at most 600 points, then smoothed 3 by 3. Grey runs from 8 dB darker to 5 dB brighter than the median of the sea in the window. No data is one flat dark grey.
- Left half plain. Right half with this outline in red and the image’s other outlines in blue. A yellow bar of 10 km at the bottom left of both.
- `PossibleSlick` gets `picture: bytes`. `check_image` keeps its temporary copy open until the pictures are drawn. An error there is an error of the check, and is retried like one.
- `tools/draw_check.py` uses `draw` for its pictures of single finds.
- Tests, on the made sea of `test_check.py`: red points lie only in the right half and around the line. A line of 90 km fits into the picture. A find at the edge of the image is drawn. The same sea 6 dB brighter gives the same picture within 2 grey levels. A picture stays under 400 KB. The memory test of the largest image includes drawing.

### Task 2: storing answers and pictures

Files: `src/storage/migrations/003_reviews.sql`, `src/storage/db.py`, `tests/test_reviews_storage.py`, `tests/test_checks_storage.py`.

- `patch_pictures`: `patch_id` (key, deleted with its patch), `png BYTEA NOT NULL`.
- `reviews`: `review_id`, `patch_id`, `reviewer`, `answer` (oil, not\_oil, unsure), `note`, `incident_id`, `reviewed_at`. `incident_id` is set exactly when the answer is oil. A patch with a review cannot be deleted.
- `incidents` gets `image_id`, `confirmed_by`, `confirmed_at`. Its stored `status` is `confirmed` or `withdrawn`.
- `check_done` stores the pictures in the same transaction, and replaces only patches without an answer.
- `recover_stuck` puts an image back in the queue when one of its unanswered patches has no picture. So the images from before this step, and those of an old worker during the switch, get their pictures without a new download.
- Reading: `candidates(state, start, end, limit)`, `candidate(patch_id)`, `picture_of(patch_id)`, `reviews_of(patch_id)`. The state of a patch comes from its latest review, `waiting` without one. Only patches with a picture are candidates. `patches_of` also returns `state` and `incident_id`. `all_incidents`, `incident_by_id` and `stats` leave out `withdrawn` where the table above says so, and answer `active` or `past` by the age of `detected_at`. `stats` gets `candidates_waiting`, `candidates_oil`, `candidates_not_oil`, `candidates_unsure`, `answered_by_two` and `two_agree`. The last two compare the latest answer of each name.
- Tests: an old database with patches gets its pictures after one check, and is not queued again. A second check keeps the answered patch and replaces the others. The order is newest image first, then the highest score. An incident of 71 hours is `active` and one of 73 hours is `past`.

### Task 3: the rules of an answer

Files: `src/review.py`, `tests/test_review.py`.

- `review(db, patch_id, reviewer, answer, note, incident_id, now) -> dict` with the find and the incident. It raises `ReviewError`, with `status` 404, 409 or 422 and a sentence that is safe to show.
- One transaction with a new lock `LOCK_REVIEW`: store the answer, then `_rebuild(incident_id)` for the incident it belongs to now and the one it belonged to before. `_rebuild` writes the incident from its patches whose latest answer is oil.
- Fields: `incident_id` is `SLICK-{YYYYMMDD}-{patch_id}` of the first piece. `size_km2` is the sum. Position, `image_id` and `detected_at` come from the largest piece. `location_name` is the position as text, `40.56 N, 50.33 E`. `pollution_type` is `oil_hydrocarbon`. `confirmed_by` and `confirmed_at` come from the latest answer “oil”. Every other field is `null`.
- “Oil” without `incident_id` uses the incident the find belonged to last, or a new one.
- Refused: an unknown find or incident (404), a piece of another pass (409), `incident_id` with another answer than oil, a note over 1,000 characters or with control characters other than line breaks (422).
- Tests: each rule above. Two joined pieces of 28 and 16 km² give 44 km². Not oil for the only piece withdraws the incident, and oil again brings back the same ID. A piece moves from one incident to another. Two threads that answer the same find at once leave one incident. The same answer twice changes no size.

### Task 4: reviewer keys

Files: `api/auth.py`, `tests/test_reviewer_key.py`.

- `REVIEWER_KEYS` is `name:key,name:key`. A name has 1 to 30 letters, digits, `-` or `_`. A key has at least 20 characters. Names and keys are different from each other, and no key equals `ADMIN_API_KEY`.
- `require_reviewer(...) -> str` returns the name. The header is `X-API-Key`, declared as a security scheme so that `/docs` shows **Authorize**. No setting or a wrong one answers 503, a missing or wrong key 401. Every key is compared with `secrets.compare_digest`.
- Tests: the right name for each key. The admin key does not open reviewing, and a reviewer key does not open `/admin`. Each wrong setting closes reviewing, and neither the log nor the answer contains any part of a key.

### Task 5: the API

Files: `api/app.py`, `tests/test_candidates_api.py`, `tests/test_incidents_api.py`, `tests/test_images_api.py`, `tests/test_honest_answers.py`.

- The changes of the table in “What changes in the API”. `{id}` is the `patch_id` of `/images/{id}`, a whole number from 1 to 2^63-1. `/health` gets `reviewing` with `status` (`ready` or `not_set_up`), `waiting` and `oldest_waiting_at`. The picture is sent with `Cache-Control: public, max-age=31536000, immutable`, because a number is never used again.
- `/incidents` shows `withdrawn` only with `?status=withdrawn`. `/incidents/{id}` always answers.
- Tests: a review through the API makes the incident appear in `/incidents`, `/incidents/{id}`, `/images/{id}`, `/candidates` and `/stats` at once. Every old address answers with one incident stored, with all filters. `/oil-gas/risk` and `/timeline` stay empty, because there is no forecast yet. An unknown or replaced find is 404. Without a key nothing is stored.

### Task 6: real run

- The images of August 2025 on the test copy: the first row of “How we prove it”.
- Look at the picture of every find of the 52 images from step 3 once, and write down any that cannot be judged because of the picture itself.

### Task 7: guides and going live

Files: `frontend_integ.md`, `README.md`, `docs/deploy-railway.md`, `KazakhAI_ML_Gemini/README.md`, the design document.

- The frontend guide gets the review screen’s calls in order, and one rule: the reviewer types the key into the screen, and it is never part of the frontend’s code.
- The hosting guide gets `REVIEWER_KEYS` and how to make a key.
- One review of the whole branch by a fresh reviewer, one round of fixes, then the pull request.
- After the merge: read the log on Railway, check that every find has its picture, and call every address once. Then the project owner sets `REVIEWER_KEYS`, and the first two real answers are read back together.

## What can still go wrong

- **A person can be wrong too.** Radar shows a smooth sea and not oil itself. “Confirmed” means that a trained eye judged the image. It is not a sample from the water, and the guide asks the frontend to say so.
- **A reviewer sees only what the detector marked.** Thin oil, small slicks and oil near the shore are still missed, and nobody can add a slick by hand in this step.
- **Nobody answers.** Then the list grows and `/incidents` stays empty. `/health` shows how many finds wait and since when.
- **A key gets into the wrong hands.** You take it out of the setting. The history shows what was done with it, and a new answer corrects each one.
- **The same slick two days later is a new incident.** Following one slick over several days is not part of this step.
