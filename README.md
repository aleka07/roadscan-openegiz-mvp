# RoadScan MVP for OpenEgiz

RoadScan MVP is a local pavement-crack detection demo. It downloads six real
images from the CrackForest Dataset, detects dark linear structures, compares
the predicted masks with the reference segmentation, and prepares a structured
payload for OpenEgiz or Eclipse Ditto.

The detector is a classical computer-vision baseline, not a trained neural
network or a production road-inspection system.

## Data source

The default experiment uses samples `001` through `006` from the public
[CrackForest Dataset](https://github.com/cuilimeng/CrackForest-dataset). Each
sample has a 480 x 320 pavement image and a reference `.seg` mask. CrackForest
permits use for non-commercial research only. The dataset files are downloaded
from the original repository when the experiment runs and are not redistributed
in this repository.

The reference masks are used only to calculate evaluation metrics after
inference. They are not used to find cracks.

## Method

For each image, the detector:

1. converts RGB pixels to grayscale;
2. applies small and large Gaussian blurs;
3. subtracts the local background to enhance dark linear structures;
4. applies an adaptive threshold based on the 94.2 percentile;
5. removes small connected components and retains line-like regions;
6. exports a binary mask, bounding boxes, confidence and severity indicators;
7. calculates precision, recall, F1 and IoU against the reference mask.

The OpenEgiz adapter converts the latest scan into a Ditto-compatible feature
update containing scanner state, aggregate metrics, defects and road segments.

## Reproduce the experiment

Python 3.10 or newer is required.

```bash
git clone https://github.com/aleka07/roadscan-openegiz-mvp.git
cd roadscan-openegiz-mvp
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -r requirements.txt
python3 model/crack_detector.py --batch
```

The first run downloads the six CrackForest samples. Generated files are saved
under `data/` and `static/results/`. Git ignores these directories because they
contain third-party data and local run output.

The reference run performed on 6 May 2026 produced:

| Metric | Value |
| --- | ---: |
| Images | 6 |
| Crack candidates | 94 |
| Mean precision | 0.5945 |
| Mean recall | 0.6263 |
| Mean F1 | 0.5852 |
| Mean IoU | 0.4197 |

These numbers describe this baseline on six samples. They are not a claim of
city-scale operational accuracy.

## Run the review interface

After installing the dependencies:

```bash
python3 server.py
```

Open <http://127.0.0.1:8765>. Use the processing action to download the samples,
run the detector and populate the review screen.

## Export an OpenEgiz payload

After a scan has been stored by the web application:

```bash
python3 openegiz_adapter.py
python3 openegiz_adapter.py --out data/openegiz-roadscan-payload.json
```

The feature contract is documented in
[`docs/openegiz-roadscan-contract.md`](docs/openegiz-roadscan-contract.md).

MQTT publishing is optional. The endpoint accepts a broker host and port from
the request. No broker credentials or private OpenEgiz configuration are stored
in this repository.

## Project structure

```text
model/crack_detector.py          Crack detection and metric calculation
server.py                        Local HTTP server and JSON API
openegiz_adapter.py              Ditto-compatible payload export
static/                          Review interface
docs/openegiz-roadscan-contract.md
requirements.txt
```
