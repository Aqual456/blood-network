"""Demand models. Each takes history[series, day] ending the day BEFORE the forecast starts and
returns the next `h` days. They can only see what is passed in, so leakage is impossible by shape."""

import numpy as np

H = 7


def _dow_factor(y: np.ndarray, dow: np.ndarray, weeks: int = 12) -> np.ndarray:
    """National weekday pattern. Pooled, because one district's AB- demand is far too sparse to have its own."""
    n = min(y.shape[1] // 7 * 7, weeks * 7)
    total, d = y[:, -n:].sum(0), dow[-n:]
    f = np.array([total[d == k].mean() for k in range(7)])
    return f / f.mean() if f.mean() > 0 else np.ones(7)


def moving_average_7(y, dow, future):
    return np.repeat(y[:, -7:].mean(1, keepdims=True), len(future), 1)


def moving_average_28(y, dow, future):
    return np.repeat(y[:, -28:].mean(1, keepdims=True), len(future), 1)


def same_day_last_week(y, dow, future):
    return y[:, -7:][:, : len(future)].copy()


def weekday_average(y, dow, future):
    return y[:, -28:].mean(1, keepdims=True) * _dow_factor(y, dow)[future][None, :]


def pooled_weekday(y, dow, future, groups: int = 8, prior_days: float = 28):
    """Shrink each sparse series towards (district total x national share of that blood group).
    Series are ordered district-major, `groups` per district."""
    n = min(56, y.shape[1])
    own = y[:, -n:].sum(1).reshape(-1, groups)
    share = own.sum(0) / max(own.sum(), 1)
    prior = own.sum(1, keepdims=True) / n * share[None, :]
    level = (own + prior_days * prior) / (n + prior_days)
    return level.reshape(-1, 1) * _dow_factor(y, dow)[future][None, :]


def pooled_weekday_trend(y, dow, future):
    """The pooled model, moved along the national trend. Averages describe the middle of their
    window (about 28 days before the forecast week), so they lag whenever demand drifts. Damped by
    half and capped, because last month's drift is weak evidence about next week."""
    total = y.sum(0)
    recent, earlier = total[-28:].mean(), total[-56:-28].mean()
    drift = np.clip(recent / earlier, 0.8, 1.25) if earlier > 0 else 1.0
    n = min(56, y.shape[1])
    steps = (n / 2 + np.arange(1, len(future) + 1)) / 28  # in units of four weeks
    return pooled_weekday(y, dow, future) * (1 + 0.5 * (drift ** steps - 1))[None, :]


MODELS = {
    "7-day moving average": moving_average_7,
    "28-day moving average (baseline)": moving_average_28,
    "Same day last week": same_day_last_week,
    "28-day average with weekday pattern": weekday_average,
    "Pooled average with weekday pattern": pooled_weekday,
    "Pooled, weekday pattern and national trend": pooled_weekday_trend,
}
BASELINE = "28-day moving average (baseline)"


def scores(actual: np.ndarray, pred: np.ndarray) -> dict:
    e = pred - actual
    return {"mae": round(float(np.abs(e).mean()), 3), "rmse": round(float(np.sqrt((e**2).mean())), 3), "bias": round(float(e.mean()), 3)}


def national_pct(actual: np.ndarray, pred: np.ndarray) -> float:
    """Average error of the national daily total, in percent: where a weekday pattern shows."""
    a, p = actual.sum(1), pred.sum(1)
    return round(float((np.abs(p - a) / np.maximum(a, 1)).mean() * 100), 1)


def backtest(y: np.ndarray, dow: np.ndarray, folds: int = 12) -> dict:
    """Rolling origin: forecast a week, reveal it, move on. The FIRST half of the folds chooses the
    model; the second half, which played no part in that choice, gives the reported accuracy."""
    T = y.shape[1]
    folds = min(folds, (T - 56) // H)
    if folds < 4:
        raise ValueError("not enough history: at least 12 weeks are needed")
    origins = [T - H * k for k in range(folds, 0, -1)]
    daily = {m: np.stack([f(y[:, :o], dow[:o], dow[o : o + H]) for o in origins]) for m, f in MODELS.items()}
    seen = np.stack([y[:, o : o + H] for o in origins])
    pred, actual = {m: d.sum(2) for m, d in daily.items()}, seen.sum(2)  # weekly totals: what a planner acts on
    half = folds // 2
    chosen = min(MODELS, key=lambda m: np.abs(pred[m][:half] - actual[:half]).mean())
    # Variance grows with the mean (requests come in lots of 1-4 units); estimated on the choosing folds.
    p, a = pred[chosen][:half], actual[:half]
    phi = float(((a - p) ** 2).sum() / max(p.sum(), 1e-9))
    pt, at = pred[chosen][half:], actual[half:]
    sd = np.sqrt(phi * np.maximum(pt, 1e-9))
    inside = float(((at <= pt + 1.2816 * sd) & (at >= pt - 1.2816 * sd)).mean())
    return {"chosen": chosen, "dispersion": max(phi, 1.0), "folds": folds, "choosing_weeks": half, "test_weeks": folds - half,
            "models": {m: scores(at, pred[m][half:]) | {"daily_mae": scores(seen[half:], daily[m][half:])["mae"], "national_daily_error_pct": national_pct(seen[half:], daily[m][half:])} for m in MODELS}, "interval_80_coverage": round(inside, 3),
            "_pred": pt, "_actual": at}  # fmt: skip
