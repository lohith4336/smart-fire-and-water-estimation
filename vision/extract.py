"""Cache MobileNet features from local D-Fire parquet shards and weather.zip."""
import argparse
import hashlib
import time
import zipfile
from pathlib import Path

import cv2
import numpy as np
import pyarrow.parquet as parquet

from features import backbone, features


def samples(source):
    if source.suffix == ".zip":
        with zipfile.ZipFile(source) as file:
            for name in sorted(file.namelist()):
                if name.endswith(".jpeg"):
                    yield name, file.read(name), 0.0, Path(name).parent.name
    else:
        for batch in parquet.ParquetFile(source).iter_batches(batch_size=32):
            for row in batch.to_pylist():
                boxes = [line.split() for line in row["label"].splitlines()]
                # D-Fire stores YOLO boxes as class, centre x, centre y, width, height.
                area = sum(float(b[3]) * float(b[4]) for b in boxes if b and b[0] == '1')
                yield row['filename'], row['image']['bytes'], min(1., area), 'dfire'


def extract(source, net, fraction):
    target = source.with_suffix('.npz')
    if target.exists():
        return
    start = time.monotonic()
    items = []
    seen = set()
    for name, data, area, group in samples(source):
        key = hashlib.sha256(data).hexdigest()
        if key in seen or (group == 'dfire' and int(key[:8], 16) / 2**32 >= fraction):
            continue
        seen.add(key)
        img = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            continue
        items.append((features(net, img), key, area, group, name))
        if len(items) % 250 == 0:
            print(source.stem, len(items), round(time.monotonic() - start, 1), 'seconds', flush=True)
    x, keys, areas, groups, names = zip(*items)
    np.savez(target, x=x, keys=keys, areas=areas, groups=groups, names=names)
    print(source.stem, 'complete', len(areas), sum(a > 0 for a in areas), 'fire', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('sources', type=Path, nargs='+')
    parser.add_argument('--fraction', type=float, default=1.0)
    args = parser.parse_args()
    cv2.setNumThreads(3)
    model = backbone()
    for path in args.sources:
        extract(path, model, args.fraction)
