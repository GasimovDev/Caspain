# How the AI was trained

These scripts made three files of the server, in [`src/detection/`](../KazakhAI_ML_Gemini/src/detection): the network for
colour photos, the network for radar images, and `normal_maps.tif`, which says how much chlorophyll and mud is normal in each month.
The server does not need this folder. It is here so that everything can be checked and made again.

The results are in [the plan of the AI](../docs/superpowers/plans/2026-12-29-pollution-ai.md#result).

## Rules

- **Learn, tune, exam.** Every image belongs to one of three lists. The network learns from `learn`, settings are chosen on
  `tune`, and `exam` is looked at once, at the end. Radar images less than 20 km from each other are always in the same list.
- **One exception: Oil Rocks.** It is the only place in the Caspian where we found films on photos, so its windows are in both
  lists, from different days. How well the network finds oil in photos was therefore tested on days it never saw, but not on
  another place of the Caspian. The public exam has other places.
- **A network only does what it proved it can do.** What came out of that is below, under "What the networks may do".
- **Images of the Caspian count most.** Public images come from other seas. So 100 windows of the Caspian were chosen and
  outlined by hand for this project. One person of the team has checked the six windows with oil and found them right. The
  other outlines are the judgement of one AI.
- **Then learn from ordinary images.** The public images show few small clouds, contrails and shallow bays. So each network is
  trained a second time, with ordinary images of the Caspian in which nobody sees oil. In them it only learns what is not oil.
- **But not only without oil.** Our images look a little different from the public ones, because we process them ourselves.
  When all of ours were without oil, the radar network learned to say "no oil" for anything that looks like ours, and
  still passed the public exam. So half of the ordinary radar pieces now get a real slick from a public image pasted in. After
  each training, look at places in the Caspian where oil is likely.

## What the networks may do

- **`photo-net-1` finds algae, and tells mud and clean water apart. It does not report oil.** On the public exam it was good
  at oil (F1 0.94, where 1 is perfect), and on 40 windows of the Caspian it made no false one. But in whole photos of the
  Caspian that it had never seen, most of its large oil finds were natural films in the glare of the sun. So it was exported
  without `oil_from`, the limit above which it may report oil. Its algae only count where the water is normally clear.
- **`radar-net-1` gives a second opinion. The fixed rules find the dark places.** On the public exam it beat the rules: 93%
  of the oil against 88%, and 4% of the look-alikes taken for oil against 13%. On 24 images of the Caspian that were counted
  by hand it did not: 74 finds against 69, with 4 of the 6 likely ones.
- **Agreeing** means that on at least 20% of a find the network sees oil with a chance of 0.5 or more. On the public exam it
  agreed with 99% of the right finds of the rules and with 21% of the wrong ones. In the counted images of the Caspian it
  agreed with all 6 likely finds and with 24 of the other 63. But of the four pieces of the spill of August 2025 it only
  agreed with one. So it helps to choose what to look at first, and it never hides a find or changes how sure the type is.

## What is here

| File | What it does |
| :--- | :--- |
| `fetch_radar.py` | Downloads the labelled radar images (87 GB) and keeps them at 40 m (2.5 GB) |
| `split.py` | Deals the radar images out to the lists, into `sets/radar.csv` |
| `fetch_photos.py` | Downloads the bands of the labelled photos from the archive of Sentinel-2 |
| `caspian/choose.py` | Chooses the 100 windows of the Caspian and downloads them, into `caspian/windows.csv` |
| `caspian/labels.py` | Writes our outlines of these windows, into `caspian/masks/` and `caspian/labels.csv` |
| `caspian/make_pictures.py` | Makes a PDF and a table with which two people check these outlines. `caspian/pages.csv` says which page is which window |
| `caspian/checks.csv` | Which of these outlines a person has checked |
| `caspian/ordinary.py` | Downloads pieces of ordinary, mostly cloudy photos of the Caspian without oil, from `caspian/ordinary.csv` |
| `photos/train.py`, `photos/score.py` | Train the network for photos, and show how good it is |
| `radar/ordinary.py` | Downloads ordinary radar images of the Caspian, from `sets/radar-ordinary.csv` |
| `radar/train.py`, `radar/compare.py` | Train the network for radar images, and compare it with the fixed rules |
| `maps/history.py`, `maps/normal.py` | Download the daily maps of two years, and work out what is normal |
| `export.py` | Turns a trained network into the file that the server uses |

## Make them again

You need Python 3.11, about 12 GB of disk, 8 GB of memory and a day, mostly for the downloads. A graphics card is not needed.

```bash
pip install -r requirements.txt
D=data                                                # a folder outside of the repo

python fetch_photos.py $D/mados                       # about an hour
python caspian/choose.py $D/caspian                   # about an hour
python photos/train.py $D/mados $D/caspian $D/photo-first.pt 40
python caspian/ordinary.py $D/ordinary-photos         # about an hour
python photos/train.py $D/mados $D/caspian $D/photo.pt 25 4 1 $D/ordinary-photos $D/photo-first.pt
python photos/score.py $D/mados $D/caspian $D/photo.pt tune

for kind in oil lookalike plain; do python fetch_radar.py $kind $D/radar; done      # two hours or more
python split.py $D/radar
python radar/train.py $D/radar $D/masks $D/radar-first.pt 60 # masks: the folder Mask_oil from the same record as the oil images
python radar/ordinary.py $D/ordinary-radar            # about 3,000 units of Copernicus, needs its login
python radar/train.py $D/radar $D/masks $D/radar.pt 25 4 1 $D/ordinary-radar $D/radar-first.pt

python maps/history.py $D/maps                        # about 80 units of Copernicus, needs its login
python maps/normal.py $D/maps

python export.py photo $D/photo.pt photo.onnx photo-net-1 algae_from=0.8
python export.py radar $D/radar.pt radar.onnx radar-net-1 oil_from=0.5
```

The tests run one file at a time, for example `python -m pytest tests/test_radar.py`.

Give a new network a new name, and put its checksum into `CHECKSUMS` in
[`network.py`](../KazakhAI_ML_Gemini/src/detection/network.py). A server never uses a file with another checksum.
Two trainings never give the same file, because the order of the calculations changes.

## Whose images these are

All are published under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). We changed them: they were shrunk, and the
labels were put together into fewer kinds.

- **MADOS**, [zenodo.org/records/10664073](https://zenodo.org/records/10664073): 174 scenes of Sentinel-2 with oil, algae, mud,
  ships and more. K. Kikaki, I. Kakogeorgiou, I. Hoteit, K. Karantzalos.
- **Radar images with oil**, [zenodo.org/records/8346860](https://zenodo.org/records/8346860), and **look-alikes and plain sea**,
  [zenodo.org/records/8253899](https://zenodo.org/records/8253899): R. Trujillo-Acatitla, J. Tuxpan-Vargas, C. Ovando-Vázquez,
  E. Monterrubio-Martínez.
- **Windows of the Caspian and daily maps**: contain modified Copernicus Sentinel data of 2025 and 2026.
