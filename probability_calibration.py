"""Leakage-safe probability calibration primitives.

Inputs must be an independently selected chronological calibration cohort.
Do not pass training or final-test rows, repeated checkpoints from the same game,
or outcomes that were not independently confirmed. This module never promotes
or activates a calibrator by itself.
"""
import math


CLASSES = ("over", "under", "push")


def _samples(probabilities, outcomes, min_samples):
    if len(probabilities) != len(outcomes):
        raise ValueError("probabilities and outcomes must have equal length")
    pairs = []
    for p, y in zip(probabilities, outcomes):
        if isinstance(p, bool) or not isinstance(p, (int, float)) or not math.isfinite(p) or not 0 <= p <= 1:
            continue
        if y not in (0, 1, False, True):
            continue
        pairs.append((float(p), int(y)))
    if len(pairs) < min_samples:
        return None, {"status": "insufficient_data", "samples": len(pairs), "minimum": min_samples}
    if len({y for _, y in pairs}) < 2:
        return None, {"status": "insufficient_class_variation", "samples": len(pairs), "minimum": min_samples}
    return pairs, None


def fit_isotonic(probabilities, outcomes, min_samples=200):
    """Pool-adjacent-violators fit for a binary probability."""
    pairs, error = _samples(probabilities, outcomes, min_samples)
    if error:
        return {"method": "isotonic", **error}
    blocks = []
    for p, y in sorted(pairs):
        blocks.append({"lower": p, "upper": p, "positive": float(y), "count": 1})
        while len(blocks) >= 2:
            left, right = blocks[-2], blocks[-1]
            if left["positive"] / left["count"] <= right["positive"] / right["count"]:
                break
            blocks[-2:] = [{
                "lower": left["lower"], "upper": right["upper"],
                "positive": left["positive"] + right["positive"],
                "count": left["count"] + right["count"],
            }]
    knots = [{"upper": b["upper"], "value": b["positive"] / b["count"], "count": b["count"]}
             for b in blocks]
    return {"method": "isotonic", "status": "ready", "samples": len(pairs), "knots": knots}


def apply_isotonic(model, probability):
    if model.get("status") != "ready" or model.get("method") != "isotonic":
        raise ValueError("Isotonic calibrator is not ready")
    p = min(1.0, max(0.0, float(probability)))
    for knot in model["knots"]:
        if p <= knot["upper"]:
            return knot["value"]
    return model["knots"][-1]["value"]


def _sigmoid(x):
    if x >= 0:
        z = math.exp(-min(x, 700))
        return 1 / (1 + z)
    z = math.exp(max(x, -700))
    return z / (1 + z)


def _logit(p):
    p = min(1 - 1e-6, max(1e-6, p))
    return math.log(p / (1 - p))


def fit_platt(probabilities, outcomes, min_samples=200, iterations=100, ridge=1e-6):
    """Newton-fit Platt scaling on logit(raw probability)."""
    pairs, error = _samples(probabilities, outcomes, min_samples)
    if error:
        return {"method": "platt", **error}
    xs = [_logit(p) for p, _ in pairs]
    ys = [y for _, y in pairs]
    a, b = 1.0, 0.0
    for _ in range(iterations):
        g_a = g_b = h_aa = h_ab = h_bb = 0.0
        for x, y in zip(xs, ys):
            q = _sigmoid(a*x+b)
            w = max(1e-9, q*(1-q))
            e = q-y
            g_a += e*x
            g_b += e
            h_aa += w*x*x
            h_ab += w*x
            h_bb += w
        g_a += ridge*a
        h_aa += ridge
        det = h_aa*h_bb-h_ab*h_ab
        if det <= 1e-12:
            return {"method": "platt", "status": "singular_fit", "samples": len(pairs)}
        da = (g_a*h_bb-g_b*h_ab)/det
        db = (g_b*h_aa-g_a*h_ab)/det
        a -= da
        b -= db
        if not math.isfinite(a) or not math.isfinite(b):
            return {"method": "platt", "status": "non_finite_fit", "samples": len(pairs)}
        if max(abs(da), abs(db)) < 1e-8:
            break
    return {"method": "platt", "status": "ready", "samples": len(pairs),
            "slope": a, "intercept": b}


def apply_platt(model, probability):
    if model.get("status") != "ready" or model.get("method") != "platt":
        raise ValueError("Platt calibrator is not ready")
    return _sigmoid(model["slope"]*_logit(float(probability))+model["intercept"])


def fit_multiclass(distributions, labels, method="isotonic", min_samples=200):
    """Fit one-vs-rest class calibrators; inference renormalizes all three classes."""
    if len(distributions) != len(labels):
        raise ValueError("distributions and labels must have equal length")
    if method not in ("isotonic", "platt"):
        raise ValueError("Unsupported calibration method")
    columns = [[], [], []]
    clean_labels = []
    for row, label in zip(distributions, labels):
        if (not isinstance(row, (list, tuple)) or len(row) != 3 or label not in (0, 1, 2)
                or any(isinstance(x, bool) or not isinstance(x, (int, float)) or
                       not math.isfinite(x) or x < 0 or x > 1 for x in row)
                or abs(sum(row)-1) > .002):
            continue
        clean_labels.append(label)
        for i in range(3):
            columns[i].append(float(row[i]))
    if len(clean_labels) < min_samples:
        return {"method": method, "status": "insufficient_data", "samples": len(clean_labels),
                "minimum": min_samples, "classes": list(CLASSES)}
    fit = fit_isotonic if method == "isotonic" else fit_platt
    models = [fit(columns[i], [int(y == i) for y in clean_labels], min_samples) for i in range(3)]
    if any(m.get("status") != "ready" for m in models):
        return {"method": method, "status": "class_fit_incomplete", "samples": len(clean_labels),
                "classes": list(CLASSES), "class_models": models}
    return {"method": method, "status": "ready", "samples": len(clean_labels),
            "classes": list(CLASSES), "class_models": models}


def apply_multiclass(model, distribution):
    if model.get("status") != "ready" or len(distribution) != 3:
        raise ValueError("Multiclass calibrator is not ready")
    apply = apply_isotonic if model["method"] == "isotonic" else apply_platt
    values = [apply(m, p) for m, p in zip(model["class_models"], distribution)]
    total = sum(values)
    if not math.isfinite(total) or total <= 0:
        raise ValueError("Calibrated probability mass is invalid")
    return [v/total for v in values]
