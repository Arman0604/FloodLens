"""Paired input changes and counts. Missing denominators stay null."""

from typing import Any

import numpy as np

VARIANTS = ("clean", "mask", "coarse", "shift")


def perturb(raw: Any, kind: str, seed: int) -> Any:
    if kind == "clean":
        return raw
    out = np.full_like(raw, np.nan)
    valid = np.isfinite(raw).all(axis=0)
    if kind == "shift":
        out[:, :, 1:] = raw[:, :, :-1]
    elif kind == "mask":
        y, x = np.nonzero(valid)
        rng = np.random.default_rng(seed)
        h, w = int(np.ptp(y)) + 1, int(np.ptp(x)) + 1
        a, b = max(1, round(h * 0.1**0.5)), max(1, round(w * 0.1**0.5))
        row, col = int(y.min()) + rng.integers(h - a + 1), int(x.min()) + rng.integers(w - b + 1)
        out[:] = raw
        out[:, row : row + a, col : col + b] = np.nan
    elif kind == "coarse":
        _, h, w = raw.shape
        padded = np.pad(raw, ((0, 0), (0, h % 2), (0, w % 2)), constant_values=np.nan)
        blocks = padded.reshape(2, (h + 1) // 2, 2, (w + 1) // 2, 2)
        counts = np.isfinite(blocks).sum(axis=(2, 4))
        mean = np.nansum(blocks, axis=(2, 4)) / np.maximum(counts, 1)
        out[:] = mean.repeat(2, 1).repeat(2, 2)[:, :h, :w]
    else:
        raise ValueError("Unknown radar perturbation")
    out[:, ~valid] = np.nan
    return out


def ratio(n: int, d: int) -> float | None:
    return n / d if d else None


def counts(tp: int, fp: int, fn: int, total: int) -> dict[str, Any]:
    return dict(
        tp=tp,
        fp=fp,
        fn=fn,
        tn=total - tp - fp - fn,
        total=total,
        iou=ratio(tp, tp + fp + fn),
        precision=ratio(tp, tp + fp),
        recall=ratio(tp, tp + fn),
        f1=ratio(2 * tp, 2 * tp + fp + fn),
    )


def water(pred: Any, truth: Any, mask: Any) -> dict[str, Any]:
    a, b = pred[mask], truth[mask] == 1
    return counts(int((a & b).sum()), int((a & ~b).sum()), int((~a & b).sum()), len(a))


States = dict[str, bool | None]


def compare(ref: States, pred: States, subset: set[str] | None = None) -> dict[str, Any]:
    known = {k for k, v in ref.items() if v is not None and pred[k] is not None}
    if subset is not None:
        known &= subset
    yes = {k for k in known if ref[k]}
    actual = {k for k in known if pred[k]}
    missed, extra = yes - actual, actual - yes
    return dict(
        **counts(len(yes & actual), len(extra), len(missed), len(known)),
        false_rate=ratio(len(extra), len(known - yes)),
        missed_rate=ratio(len(missed), len(yes)),
        reference_positive=sum(v is True for v in ref.values()),
        reference_negative=sum(v is False for v in ref.values()),
        reference_unknown=sum(v is None for v in ref.values()),
        unknown_by_reference={
            label: sum(v is state and pred[k] is None for k, v in ref.items())
            for label, state in [("positive", True), ("negative", False), ("unknown", None)]
        },
        predicted_unknown=sum(v is None for v in pred.values()),
        missed=sorted(missed),
        extra=sorted(extra),
    )


def transitions(ref: States, before: States, after: States) -> dict[str, Any]:
    valid = {
        k for k in ref if ref[k] is not None and before[k] is not None and after[k] is not None
    }
    old = {k for k in valid if before[k] != ref[k]}
    new = {k for k in valid if after[k] != ref[k]}
    return dict(
        recurring=sorted(old & new),
        fixed=sorted(old - new),
        introduced=sorted(new - old),
        unchanged_correct=len(valid - (old | new)),
        noncomparable=len(ref) - len(valid),
        newly_unknown=sorted(k for k in ref if before[k] is not None and after[k] is None),
        newly_known=sorted(k for k in ref if before[k] is None and after[k] is not None),
    )
