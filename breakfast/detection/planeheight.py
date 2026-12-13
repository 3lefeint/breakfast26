"""The plane height of the calibration, estimated from the darts that are counted.

The calibration is fitted on the wires; the point of a dart sits in the board surface below them. Each camera sees a dart point
moved towards itself by the plane height times cot(elevation) (see `BoardModel.view_shift`). The height that brings the points of the
cameras closest together, over many darts, is the estimate.
"""
import math
import statistics
from collections import deque

import numpy as np

MIN_CAMS = 3                # a dart counts for the estimate when this many cameras put a tip on it
EVERY = 50                  # a new estimate after this many such darts
WINDOW = 200                # from the last this many such darts
MAX_SPREAD_MM = 15.0        # a dart whose camera points lie farther apart has a wrong tip, not a height to learn from
HEIGHTS = np.round(np.arange(0.0, 2.0001, 0.05), 2)


def sample(model, tips):
    """(points on the plane, shift per mm of height) of the tips of one dart (camera -> pixel), or None if it does not count."""
    if len(tips) < MIN_CAMS:
        return None
    a = np.array([model.to_board(c, *px) for c, px in tips.items()], dtype=float)
    d = np.array([model.view_shift(c, *px) for c, px in tips.items()], dtype=float)
    return a, d


def spread(a, d, h):
    p = a + h * d
    return max(math.dist(p[i], p[j]) for i in range(len(p)) for j in range(i + 1, len(p)))


def estimate(samples):
    """The height (mm) whose median spread of the camera points over `samples` is smallest; None without samples."""
    use = [(a, d) for a, d in samples if spread(a, d, 0.0) <= MAX_SPREAD_MM]
    if not use:
        return None
    cost = [statistics.median(spread(a, d, h) for a, d in use) for h in HEIGHTS]
    return float(HEIGHTS[int(np.argmin(cost))])


class Estimator:
    """Collects the darts and gives a new estimate every `EVERY` darts with `MIN_CAMS` cameras."""

    def __init__(self):
        self.samples = deque(maxlen=WINDOW)
        self.new = 0

    def reset(self):
        self.samples.clear()
        self.new = 0

    def add(self, model, tips):
        """Take a counted dart (camera -> tip pixel in `model`'s pictures). Returns a new estimate when one is due, else None."""
        s = sample(model, tips)
        if s is None:
            return None
        self.samples.append(s)
        self.new += 1
        if self.new < EVERY:
            return None
        self.new = 0
        return estimate(self.samples)
