"""Train and evaluate two linear heads on frozen features. No application data is used."""
import json
import sys
from pathlib import Path

import numpy as np
from sklearn.linear_model import LogisticRegression, Ridge
from threadpoolctl import threadpool_limits

HERE = Path(__file__).resolve().parent


def read_data(folder):
    seen = set()
    rows = []
    # Keep each exact duplicate in just one split, preferring the held-out set.
    for part in ('test', 'weather', 'train'):
        for path in sorted(folder.glob(part + '*.npz')):
            with np.load(path, allow_pickle=False) as d:
                for key, x, area, source in zip(d['keys'], d['x'], d['areas'], d['groups']):
                    if key in seen:
                        continue
                    seen.add(key)
                    bucket = int(key[8:16], 16) % 100
                    split = 'test' if part == 'test' or (part == 'weather' and bucket < 20) else (
                        'validation' if 20 <= bucket < 35 else 'train')
                    rows.append((split, x, area, source))
    return tuple(np.array(col) for col in zip(*rows))


def performance(y, predictions):
    tp = int((y & predictions).sum())
    fp = int((~y & predictions).sum())
    fn = int((y & ~predictions).sum())
    tn = int((~y & ~predictions).sum())
    return dict(tp=tp, fp=fp, fn=fn, tn=tn, precision=round(tp/max(tp+fp, 1), 4),
                recall=round(tp/max(tp+fn, 1), 4), f1=round(2*tp/max(2*tp+fn+fp, 1), 4))


def train(folder):
    split, x, area, group = read_data(folder)
    y = area > 0
    fit, val, test = [split == part for part in ('train', 'validation', 'test')]
    sun = np.isin(group, ['shine', 'sunrise'])
    print('Samples', len(x), 'training positives', y[fit].sum(), flush=True)
    best = None
    for regularization in [0.003, 0.01, 0.05, 0.2]:
        clf = LogisticRegression(alpha=1/regularization, max_iter=600).fit(
            x[fit], y[fit], sample_weight=np.where(sun[fit], 2., 1.))
        scores = clf.decision_function(x)
        for threshold in np.arange(-0.5, 4.1, 0.1):
            flagged = scores >= threshold
            validation = performance(y[val], flagged[val])
            if any(flagged[val & sun]) or validation['fp'] > 0.03 * (~y[val]).sum():
                continue
            if best is None or validation['f1'] > best[0]:
                best = validation['f1'], clf, threshold, flagged, validation
    if best is None:
        raise ValueError('No operating point met the validation constraints')
    _, clf, threshold, flagged, validation = best
    # Approximate the log of the annotated frame fraction, never physical area.
    regression = Ridge(alpha=500., solver='cholesky').fit(x[fit & y].astype(float), np.log(area[fit & y]))
    cuts = [0.01, 0.10]
    measured = test & y & flagged
    correct = np.digitize(np.exp(regression.predict(x[measured])), cuts) == np.digitize(area[measured], cuts)
    metrics = {
        'train': int(fit.sum()), 'validation': int(val.sum()), 'test': int(test.sum()),
        'validation_results': validation, 'held_out': performance(y[test], flagged[test]),
        'dfire_only': performance(y[test & (group == 'dfire')], flagged[test & (group == 'dfire')]),
        'sunrise_and_shine': int((test & sun).sum()), 'sun_false_flags': int((test & sun & flagged).sum()),
        'size_correct_on_true_positives': int(correct.sum()), 'size_evaluated': len(correct),
        'regularization_C': 1/clf.alpha, 'threshold_logit': round(float(threshold), 4),
    }
    print(json.dumps(metrics, indent=2))
    np.savez(HERE / 'flame.npz', detection=clf.coef_[0].astype(np.float32),
             bias=clf.intercept_[0] - threshold, extent=regression.coef_.astype(np.float32),
             offset=regression.intercept_, cuts=cuts)
    (HERE / 'metrics.json').write_text(json.dumps(metrics, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    with threadpool_limits(limits=3):
        train(Path(sys.argv[1]))
