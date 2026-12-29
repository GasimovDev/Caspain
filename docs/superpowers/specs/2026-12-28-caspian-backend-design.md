# Caspian backend design: one real chain

Dec 28, 2026

## What we are building

A backend that finds possible oil slicks in new satellite radar images of the Caspian, lets a person confirm them, forecasts where they drift, and ranks what to clean up first. It is for the government follow-up to Caspian Hackathon 26, where the only request was a working project.

“Working” means three things we can show:

- New radar images come in and are checked without anyone pressing a button.
- Every slick, forecast and score links back to a real image, with its ID and time.
- The system finds a spill that really happened: the 82 km² slick on the Kuryk to Baku route, discovered on 16 August 2025.

**Not in this version:** screens and maps, dollar savings, pollution history, algae, and any forecast beyond 3 days.

**What would make it a failure even if it runs:** showing an invented number, or calling something oil that no person has checked.

## The chain, step by step

1. **Watch.** Every 30 minutes the backend asks the Copernicus catalogue for new Sentinel-1 radar images over our area.
2. **Fetch.** It downloads the calibrated radar at 40 m detail, removes land, and stores it with the image ID and a checksum.
3. **Find.** A detector outlines dark patches that could be oil. Each one gets an area, a score, and the wind speed at that moment. Oil shows on radar only in winds of about 2 to 12 m/s, so outside that range the image is marked “not reliable”, never “clean”.
4. **Check.** A person sees the radar picture and answers oil, not oil, or unsure. Only “oil” becomes an incident. Rejected patches are kept, because they are the best training examples we can get for the Caspian.
5. **Forecast.** A confirmed slick gets a 72-hour drift forecast from real wind forecasts. We run it many times with slightly different settings, so the answer is an area with a likelihood and not a single line. It is labelled “wind only” until we have sea currents.
6. **Rank.** The cleanup score uses only what we measured: slick size, distance to coast, hours until it reaches the coast, hours until it reaches a protected area or port, and detection confidence. The API returns each factor beside the score.

If a step fails, the image keeps a “failed” status with the reason and is retried. Nothing is filled in with made-up values.

## Data sources

Radar, wind and training images are available. Sea currents are the one real gap.

