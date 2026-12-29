# Put the backend on Railway

The backend is four parts in one Railway project:

| Part | What it is |
| :--- | :--- |
| Database | Railway's PostgreSQL. Holds everything except the radar images: also the pictures of the finds, about 50 MB a month. |
| Bucket | Railway's file storage. Holds the radar images and small files for photos and maps, at most 4.5 GB more each month. |
| `api` | A service built from this repo. Answers the frontend. |
| `worker` | A second service from the same repo with another start command. Fetches radar images, colour photos, daily maps and weather, and looks for pollution in them. |

Do the steps in this order. Everything is set on the Railway website, because Railway
supports `railway.toml` files only until 1 January 2027, and only for older services
([Railway's notice](https://docs.railway.com/reference/config-as-code)). Railway keeps your changes as a
draft until you press **Deploy**. Its buttons may be named a little differently by the time you read this.

## 1. Before you start

- A Railway account on the **Hobby** plan or higher. The 30-day trial is enough for a first test, if the account is
  verified through GitHub; without that there is no bucket and little internet access. The **Free** plan does not
  work, because it puts quiet services to sleep and the worker is quiet between its searches
  ([Railway's plans](https://docs.railway.com/pricing/free-plan)).
- A free account at [dataspace.copernicus.eu](https://dataspace.copernicus.eu), and an OAuth client made in its
  [Sentinel Hub dashboard](https://shapps.dataspace.copernicus.eu/dashboard/) under **User settings**. It has two
  parts, a client ID and a client secret. The secret is shown only once. Choose **Never expire**, or note the
  date: when the client expires, new images stop coming.
- A long random text for the admin key, in English letters and digits. A password manager can make one.

Never put any of these in the repo or in a chat.

## 2. Database

1. Open the project and press **+ New**, then **Database**, then **PostgreSQL**.
2. Leave its name as `Postgres`. The settings below use that name.
3. Turn on its automatic backups if you are on the Pro plan ($20 a month). The other plans have no scheduled backups.

## 3. Bucket

1. Press **Create**, then **Bucket**, and name it `images`. Pick the region nearest to the other services.
   The region cannot be changed later.
2. Nothing else to set. Buckets on Railway are private.

## 4. The `api` service

1. Press **+ New**, then **GitHub Repo**, and pick this repo. If it is not in the list, connect your GitHub account
   at [railway.com/verify](https://railway.com/verify) and allow this repo in
   [Railway's GitHub app](https://github.com/apps/railway-app/installations/new). If you already have a service from the hackathon,
   you can connect this repo in its settings instead. Then also delete its old `DATABASE_PATH` and `DATA_DIR`
   variables and its volume, because nothing uses them any more.
2. Name the service `api`. Railway finds the `Dockerfile` by itself.
3. In **Variables**, add:

   | Name | What to enter |
   | :--- | :--- |
   | `DATABASE_URL` | `${{Postgres.DATABASE_URL}}`, exactly like this. Railway puts the real address in. |
   | `ADMIN_API_KEY` | Your admin key |
   | `REVIEWER_KEYS` | The people who judge possible slicks, see step 8. You can add it later. |
   | `SATELLITE_KEYS` | Only if another satellite sends images, see step 9. You can add it later. |
   | `CORS_ORIGINS` | The address of the frontend, for example `https://example.com`. Several are separated by commas. |
   | `REFRESH_INTERVAL_SECONDS` | Leave it out for hourly weather. If you set it, give both services the same number. |

4. In **Settings**:
   - **Healthcheck Path**: `/api/v1/health`
   - **Start Command**: leave it empty
   - **Restart Policy**: **Always** on a paid plan, otherwise **On Failure**
   - Under networking, press **Generate Domain**. This is the address for the frontend.

## 5. The `worker` service

1. Press **+ New**, then **GitHub Repo**, and pick the same repo again. Name the service `worker`.
2. In **Variables**, add:

   | Name | What to enter |
   | :--- | :--- |
   | `DATABASE_URL` | `${{Postgres.DATABASE_URL}}` |
   | `CDSE_CLIENT_ID` | Client ID from Copernicus |
   | `CDSE_CLIENT_SECRET` | Client secret from Copernicus |
   | `SENTINEL_1` | Leave it out. `off` works without the radar images of Sentinel-1, see step 9. |
   | `PHOTOS` | Leave it out. `off` works without colour photos. |
   | `MAPS` | Leave it out. `off` works without the daily maps of chlorophyll, mud and temperature. |
   | `RAILWAY_DEPLOYMENT_DRAINING_SECONDS` | `30`. Gives the worker time to hand back a half-finished image when it is replaced. |

3. Open the bucket, then **Credentials**, then **Add to Service**, and pick `worker`. Do not choose read-only
   access, because the worker writes files. This adds `BUCKET`,
   `ENDPOINT`, `REGION`, `ACCESS_KEY_ID` and `SECRET_ACCESS_KEY`. Check that they have exactly these names.
   Without `BUCKET` the worker downloads nothing and says so in `images.last_error`.
4. In **Settings**:
   - **Start Command**: `python -m src.worker`
   - **Healthcheck Path**: leave it empty, because the worker has no web address
   - **Restart Policy**: **Always** on a paid plan, otherwise **On Failure**
   - No domain, and keep it at one replica

## 6. Check that it works

Press **Deploy**, wait a few minutes and open `https://<your address>/api/v1/health`.

| In the answer | Should be | If not |
| :--- | :--- | :--- |
| `background_scheduler.status` | `active` | The worker is not running. Read its logs. |
| `sending.status` | `not_set_up`, or `ready` after step 9 | The `api` log says what is wrong with `SATELLITE_KEYS`. |
| `images.last_search_at` | A time in the last 30 minutes | The catalogue cannot be reached. See `images.last_error`. |
| `images.waiting` | Goes down over the first hour | See `images.last_error`. It names a wrong login, a bucket problem, a used-up quota or a service that is away. The worker goes on by itself once that is solved. |
| `images.failed` | 0 | These images were tried five times and given up. `/api/v1/images?status=failed` says why. Step 7 tries them again. |
| `photos.status`, `photos.last_captured_at` | `on`, and a time in the last three days | `off` means that `PHOTOS` is `off`, or that the network could not be read. The worker's log says why. |
| `photos.waiting` | Goes down over the first hours | About 60 photos wait after the first start, and the worker reads one a minute. |
| `maps.status`, `maps.last_captured_at` | `on`, and yesterday or today | `off` means that `MAPS` is `off` or that the Copernicus login is missing. The map of a day is fetched after 12:00 UTC. |
| `database_counts.checks_waiting` | Goes down to 0 | The search for possible slicks waits for the wind, which comes a few hours after the image at the latest. `/api/v1/images` gives the reason for each image. |
| `database_counts.checks_failed` | 0 | These images could not be looked through. `/api/v1/images?result=failed` says why. Step 7 tries them again. |
| `forecasts.waiting` | 0. A forecast is ready some minutes after a reviewer has said "oil" | The worker's log says why. The most common reason is that NOAA's weather service is away for a while. The worker tries again after 30 minutes. |
| `reviewing.status` | `ready` after step 8 | The `api` log says what is wrong with `REVIEWER_KEYS`. |
| `database_counts.weather_records` | Above 0 | The weather service cannot be reached. Read the worker's logs. |

`images.last_error` keeps the latest problem even after it is solved, so look at its time.

Railway marks every line in the logs of these programs as an error, because Python writes its log to the error
channel. Go by the word in the line itself: `INFO`, `WARNING` or `ERROR`.

The first start fetches the images of the last two to three days. After that there are about three a day.

## 7. Fetch a past period

This fetches radar images, photos and maps, looks through them, and gives images that were given up a new chance. It needs the [Railway CLI](https://docs.railway.com/cli) on
your computer, a program for the terminal. Set it up once:

```bash
npm install -g @railway/cli    # needs Node.js. The link above shows other ways
railway login                  # opens the browser
railway link                   # asks for the project
```

Then run a command inside the running worker. The `--to` day itself is not included, so this fetches 16 and 17
August:

```bash
railway ssh --service worker -- python -m src.worker --from 2025-08-16 --to 2025-08-18
```

It uses the same monthly quota as the new images.

## 8. Let people judge the finds

Every find waits for a person. Only when somebody calls it oil, algae or muddy water does it become an incident.

**Give each reviewer a key**

1. Choose a short work name for each person, such as `reviewer-1`. It is public in every incident that this person
   confirms, so it should not be a real name unless they want that.
2. Make a key for each person with a password manager: at least 20 English letters and digits, a different one for
   each, and none of them the admin key.
3. Open the service `api`, then **Variables**, and add `REVIEWER_KEYS`. Write each name, a colon and the key, with a
   comma between two people:

   ```
   reviewer-1:<key of the first>,reviewer-2:<key of the second>
   ```

4. Press **Deploy**. After about a minute, `reviewing.status` in `/api/v1/health` is `ready`. If it is `not_set_up`, the
   log of `api` says what is wrong, for example `Part 2 has a key that is shorter than 20 characters`.
5. Send each person their own key in a private way, not in a group chat.

To take a key away, delete that part from the setting and deploy again. The answers given with it stay.

**How a reviewer answers, until there is a screen for it**

1. Open `https://<your address>/api/v1/candidates` for the list. Note the `patch_id` of a find.
2. Open `https://<your address>/api/v1/candidates/<patch_id>/image`. On the left is the radar image, photo or map, on
   the right the same with the find in red and others in blue. The yellow bar is 10 km long. The list also says what found
   it (`source`), and which type is likely and why. `network_agrees` `true` means that a trained network also takes it
   for oil: look at those first, but `false` does not mean that it is none.
3. Open `https://<your address>/docs`, press **Authorize**, paste your key and press **Authorize** again.
4. Open `POST /api/v1/candidates/{patch_id}/review`, press **Try it out**, enter the number, and keep only the lines
   you need in the body, for example `{"answer": "not_oil"}`. Then press **Execute**.

| Answer | When |
| :--- | :--- |
| `oil` | Radar: a clear dark shape with sharp edges, such as a line behind a ship or a spot that starts at a platform |
| `algae` | Photo or map: green swirls and stripes that follow the currents |
| `muddy_water` | Photo or map: a brown or milky plume, from a river or a shallow shore after wind |
| `not_oil` | None of the three: calm water near the shore, wind stripes, waves, ice, clouds, the glitter of the sun, or a stripe across the whole image |
| `unsure` | You cannot tell, or the find lies at the edge of the image and most of it is missing |

If a slick has several pieces, answer the first one, copy the `incident_id` from the reply, and send it with the
others: `{"answer": "oil", "incident_id": "SLICK-20261228-17"}`.

An answer of `oil` starts the forecast. After some minutes, `/api/v1/incidents/<incident_id>` has the criticality
(`priority_score`), and `/api/v1/incidents/<incident_id>/forecast?days=3` says where the oil can go.

**How to correct an answer**

Answer again. The latest answer counts, whoever gave it. If you joined a find to the wrong incident, `oil` alone puts it
back there. Name the right incident instead, or give the find one of its own with
`SLICK-<day of the image>-<patch_id>`, such as `SLICK-20261228-18` for find 18 in an image of 28 December 2026. Incidents of
algae begin with `ALGAE` and those of muddy water with `MUD`.

**How to test whether two people see the same thing**

An answered find leaves the list, so choose the finds first:

1. Before anyone answers, open `/api/v1/candidates?limit=20` and send the 20 numbers to both people.
2. Both open only the pictures, at `/api/v1/candidates/<patch_id>/image`, and answer all 20 without talking about them
   and without looking at the lists, because those show the other person's answer.
3. `answered_by_two` in `/api/v1/stats` is then 20, and `two_agree` says how often they agree.
4. Where they disagree, the later answer counts for now. Look at those finds together and answer them once more.

## 9. Let another satellite send its images

Only if somebody has a radar satellite of their own, or buys images from one. [`connect-a-satellite.md`](connect-a-satellite.md)
explains everything for them. On Railway it takes two things:

1. The service `api` needs the bucket too: open the bucket, then **Credentials**, then **Add to Service**, and pick
   `api`. Do not choose read-only access.
2. Add `SATELLITE_KEYS` to the service `api`, as in step 1 of that guide.

To work without Sentinel-1, set `SENTINEL_1` to `off` in the service `worker`. Photos and maps go on, and still help to name
the type of finds in the images of the other satellite.

**How to take an image out that was sent with a mistake**

This works as long as nobody has answered about its finds. Open the database with `railway connect Postgres` (it needs the
Railway CLI of step 7 and the program `psql` on your computer), put the ID of the image in all three lines, and run:

```sql
BEGIN;
DELETE FROM patches WHERE image_id = '<image_id>';
DELETE FROM image_checks WHERE image_id = '<image_id>';
DELETE FROM images WHERE image_id = '<image_id>';
COMMIT;
```

If somebody has answered, the database refuses it and changes nothing. Then answer `not_oil` to its finds instead, so
that none of them counts.

## What it costs

- Copernicus is free up to a monthly number of processing units, which its dashboard shows under **Configured**. Its
  documentation said 10,000 when this was built, and our account showed 30,000 on 29 December 2026. The worker stops at 9,000 and goes on the next month.
  New radar images need about 6,500 and the daily maps about 260. Photos cost nothing.
- Railway's Hobby plan costs $5 a month and includes $5 of use. In a test the worker needed 150 to 260 MB of memory
  while waiting, up to 340 MB while making a forecast and up to 720 MB for a few seconds while looking through the largest
  image. The `Dockerfile` sets `MALLOC_MMAP_THRESHOLD_` for that: without it the same test needed over 1 GB. The API needed
  about 140 MB, or up to 500 MB while it takes in a large image of another satellite. Give both a limit of at least 1 GB. With the database that is roughly $4 to
  $5 a month at the prices of December 2026. Files cost $0.015 per GB a month, so a year of images adds less than $1
  a month. See [Railway's prices](https://railway.com/pricing). An
  [email alert](https://docs.railway.com/pricing/cost-control) warns you before it gets expensive. A hard limit also
  stops the backend and closes the bucket when it is reached.
