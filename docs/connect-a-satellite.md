# Connect your satellite

This guide is for the people who own a radar satellite, or buy images from one, and want this backend to look for oil
in them. You do not need to know the project. Your computer sends each new image with one call, and the backend does the
rest: it puts the image on its map, looks for dark patches that could be oil, and lists them for a person to judge.

The images of Sentinel-1, which the backend fetches by itself, keep coming in beside yours. You can switch them off.

## Will it work with your satellite?

| Your images | What happens |
| :--- | :--- |
| Radar (SAR), at least about 30 km wide, with VV | This is what the detector was made for |
| Radar with HH only, or in L-band | It works, but oil is harder to see |
| Radar, only a few kilometres wide | Mostly not useful. The detector compares each place with 12 km of sea around it |
| Radar with HV or VH only | Refused. Oil does not show in them |
| Photos from a camera satellite | Refused, see [the last chapter](#if-your-satellite-is-a-camera) |

An image also has to

- be a **GeoTIFF**, the usual file for maps, of **up to 1 GB**, with one brightness for each pixel (often called GRD). A
  file with a phase (SLC) is refused.
- have pixels of **100 m or smaller**. Smaller than 20 m does not help, see [Make a file smaller](#make-a-file-smaller).
- be **calibrated**, or come with its calibration number.
- not show more than about 300 km by 300 km of the watched sea at once. Cut a larger one into parts.
- show at least 25 km² of the sea that the backend watches: the Kazakh part of the Caspian, the route from Kuryk to
  Baku, and Oil Rocks. The exact outline is in [`watch_area.geojson`](../KazakhAI_ML_Gemini/src/area/watch_area.geojson). GitHub shows
  it on a map.
- be from 1 April 2021 or later, because the backend needs the wind at that hour.

## Step 1: a name and a key

The person who runs the backend does this once for each satellite. On Railway:

1. Open the service `api`, then **Variables**. If `BUCKET` is not in the list yet, connect the storage first: open the
   bucket, then **Credentials**, then **Add to Service**, and pick `api`. Do not choose read-only access.
2. Choose a name for the satellite, such as `kazsar-1`. It has 1 to 30 English letters, digits, `-` or `_`, does not
   start with `sentinel-1`, and everybody sees it in the results.
3. Make a key with a password manager: at least 20 English letters and digits, without a comma, and not a key that is
   already used for something else.
4. Add the variable `SATELLITE_KEYS` with the name, a colon and the key. Two satellites are separated by a comma:

   ```
   kazsar-1:<key of the first>,kazsar-2:<key of the second>
   ```

5. Press **Deploy**. After about a minute, `sending.status` in `https://<address>/api/v1/health` is `ready`. If it is
   `not_set_up`, the log of `api` says what is wrong. One wrong entry stops the sending of all satellites, so look at this
   after every change.
6. Give the key to the people who send the images, in a private way.

On another server or on your own computer, set the same variable and start the API again. The [README](../README.md)
lists all settings. There, `IMAGE_DIR` can name a folder instead of the bucket.

## Step 2: send an image

One call for each image, from any computer with internet:

```bash
curl -X POST -T image.tif -H "X-API-Key: $KEY" \
  "https://<address>/api/v1/images?captured_at=2026-12-28T02:43:53Z&polarisation=VV&values=amplitude&factor=0.00000123"
```

`image.tif` is the file, `$KEY` is your key, and `<address>` is the address of the `api` service. The part after the `?`
tells the backend what it cannot see in the file:

| Name | Needed | What to write |
| :--- | :--- | :--- |
| `captured_at` | yes | When the satellite took the image, with the time zone. `Z` at the end means UTC. If the image took some seconds, give the first one. **We cannot see a wrong time.** The backend would then use the wind of the wrong hour |
| `polarisation` | yes | `VV` or `HH` |
| `values` | yes | What the numbers in the file are: `db`, `power` or `amplitude`, see [the next chapter](#find-values-and-factor) |
| `factor` | no | The calibration number. Only with `power` and `amplitude`. Without it, 1 is used |
| `band` | no | Which layer of the file to read, if it has several. The first one is 1, and that is also what is used without it |
| `noise_db` | no | Below this brightness your satellite sees only its own noise. Data sheets call it NESZ, for example `-22`. Then sea that is this dark is left out instead of judged. Without it, there can be more false finds in very calm water |

A `+` inside an address must be written as `%2B`, so it is easiest to give the time in UTC with `Z`.

The same in Python, with a new try when the server is busy:

```python
import time
import requests

def send(path, address, key, **told):
    while True:
        with open(path, "rb") as image:
            answer = requests.post(f"{address}/api/v1/images", params=told, data=image,
                                   headers={"X-API-Key": key}, timeout=600)
        if answer.status_code == 503 and "Retry-After" in answer.headers:
            time.sleep(int(answer.headers["Retry-After"]))
            continue
        return answer.status_code, answer.text

print(send("image.tif", "https://<address>", "<your key>",
           captured_at="2026-12-28T02:43:53Z", polarisation="VV", values="amplitude", factor=1.23e-6))
```

## Step 3: read the answer

The answer comes when the file is on the server and the image is on our map, usually within a minute after the upload.

| Code | What it means | What to do |
| :--- | :--- | :--- |
| `201` | The image is stored. `image.image_id` is its ID, and `image.valid_share` says how much of the watched sea it shows (1 is all) | Nothing |
| `200` | We have this image already | Nothing |
| `405` | The call was not a `POST` | With curl, do not forget `-X POST` |
| `400`, `408` | The upload broke off, or took longer than 5 minutes | Send it again, and make the file smaller if it happens again |
| `401` | The key is wrong | Check the header `X-API-Key` |
| `413` | The file is larger than 1 GB | [Make it smaller](#make-a-file-smaller) |
| `422` | Something is wrong with the image or the call. `detail` says what in one sentence | See [What the sentences mean](#what-the-sentences-mean) |
| `500` | Something went wrong on the server, and the image was not stored | Tell the person who runs the backend. The log of `api` has the details |
| `503` with `Retry-After` | Another image is coming in. The server takes one at a time | Try again after that many seconds |
| `503` without it | Sending is not set up, or the server has no storage or no room for the file | Tell the person who runs the backend. The log of `api` says why |

**With your first image, look at `sea_brightness_db` in the answer.** It is the middle brightness of the sea that we read
from your file. It should be close to what your own software shows for open water. With the usual radars that is
between about -25 and 0 dB. If it is not, `values` or `factor` is wrong, see [below](#is-it-right).

The search for oil starts a minute or two later. If the wind for that hour is not published yet, it waits for it, which
takes a few hours at most. Then look at

- `https://<address>/api/v1/images/<image_id>` for the result: `check.result`, how much of the sea could be judged, and
  the finds in this image
- `https://<address>/api/v1/candidates` for the finds that wait for a person, yours and those of Sentinel-1. It shows 100,
  those of the newest images first. Add `?limit=1000` for more
- `https://<address>/api/v1/satellites` for the numbers of each satellite

If `check.state` is `failed`, `check.reason` says why. Sending the image again does not start a new search. The person who
runs the backend can do that with [step 7 of the hosting guide](deploy-railway.md#7-fetch-a-past-period).

What people then do with a find is in [step 8 of the hosting guide](deploy-railway.md#8-let-people-judge-the-finds).

## Find `values` and `factor`

Look for the formula in the data sheet or the metadata of your images that turns a number of the file into the radar
brightness *sigma nought* (σ⁰). Take the line that looks like it. K is the number that they give you.

| The formula says | `values` | `factor` |
| :--- | :--- | :--- |
| The numbers are already in dB | `db` | leave it out |
| 10 · log₁₀(K · number²) | `amplitude` | K |
| 20 · log₁₀(K · number) | `amplitude` | K · K |
| 20 · log₁₀(number) + K | `amplitude` | 10 to the power of K / 10 |
| 10 · log₁₀(K · number) | `power` | K |
| 10 · log₁₀(number) + K | `power` | 10 to the power of K / 10 |
| Another K for each pixel or column, in a table | | Calibrate the image first with the satellite's own software, or with the free [SNAP](https://step.esa.int/main/download/snap-download/), and send the result |

**Example: ICEYE.** The company gives away a [radar image of the northern Caspian](https://iceye-open-data-catalog.s3.amazonaws.com/data/scan/ICEYE_V0JPV3_20260904T220228Z_10447290_X49_SC/ICEYE_V0JPV3_20260904T220228Z_10447290_X49_SC_GRD.tif)
(736 MB, CC BY 4.0). Its metadata says:

| In ICEYE's metadata | In the call |
| :--- | :--- |
| `start_datetime`: 2026-09-04T22:02:28.175Z | `captured_at=2026-09-04T22:02:28.175Z` |
| `sar:polarizations`: VV | `polarisation=VV` |
| The numbers are amplitudes | `values=amplitude` |
| `iceye:calibration_factor`: 1.2292149406565168e-06, for the formula 10 · log₁₀(K · number²) | `factor=1.2292149406565168e-06` |

We tested the backend with this image: `sea_brightness_db` is -2.4, and there is one find of 1.15 km². It is a good first
try for you too, before you use your own.

### Is it right?

Look at `sea_brightness_db` in the answer.

- A wrong `factor` makes the whole image brighter or darker. The detector compares each place with the sea around it, so a
  small mistake does little harm. If the sea is below -45 or above 5 dB, the image is refused.
- **A wrong `values` is worse, and the backend cannot always see it.** `power` instead of `amplitude` halves every
  difference in dB, and the other way round doubles it. Finds are then lost or invented, and look normal. The ICEYE image
  sent as `power` has a sea of -31.3 dB and five wrong finds.
- Scale and offset values that are only written in the tags of the GeoTIFF are not read. Put them into `factor`.
- The empty part of an image should be marked as "no data". If it is not, 0 and negative numbers count as empty, and in
  `db` also everything below -100.

## Make a file smaller

The detector works with pixels of 80 m, so 20 m in your file are enough. The free program
[GDAL](https://gdal.org/download.html) makes a file smaller. For pixels of 5 m, 25% gives 20 m:

```bash
gdal_translate -r average -outsize 25% 25% -co TILED=YES -co COMPRESS=DEFLATE image.tif smaller.tif
```

The ICEYE image went from 736 MB to 33 MB in this way and gave the same find. An upload has to end within 5 minutes, so
1 GB needs a line of at least 27 Mbit/s.

On Railway's 30-day trial, a service has only 1 GB of room for files. Keep your files under 700 MB there.

## What the sentences mean

| `detail` says | What to do |
| :--- | :--- |
| "... is missing", "There is no parameter ..." | Check the names in the call. They must be spelled as in the table of step 2 |
| "captured_at must be a time ...", "... needs a time zone" | Write it like `2026-12-28T02:43:53Z` |
| "captured_at lies in the future" | The time or its zone is wrong |
| "Images from before 1 April 2021 ..." | Such an image cannot be used |
| "polarisation must be VV or HH ..." | Send the VV or HH layer. With several layers in the file, choose it with `band` |
| "Please send the file itself as the body, not as a form ..." | With curl, use `-T image.tif` and not `-F` |
| "The file is not a GeoTIFF, or it is damaged" | Save the image as GeoTIFF. Other formats, also JPEG 2000 and NetCDF, are not read |
| "The GeoTIFF is damaged or was cut off on the way" | Send it again |
| "This is a colour photo ..." | Only radar images can be used |
| "The file holds numbers with a phase (SLC) ..." | Send the detected product (GRD), or turn it into amplitudes first |
| "The file has 1 band, so there is no band 2" | Correct `band` |
| "The image has more than 2,000,000,000 pixels ..." | [Make it smaller](#make-a-file-smaller) |
| "The tiles inside the file are too large ..." | Rewrite the file with the command from [Make a file smaller](#make-a-file-smaller) |
| "The pixels are larger than 100 m ..." | Send the image with finer pixels |
| "The file does not say where it lies on Earth ..." | Export it with its map projection or its ground control points |
| "The ground control points do not fit together ..." | One point is wrong, or there are too few of them for a large image. Export it with a map projection, or with more points |
| "The image shows too much of the sea at once ..." | Cut it into parts, for example with `gdal_translate -srcwin` |
| "The place of the image on Earth cannot be worked out ..." | The projection or the control points in the file are wrong |
| "The image shows less than 25 km2 of the watched sea ..." | The sentence gives the middle of your image. If that is not where it should be, its position is wrong |
| "The image has no data over the watched sea", "The image has data for less than 25 km2 ..." | The image covers the area, but it is empty there, or almost |
| "The numbers do not look calibrated ..." | Check `values` and `factor`, see [above](#find-values-and-factor) |

## Change or remove a satellite

- **A new satellite:** add its name and key to `SATELLITE_KEYS` and deploy. No code changes.
- **An old one:** take its part out and deploy. It can no longer send, and all its images, finds and answers stay.
- **Without Sentinel-1:** set `SENTINEL_1` to `off` in the service `worker`. It then needs no Copernicus login, and only
  looks through the images that you send. Take the setting out again, and Sentinel-1 comes back.

If you send a corrected file or correct a parameter, the image comes in a second time, and its finds are listed twice.
Ask the person who runs the backend to take the wrong one out, as described in
[step 9 of the hosting guide](deploy-railway.md#9-let-another-satellite-send-its-images).

## How far to trust the finds

The rules of the detector were tuned and measured on Sentinel-1. For every other satellite the answers show
`"detector_tested": false`, because nobody has measured yet how often it is right there. The brightness, the noise and
the angle of another radar are different, so expect other mistakes, and let people judge the first finds with care.

After about 20 answered finds, `/api/v1/satellites` shows how many of them people called oil. If most are wrong, the
rules need to be tuned for your satellite.

When two satellites see the same slick on the same day, that gives two finds. If people call both oil and they touch, they
become one incident. Its size is that of the satellite that saw more, so no area counts twice.

## If your satellite is a camera

A camera photographs sunlight. Oil shows in such a photo only at certain angles of the sun, and never at night or under
clouds. This detector cannot read photos at all: it looks for places that send back less radar. A camera satellite
would need a second detector, with example photos of real oil from that camera. That is a project of its own. Until
then, the backend keeps working with Sentinel-1.
