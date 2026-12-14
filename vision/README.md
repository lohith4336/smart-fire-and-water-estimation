# FireSense visual review

The app loads the included model locally on the first report with an attachment. No training or remote inference is required to start FireSense. The station dashboard shows the result on the individual report. Reports with no media, a negative result, or an unavailable model can still be submitted. Only station users can see the analysis of their own reports.

## Scope

- The model looks for visible flames. Smoke-only images count as negative examples for this specific task. A negative result cannot exclude an emergency.
- Small, Medium and Large describe estimated **image coverage**. The training target is the sum of annotated fire bounding-box areas divided by frame area and clipped at 100%. Small is below 1%, Medium from 1% to below 10%, Large at least 10%. Camera distance, framing and overlapping boxes can substantially change the result. These are project display categories.
- Video review samples up to five frames. At least half must flag for a positive signal. With unknown frame counts it samples the beginning of the clip. The trend compares the first and last pair of frames. A consistent increase or decrease of at least twofold across these pairs allows a one-step extrapolation of apparent image coverage. This heuristic has no temporal validation. Smoke, zooming, lighting and camera movement can change image coverage.
- There are no ground-truth labels for future spread, physical dimensions or staffing. The app leaves those decisions to station staff. The model cannot dispatch resources, reject reports, or set priority.

## Held-out evaluation

The run used 4,856 training, 888 validation and 2,094 test images. After training, the detector found 411 of 476 labelled positives and incorrectly flagged 59 of 1,618 negatives. Precision was 87.45% and recall was 86.34%. Zero of 121 held-out sunrise and shine photos were flagged. Sunlight can still cause false positives. Among 411 correctly flagged images, the predicted coverage band matched the annotation band on 294 (71.5%). See [metrics.json](metrics.json).

These figures describe the sampled image files. The test set includes 228 extra weather negatives. The raw D-Fire subset scores are also provided. Exact image-byte duplicates were removed, prioritizing held-out samples. Correlated scenes, similar images and domain bias can remain. These tests do not establish safety or real-world performance in India. No user reports contributed to training.

## Model and data sources

1. [ONNX Model Zoo MobileNetV2](https://github.com/onnx/models/tree/main/validated/vision/classification/mobilenet) supplies the frozen ImageNet feature extractor. The included ONNX graph was shortened at tensor 463, before global pooling, from mobilenetv2-12.onnx. Its [Apache 2.0 license](LICENSE-mobilenet.txt) is included. FireSense uses spatial feature means and scaled maxima to train a logistic classifier and a separate ridge regressor for log frame coverage.
2. [D-Fire, GAIA](https://github.com/gaia-solutions-on-demand/DFireDataset) by de Venâncio, Lisboa and Barbosa, via the [badsaarow parquet mirror](https://huggingface.co/datasets/badsaarow/d-fire). Class 1 supplies fire boxes. The extraction used the training shards 0, 2, 4, 5, 7 and 8 and all three test shards, sampled deterministically at 42%.
3. Gbeminiyi Ajayi, [Multi-class Weather Dataset for Image Classification](https://doi.org/10.17632/4drtyfjtfy.1), 2018, via the [PerceptiLabs Weather Analysis copy](https://github.com/PerceptiLabs/Weather-Analysis), CC BY 4.0. Weather scenes supply additional negative examples. Sunrise and shine examples have double training weight.

## Reproducing the run

Use Python 3.12 and the pinned training dependencies in a separate environment. From the FireSense directory, run the following in PowerShell. Allow about 3 GB of working storage. The command downloads the public model and selected datasets into a separate cache. The application does not serve that directory.

```powershell
.\.venv\Scripts\python.exe -m venv .train
.\.train\Scripts\python.exe -m pip install -r vision\requirements-training.txt
$cache = Join-Path $env:LOCALAPPDATA "FireSense-training"
.\.train\Scripts\python.exe vision\prepare.py $cache
.\.train\Scripts\python.exe vision\train.py $cache
```

The training command replaces flame.npz and metrics.json. Restart the app after changing models. For a different set of inputs or feature extractor, use a new cache folder. The validation run chooses regularization and a decision threshold by F1, subject to zero flags on validation sunrise/shine examples and at most 3% false positives on validation negatives. No test samples are used in that selection.