| Need | Source | State | Limits |
| --- | --- | --- | --- |
| Radar images | [Sentinel-1 through Copernicus Data Space](https://documentation.dataspace.copernicus.eu/APIs/SentinelHub/Data/S1GRD.html) | Ready | Free, [10,000 processing units a month](https://documentation.dataspace.copernicus.eu/Quotas.html) |
| Wind and ice at the hour of an image | [NOAA GFS](https://registry.opendata.aws/noaa-gfs-bdp-pds) | In use since step 3 | Open to the public. Squares of about 28 km |
| Weather on the coast | [Open-Meteo](https://open-meteo.com/) | In use | The free service is for non-commercial use, so we need a paid plan or another source before handover. NOAA GFS could replace it |
| Oil examples | [1,200 oil images](https://zenodo.org/records/8346860) and [1,370 oil-free and look-alike images](https://zenodo.org/records/8253899) | Ready | CC BY 4.0, credit required, not from the Caspian |
| Second test set | [Eastern Mediterranean slicks, 2019](https://essd.copernicus.org/articles/17/6807/2025/) | Ready | [CC BY 4.0](https://b2find.eudat.eu/dataset/e0aa46e0-5a1e-52d9-8b04-e194ea2e9e89), boxes and not outlines |
| Real Caspian spill | [Disasters Charter activation 983](https://disasterscharter.org/activations/oil-spill-in-kazakhstan-activation-983-) | In the archive, not downloaded yet | 82 km². Sentinel-1A images from 16 August 2025, 02:43 UTC, and 17 August, 14:29 UTC, cover the route |
| Coast, ports, protected areas | OpenStreetMap | To check | Licence and accuracy in the shallow north, where the shoreline moves |
| Sea currents | None found | Missing | See below |

**Radar budget.** Covering the whole Caspian at 40 m would use about 8,500 of the 10,000 free units a month. That is an estimate from the [published unit formula](https://documentation.dataspace.copernicus.eu/APIs/SentinelHub/Overview/ProcessingUnit.html) and about 14 passes a month. It leaves little room for reruns, which is one reason to start with part of the sea.

**Sea currents.** A [2026 review of Caspian oil spill models](https://www.mdpi.com/2077-1312/14/16/1531) says no widely accessible, detailed current forecast exists for this sea, and calls that the main source of drift error. We tested the Copernicus global model on 28 December 2026: it gives currents in the Black Sea and none in the north, middle or south Caspian. So the forecast stays wind only and says so, unless we find another source.

## What happens to the current code

The satellite pipeline is worth keeping: all 115 of its unit tests pass on Python 3.11. Most of what feeds the demo’s numbers has to go.

| Part | Decision | Why |
| --- | --- | --- |
| Copernicus connector, checksums, licence tracking, tiling | Keep | Real and tested. Needs Sentinel-1D added to its satellite list |
| API app and its addresses | Keep | The frontend depends on them |
| Drift particle engine | Repair | Sound core, but its wind and currents are formulas, not data |
| Sea outline | Replace | A rough shape of under 50 points that puts Aktau in open water |
| Priority score | Repair | Keep the ranking idea, drop inputs nobody measured (toxicity, population, dollars) |
| Oil labels and saved model | Replace | The labels mark the darkest 5% of water, and the model finds no oil |
| Live detection address | Replace | It returns the same answer for any place |
| Incident list | Remove | All 17 are invented |
| Savings, trends, sea level, anomalies, risk grid | Pause | Generated by formulas or typed in, with no source we can trace |

## What the frontend will notice

Every current address keeps working, but some answers change. This updates the agreement in frontend\_integ.md, so the frontend team should see it before we start.

| Address | Change |
| --- | --- |
| /incidents and /incidents/{id} | Only confirmed slicks, so the list starts empty. Toxicity, population and dollar fields become null. New fields: image ID, image time, who confirmed it and when |
| /incidents/{id}/forecast, /forecast/trajectory/{id}, /timeline | 3 days and not 30. An unknown ID returns 404, where today it returns the Baku simulation |
| /incidents/{id}/risk, /oil-gas/risk, /assets | Kept and fed by the real forecast. Replacement values become null, and each asset position needs a source |
| /detect/segment | Returns the stored result for the image you name, or 404. The fixed “oil, 95.8%” answer is removed |
| /energy-impact, /trends, /trends/sea-level, /anomalies, /heatmap/grid | Return status “not\_available” with a reason and empty lists |
| /weather | Wind speed fixed, because today km/h is labelled as m/s. Air temperature is no longer called sea temperature. No made-up fallback |
| /health, /stats | Show the last image checked, the queue and the last error. The 91% claim is removed |
| /admin/refresh, /admin/weather | Need a key |

**New addresses**

- `GET /images`: every radar image checked and its result, including “not reliable” and “failed”.
- `GET /candidates`, `GET /candidates/{id}` and `GET /candidates/{id}/image`: patches waiting for a person, with the radar picture.
- `POST /candidates/{id}/review`: oil, not oil or unsure, with a note. Needs a reviewer key, and so does `GET /candidates/{id}/reviews`, which lists all answers.
- `POST /images`: the owner of another radar satellite sends an image. Needs a satellite key. Added on 29 December 2026.
- `GET /satellites`: the images of each satellite, and what people said about the finds in them.

Reviewing needs one simple screen from the frontend team. Until it exists, reviewers can use the API’s built-in docs page.

## How we prove it works

Each claim gets its own test, and we publish the result even when it is weak.

| Claim | Test | Pass mark |
| --- | --- | --- |
| It finds real spills | Run it on the archived Sentinel-1 image of the August 2025 slick | It outlines a patch that overlaps the published Charter map, and we report our area beside the 82 km² |
| It does not cry wolf | Run 30 days of images from our area and check every alert by hand | False alarms per image are counted and published |
| The detector is good | Score it on public images it never saw in training | Precision and recall, always named with the test set and never shown as Caspian accuracy |
| The drift is sensible | Compare the forecast with a later image of the same slick, if one exists | Oil never crosses land and the same input gives the same answer. With no later image, the forecast is labelled “not validated” |
| It runs by itself | Leave it on for 14 days | Every new image is checked within 3 hours of appearing in the catalogue, or its failure is recorded |

## Build order

Each step is one pull request that leaves the backend running, so we can stop after any of them and still have something honest.

1. **Clean start.** Save today’s demo under a tag, then remove invented incidents, fixed answers and made-up fallbacks. Fix the wind units and lock the admin addresses.
2. **Real images.** Watch, fetch and store radar on its own. Test whether the Copernicus current model covers the Caspian.
3. **First detector.** A simple dark-patch detector that needs no training, tested on the August 2025 slick.
4. **Human check.** The candidate and review addresses. Confirmed slicks become incidents.
   After this step came the [connection for other satellites](../plans/2026-12-29-connect-a-satellite.md), so that whoever receives the project can use their own radar satellite.
5. **Drift and ranking.** Real wind, a real coastline and the new score.
6. **Trained detector.** Train on the public oil images. It replaces the simple one only if it scores better on the same test images.
7. **Proof run.** 14 days live, then a short evidence report for the government.

Step 2 needs a Copernicus login saved in the hosting settings. Step 6 needs a computer with a graphics card and well over 100 GB of free disk, because two of the image sets alone are about 87 GB.

## Decisions

**Chosen by the project owner:** one real chain. Making every demo feature real at once was slower and had no data behind the savings. Leaving out detection was faster but lost the core idea. The work is backend only.

**Claude’s calls, change any of them**

- Start with a simple detector and earn the trained one, so the whole chain runs early.
- Use the ready-calibrated radar service, so the server does not need the heavy ESA SNAP software.
- Keep and repair our own drift engine. OpenDrift is stronger, but its GPL licence could force us to open our code when we hand the product over, so we use it only to compare results.
- Move from SQLite to PostgreSQL, because the image worker and the API will write at the same time.
- Give the ranking factors equal weight at first, in a settings file an expert can change.

**Needed from the project owner**

- [x] Which area comes first? Agreed: Kazakh waters plus the Kuryk to Baku route, because our proof spill is there. Oil Rocks was added on 29 December 2026.
- [x] Who confirms slicks at the start? Agreed: two people from your team, until the government names someone.
- [ ] Is the frontend team fine with the changed answers and one new review screen?
