# Build plan: the AI that finds pollution and names its type

Dec 29, 2026

After this step, the backend finds pollution with trained AI and says what it most likely is: oil, algae or muddy water. It uses four kinds of satellite data together: radar, colour photos, chlorophyll and heat. A person still confirms each find. The forecast and the criticality come right after this step.

It is step 6 of the approved [Caspian backend design](../specs/2026-12-28-caspian-backend-design.md), moved before step 5, and made larger: the design had only oil, now the type is part of it.

## Result

Built and live since 29 December 2026 as version 3.5.0 ([pull request 7](https://github.com/GasimovDev/Caspain/pull/7)). The backend now names the likely type of each find: oil, algae or muddy water. Radar finds dark places, photos find algae, and the daily maps find algae and mud. Three pass marks were missed, so two things are less than hoped: photos do not report oil, and the radar network does not replace the rules.

| Claim | Pass mark | Result | Passed? |
| --- | --- | --- | --- |
| The radar AI is better than the rules | More oil, no more false finds | On 511 public images: 93% of the oil against 88% for the rules. Look-alikes taken for oil: 4% against 13% | Yes |
| It still finds the known spill | All pieces that the rules find | The network alone sees one of the four pieces | **No**, the rules stay |
| It makes fewer mistakes in our sea | Fewer wrong finds than today, and the 6 likely ones stay | On the 24 images of April, July and October: 74 finds against 69, with 4 of the 6 likely ones | **No**, the rules stay |
| The photo AI knows the types | F1 of 0.85 for oil, 0.90 for algae and mud | Oil 0.94, algae 0.96, mud 0.98 | Yes |
| The types are right in the Caspian | 8 of 10 types | 38 of 39 windows of days it never saw. None of them had algae | Yes, without algae |
| Oil in photos is really oil | 7 of 10 finds | Of 9 finds in whole photos, 2 are clearly oil and at least 5 are wrong | **No**, photos do not report oil |
| Algae and mud finds are real | 16 of 20 | 23 of 26 finds from the maps show it on a photo of the same day | Yes |
| The live backend can carry it | Under 800 MB | At most 742 MB for the largest radar image, 669 MB for a clear photo. The photo also passed with the memory limit of the server | Yes |

**What the radar network does now.** The rules find the dark places, as before. The network then looks at each find and says whether it takes it for oil too. This is an addition to the plan, because the network is too good on public images to throw away and not good enough here to decide.

- On public images it agrees with 99% of the right finds of the rules and with 21% of the wrong ones.
- In the Caspian it agrees with all 6 likely finds, and with 24 of the other 63.
- Of the four pieces of the spill of August 2025 it agrees with only one. So “no” proves nothing, and the backend says that in its reasons. The opinion hides no find and does not make “likely oil” any surer.

**What did not go as planned**

- **Good marks on public images were not enough.** The first photo network took thin clouds, contrails, ice and dry seabed for oil. The first radar network did the same with calm bays and wind shade. So both learned again, from ordinary images of the Caspian without oil: 695 pieces of photos and 1,213 of radar.
- **The second radar network learned a shortcut.** All images that we had processed ourselves were without oil, so it said “no oil” for all of ours. It still passed the public exam. In a third training, half of these pieces got a real slick from a public image. This means that the public exam was looked at twice.
- **On calm days in sun glare, Oil Rocks is full of natural films.** On 3 July 2026 the photo network took 55 to 132 km² of them for oil. More labelled photos of the Caspian could solve it.
- **The first rules for algae on the maps were wrong.** None of 9 finds was real. The new rules were tested on the year 2024, which nobody had looked at.
- **Photos see plants on the bottom of the shallow north as algae.** So photos report algae only where the water is normally clear. In the north only the maps do.
- **Few people have checked our outlines.** One person looked at the six with oil, and all six were right. The other 94, and the counts above, are my own reading.

**The review.** One fresh reviewer read the whole code and tried to break it, before the last training. Nothing was critical. Five of the six important findings are corrected, each with a test. The sixth stays: Oil Rocks is in the training and in the test, on different days, because films were found nowhere else. The second opinion was added after the review.

- A find that touched two incidents joined only one of them.
- A bloom that a person had judged came back as a new question after a small growth. Now it is asked again after a week, or at twice the size.
- Places where the photo network was not sure still counted as proof for a type.
- Muddy water on a photo could turn a radar find from oil into mud. But mud does not make the sea smooth.
- Maps said “clouds” where in truth nobody knows yet what is normal.

**Decisions I made while building**

| Decision | What it costs if it is wrong |
| --- | --- |
| The radar network gives a second opinion, as described above | A reviewer gives it too much weight |
| Mud comes only from the daily maps, and only where the sea is normally clear | A plume under 50 km², or one in the shallow north, is not reported |
| Mud on the photo and algae on the map count as algae, with medium confidence | Some muddy places are called algae |
| An incident of algae or mud stays active for 7 days, one of oil for 72 hours | A bloom that has ended is shown for up to a week |
| If the radar network fails, only its opinion is missing | None that I know |
| Each kind of incident has its own numbers: `SLICK-`, `ALGAE-`, `MUD-` | The frontend must not expect only `SLICK-` |

**Known small faults, left for later**

- If the archive of the photos is away for more than 31 hours, photos of that time are lost. If the worker is away for more than 3 days, `/health` does not list the photos it missed.
- The search for new photos has no overall time limit.
- `--from`, which fetches older images by hand, ends without an error if only the search for photos failed.

How the networks were made, and what each may do, is in [`training/README.md`](../../../training/README.md).

## What works today, and what will be new

| | Today | After this step |
| --- | --- | --- |
| Who finds it | Fixed rules that look for dark patches on radar | Trained AI. For radar, it takes over only if it beats the rules on the same images |
| What it says | “Possible oil” for everything | “Likely oil”, “likely algae”, “likely muddy water” or “type unknown”, how sure it is, and why |
| What it looks at | Radar only | Radar, colour photos, daily chlorophyll and mud maps, water temperature |
| What a person answers | Oil, not oil, unsure | Also: algae, muddy water |

There was no trained AI in the hackathon version. Its types came from rules written by hand, and its accuracy of 91% was a formula and not a measurement. So the training starts now.

## Which data shows what

| Satellite data | How often | Shows well | Does not show |
| --- | --- | --- | --- |
| Radar (Sentinel-1) | Every few days, also at night and through clouds | Oil, because it makes the sea smooth and dark | Which film it is. Algae and calm water can look the same |
| Colour photos (Sentinel-2), pixels of 10 to 20 m | Every 2 to 5 days, daylight and clear sky only | Muddy water, floating algae, ships. In summer also oil, when the sun shines off the water | Anything under clouds |
| Chlorophyll and mud maps (Sentinel-3), pixels of 300 m | Every day, clear sky only | Algae blooms and mud plumes over the whole sea | Oil |
| Heat (Sentinel-3), pixels of 1 km | Every day, clear sky only | Water temperature. It helps with algae, which bloom in warm, calm water | Oil, because the pixels are too large |

So chlorophyll helps to name the type: it tells algae from the rest, and mud is measured too. Oil has to come from radar and photos.

## The five types from the hackathon

| Type | Can satellites tell it? | What the backend will say |
| --- | --- | --- |
| Oil | Yes | “Likely oil” |
| Algal bloom | Yes | “Likely algae” |
| River sediment | Yes | “Likely muddy water” |
| Industrial runoff | No. From above it is only coloured water | “Likely muddy water”. A note about a nearby factory outlet needs a checked list of outlets, which we do not have |
| Contaminated dry seabed | No. A satellite sees that the seabed is dry, not what is in it | Nothing. It needs soil samples |

I would rather leave the last two out than show guesses to the government.

## What a first try showed

I tried it today, outside the repository, with free public images that experts have already labelled.

**Colour photos.** I trained a first small model on 1,433 labelled images and tested it on 728 images from other places. The score F1 goes from 0 to 1 and counts both missed and wrong pixels.

| Type | F1 on places it never saw |
| --- | --- |
| Muddy water | 0.98 |
| Algae | 0.95 |
| Clean water | 0.93 |
| Ships and platforms | 0.93 |
| Oil | 0.84 |
| Floating things, such as litter and foam | 0.83 |

Then I ran the same model on real images of the Caspian:

The approved plan shows a picture here: four real camera images of the Caspian, and below each what the first model says.

- **It got right:** the muddy water in the north, and most platforms and bridges of Oil Rocks on all three days.
- **It got wrong:** oil. On 13 July and 3 June it calls about 60% of the picture oil, also where there is only sun glare. On 10 June it misses the films. It also called a shallow, clear place muddy, although the mud map shows little mud there. That is why the type will come from several kinds of data.
- **We learned something useful:** on seven clear days from June to August 2026, shiny films lie around Oil Rocks and stream away from it. Nobody has confirmed that they are oil. But [a published study](https://mdpi-res.com/d_attachment/remotesensing/remotesensing-08-00875/article_deploy/remotesensing-08-00875.pdf) found oil there in nearly every radar image taken in moderate wind, and says photos in sun glare can show oil even better than radar.

So public images teach the AI most of the work, but not the Caspian. It must also learn from our own sea.

**Radar.** On 321 labelled public images, I compared today's rules with a small network that trained for only 3 minutes on about 200 images.

| On images from places the network never saw | Today's rules | Small network |
| --- | --- | --- |
| Oil images where it found the slick (at least a tenth of it) | 74% | 70% |
| Images with something that only looks like oil, where it was fooled | 15% | 32% |
| Images of plain sea with a false find | 2% | 2% |

So the rules win for now. The network has learned what oil looks like, but not yet what only looks like oil. The full set has 2,570 images, 12 times as many as it learned from.

**Chlorophyll, mud and heat.** All three arrive through the Copernicus login we already have. One day of the whole Caspian took seconds. On 12 September 2026 the water was about 21 °C in the north and 22 °C in the south. Next to clouds the chlorophyll map shows false high values, so those places must be left out.

## How the AI learns

1. **Public images first.** [MADOS](https://zenodo.org/records/10664073) has 2,803 colour images. Two radar sets have [1,200 images with oil](https://zenodo.org/records/8346860) and [1,370 without](https://zenodo.org/records/8253899), half of those with dark places that only look like oil. All may be used freely if we name the authors.
2. **Then the Caspian.** I prepare about 100 pictures from different places and days: Oil Rocks, Kashagan, the Ural and Volga mouths, the Kuryk to Baku route. I draw the outlines and suggest a type. Two of your people say if it is right.
3. **Then the exam.** The AI is tested only on places and days it never saw while learning. Otherwise it could learn a place by heart and look better than it is.

The AI is two small neural networks, one for radar and one for photos. A neural network is a program that finds its own rules from examples. For the chlorophyll and mud maps no AI is needed: they are measurements, and the backend compares each place with what is normal there in that month.

## What I need from you

- [x] Read this plan and tell me if I can start. Approved on 29 December 2026, with Oil Rocks added.
- [ ] Two people for one to two hours each, when I send the 100 Caspian pictures. They answer “right”, “wrong” or “can't tell” in a table. Knowing the Caspian helps, but they need no technical knowledge.

The second point does not hold up the start. Without it, I use my own reading of the pictures, and every result says “not checked by a person”.

There is no new account and no graphics card to rent. The networks are small enough to train on my machine. The design said otherwise, but the try showed it.

## Choices I made

Tell me if you want any of them different.

| Choice | Why | What it costs |
| --- | --- | --- |
| Two networks and measured maps, not one big AI for everything | The satellites never look at the same moment. Each part can be tested alone, and works when another has clouds | Two trainings |
| The radar network replaces the rules only if it wins | The rules are proven on the spill of August 2025 | If it loses, radar stays with the rules, and I tell you the numbers |
| Every type is “likely”, and a person confirms it | On the Caspian, the first model was wrong about oil. The government must not get a guess as a fact | People have more to answer |
| When the data does not agree, it says “type unknown” | A wrong type is worse than none | Some finds stay without a type |
| Oil Rocks is watched from now on, with 15 km of sea around it | You chose it when you approved this plan. It lay about 15 km outside the area, in Azerbaijan's waters | More finds for people to judge |
| Algae and mud only when far above normal for the place and month | The north is always green and muddy. A fixed limit would report it every day | It needs the maps of the past two years, once |

**Running costs.** The maps need about 220 units a month, and the radar about 6,300, of the 30,000 that Copernicus gives for free (the plan first said 10,000). The history needs about 260 units, once. Colour photos are free. The networks need about 10 seconds for a radar image and 1 minute for a photo of 100 by 100 km, measured on my machine.

## What changes in the API

Nothing is removed or renamed. The version becomes 3.5.0.

| Address | Change |
| --- | --- |
| `GET /candidates`, `GET /candidates/{id}` | New: `likely_type`, `type_confidence` (`high`, `medium` or `low`), `type_reasons` in plain sentences, and `source` (`radar`, `photo` or `map`) |
| `POST /candidates/{id}/review` | Two new answers: `algae` and `muddy_water` |
| `GET /incidents` | `pollution_type` can now also be `algal_bloom` and `river_sediment`, the names the frontend already knows |
| `GET /health` | Says which AI version runs, and when each kind of data last came in |

## How we prove it

The results go into this document, also when they are weak.

| Claim | Test | Pass mark |
| --- | --- | --- |
| The radar AI is better than the rules | Public radar images from places it never saw | More oil found, with no more false finds than the rules. Otherwise the rules stay |
| It still finds the known spill | The images of 16 and 17 August 2025 | All pieces that the rules find |
| It makes fewer mistakes in our sea | The 32 Caspian images I counted by hand in step 3 | Fewer than the 2.6 wrong finds per image of today, and it keeps the 6 likely ones |
| The photo AI knows the types | Public photos from places it never saw | F1 of at least 0.85 for oil, and 0.90 for algae and muddy water |
| The types are right in the Caspian | Pictures checked by your people, from days and places it never saw | At least 8 of 10 types right. Oil in photos goes live only if 7 of 10 are really oil |
| Algae and mud finds are real | 20 finds from the maps of 2025 and 2026, compared with a photo of the same day | At least 16 of 20 show it |
| The live backend can carry it | Memory of the worker with the largest images | Under 800 MB of the 1 GB |

## What can still go wrong

- **Oil in photos stays unreliable.** Sun glare is hard. Then photos name only algae and mud, and radar finds the oil.
- **The radar AI does not beat the rules.** Then we keep the rules, and use the answers of your people to train it again later.
- **Too few Caspian examples.** 100 pictures are a start. Every answer in the review adds one more.
- **Clouds.** In winter, photos and maps can be blind for a week or more. On 29 December 2026 almost nothing of the sea could be seen. Radar still works then.
- **More finds for people to judge.** I limit algae and mud to one find per place and week.

## Build tasks

This part is for the builder. Each task starts with tests that fail, ends with the whole suite green, and is one or more commits on the branch `pollution-ai`. Paths are inside `KazakhAI_ML_Gemini/` unless they start with `docs/` or `training/`.

**Rules for every task**

- Backend only. No value is ever invented: what was not measured is `null`, and a type that is not clear is `unknown`.
- Test images are never used for training or for choosing a setting. Images are split by place and by day, never at random.
- The live server gets no training library. It runs the finished networks with `onnxruntime`.
- Downloaded images are untrusted. They are opened only with the drivers they need, from a temporary folder that is always removed.
- Until a network has passed its mark, the live backend behaves as in version 3.4.0.

**What the reviewer of the code should look at first**

1. The same place in training and test. Expected: a test that fails if a scene, or a place within 20 km, is in both. Task 1.
2. A photo that is half clouds, half outside the satellite's track. Expected: no find there, and that part does not count as clean sea. Tasks 5 and 7.
3. High chlorophyll in one row of pixels beside a cloud. Expected: no find. Task 8.
4. Radar, photo and map see the same thing on one day. Expected: one incident, and no area counts twice. Task 9.
5. A network file that is missing or broken. Expected: the worker says so in `/health` and goes on with the rules. Task 6.

### Task 1: the training images

Files: `training/README.md`, `training/fetch_radar.py`, `training/fetch_photos.py`, `training/split.py`, `training/sets/*.csv`, `training/tests/`.

- The radar archives are streamed and shrunk to 40 m on the way, so 87 GB never lie on the disk. Each image keeps its place and its original name.
- `split.py` writes three lists: learning, tuning and exam. Radar images within 20 km of each other stay in one list. MADOS keeps its own split.
- The checksum of every download is compared with the published one.
- `training/README.md` names the authors and licences.

### Task 2: Oil Rocks in the watched area

Files: `src/area/watch_area.geojson`, `src/area/sea_mask.tif`, `tests/test_area.py`.

- The area grows by a circle of 15 km around Oil Rocks (50.85 E, 40.25 N), joined to the route without a gap.
- `tools/build_sea_mask.py` builds the sea mask again. Every pixel that was watched before keeps its value.
- Tests: Oil Rocks is watched and has no shore zone, and an image that covers only its surroundings is accepted.

### Task 3: the Caspian examples

Files: `training/caspian/make_pictures.py`, `training/caspian/labels.csv`.

- About 100 windows of 14 km, from at least 8 places and 40 days, in all seasons, with at least 30 that show nothing.
- For each: the picture without and with my outline, my type, and the time, wind and sun angle.
- The answers of the two people go into `labels.csv` with their work names. Where they disagree, the picture is “can't tell” and is not used.
- A third of the places and days is kept for the exam before anyone trains.

### Task 4: the radar network

Files: `training/radar/train.py`, `training/radar/compare.py`, `src/detection/radar_net.onnx`.

- Input: VV and VH in dB relative to the surrounding sea, and the sea's brightness, at 80 m. Output: the chance of oil for each pixel.
- `compare.py` runs the rules and the network on the same exam images and writes one table. It also covers August 2025 and the 32 counted images.
- If it wins: `DETECTOR` becomes `radar-net-1`, with the same rules for shore, ice and wind as today. If not, the file is not shipped.

### Task 5: the photo network

Files: `training/photos/train.py`, `training/photos/compare.py`, `src/detection/photo_net.onnx`.

- Input: 11 bands after a simple correction for the air, at 20 m, and the angle of sun glare for each image. Output: the chance of clean water, oil, algae, muddy water, floating things, and ship or platform.
- It learns from MADOS first, then from the Caspian examples. The tree model of the first try is the mark to beat.
- `compare.py` gives the scores with and without the Caspian examples, so we see what they bring.

### Task 6: networks in the backend

Files: `src/detection/network.py`, `src/detection/check.py`, `requirements-server.txt`, `tests/test_network.py`.

- `load(name) -> Network | None` checks the SHA-256 of the file. `run(network, image) -> ndarray` works in overlapping pieces of 480 pixels.
- Tests: joined pieces have no visible edges. The result equals that of the training library within 0.01. The largest radar image stays under 800 MB.

### Task 7: photos come in by themselves

Files: `src/images/sentinel2.py`, `src/worker.py`, `src/storage/migrations/005_types.sql`, `tests/test_sentinel2.py`.

- The worker looks every hour for new Sentinel-2 images of the about 27 tiles that touch the watched area, in Google's free public archive. Images with more than 80% clouds are skipped.
- Only the finds and their pictures are kept, not the whole image.
- `PHOTOS=off` switches it off. A failure here never stops the radar.

### Task 8: chlorophyll, mud and heat every day

Files: `src/images/ocean_colour.py`, `src/detection/colour_map.py`, `tests/test_colour_map.py`.

- One request a day for the watched area: chlorophyll and mud at 500 m, temperature at 1 km.
- Left out: 3 pixels around clouds, 2 around the shore, and single high pixels.
- Normal is the median and spread of the same place and month in the past two years. A find is at least 20 km² and clearly above it. The exact limit is chosen on 2025 and tested on 2026.
- The same place within a week updates the old find instead of making a new one.

### Task 9: the type of a find

Files: `src/detection/kind.py`, `src/review.py`, `src/storage/db.py`, `api/app.py`, `tests/test_kind.py`, `tests/test_review.py`.

- `likely_type(find, photo, colour_map) -> Kind(type, confidence, reasons)`. It uses photos and maps within one day of the find. If two sources disagree, the type is `unknown`.
- `type_reasons` are plain sentences, for example “Chlorophyll here is 6 times higher than normal for July.”
- The answers `algae` and `muddy_water` build an incident as `oil` does today, with their own `pollution_type`.
- Tests: a database of version 3.4.0 with finds, answers and incidents is brought up to date and keeps them. Old answers still work.

### Task 10: real run

- Every row of “How we prove it”. I look at every find on the Caspian images and write down what it looks like.

### Task 11: guides and going live

Files: `frontend_integ.md`, `README.md`, `docs/deploy-railway.md`, `docs/connect-a-satellite.md`, the design document.

- One review of the whole branch by a fresh reviewer, one round of fixes, then the pull request.
- After the merge: every address once, the first photo and the first maps on the live server, and the memory of both services.
