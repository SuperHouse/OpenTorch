"""Estimated power and energy (issue #12). The cards report no current, only the heater output
in % (OUT), so the power of a zone is OUT x its rating in Settings, and the base load (blowers,
belt drive, electronics) is one fixed figure. static/js/opbar.js does the same sum for the live
figure in the top bar.

OUT is the card's calculated PID output and keeps changing after heat-off, so a zone counts
only while the session heats, and only if the session runs it (SV above 0)."""
import csv
from dataclasses import dataclass, field
from decimal import Decimal


CHART_POINTS = 600      # most points of the power chart: more than it has pixels


def price_text(price):
    """'0.32', '0.3245' or '2.00': no zeros after the cents."""
    text = f'{price:.4f}'
    return text[:-2] + text[-2:].rstrip('0')


@dataclass
class Energy:
    heaters_kwh: float
    base_kwh: float
    base_w: int = 0
    # [[minutes from heat-on, W]]: the total power (heaters and base load), each value until the
    # next point
    points: list = field(default_factory=list)
    steps: list = field(default_factory=list)       # [(elapsed_s, W of the heaters from then on)]
    on_s: float = 0         # elapsed_s at heat-on and at the end of the log
    end_s: float = 0

    @property
    def total_kwh(self):
        return self.heaters_kwh + self.base_kwh

    def cost(self, prices, at):
        """(dollars, [the prices used]) of a session, or (None, []) when a part of it has no
        price. prices: [(from: datetime or None, price or None)], oldest first. at: gives the
        time of an elapsed_s (Session.at), so each part of the session gets the price of its
        own time."""
        start, end = at(self.on_s), at(self.end_s)
        dollars, used = Decimal(0), []
        froms = [f for f, _ in prices[1:]] + [None]
        for (since, price), until in zip(prices, froms):
            a = start if since is None else max(since, start)
            b = end if until is None else min(until, end)
            if b <= a and not (a == b == start == end):
                continue
            if price is None:
                return None, []
            dollars += Decimal(str(self.kwh_between(self.on_s + (a - start).total_seconds(),
                                                    self.on_s + (b - start).total_seconds()))) * price
            if price not in used:
                used.append(price)
        if not used or (prices[0][0] is not None and prices[0][0] > start):
            return None, []
        return dollars, used

    def kwh_between(self, a, b):
        """The energy from elapsed_s a to b, heaters and base load."""
        joules = sum(w * max(0, min(t2, b) - max(t1, a))
                     for (t1, w), (t2, _) in zip(self.steps, self.steps[1:]))
        return (joules + self.base_w * (b - a)) / 3.6e6


def session_energy(path, record, zone_watts, base_w):
    """The Energy of a session, or None if its log cannot be read.

    path: the CSV log. record: the session record's data. zone_watts: {'Z1': W}. The heaters
    count from heat-on to heat-off, each reading until the zone's next one. The base load counts
    from heat-on to the end of the log, so with the cool-down. For a session that still runs,
    both count up to the last row."""
    on_s, off_s = record['heat_on_s'], record.get('heat_off_s')
    setpoints = (record.get('profile') or {}).get('setpoints') or []
    watts = {f'Z{n}': zone_watts.get(f'Z{n}', 0) for n, sv in enumerate(setpoints, 1) if sv}
    last = {}           # zone -> W
    steps = []          # (elapsed_s, W of all heaters from then on)
    end = on_s
    try:
        with open(path, newline='') as f:
            for row in csv.DictReader(f):
                try:
                    t = float(row['elapsed_s'])
                except (KeyError, TypeError, ValueError):
                    continue
                end = max(end, t)
                zone = row.get('device')
                if zone not in watts or t < on_s or (off_s is not None and t > off_s):
                    continue
                try:
                    w = min(max(float(row['out']), 0), 100) / 100 * watts[zone]
                except (KeyError, TypeError, ValueError):
                    continue        # a missed read: the last output goes on
                last[zone] = w
                steps.append((t, sum(last.values())))
    except OSError:
        return None
    heat_end = end if off_s is None else off_s
    steps.append((heat_end, 0))
    joules = sum(w * (t2 - t1) for (t1, w), (t2, _) in zip(steps, steps[1:]))
    return Energy(joules / 3.6e6, base_w * (end - on_s) / 3.6e6, base_w,
                  _power_points(steps, on_s, end, base_w), steps, on_s, end)


def _power_points(steps, on_s, end, base_w):
    """Each point is the mean power of its slice of time, so a zone that switches on and off
    quickly keeps its true share in a long session, and the area is the energy."""
    if end <= on_s:
        return []
    width = max((end - on_s) / CHART_POINTS, 5)     # s; a poll round takes about 2.5 s
    joules = [0.0] * (int((end - on_s) / width) + 1)
    n = 0
    for (t1, w), (t2, _) in zip(steps, steps[1:]):
        while t1 < t2:
            # n only goes up: int(t1 / width) can fall one slice short at an edge
            while n < len(joules) - 1 and on_s + (n + 1) * width <= t1:
                n += 1
            stop = t2 if n == len(joules) - 1 else min(t2, on_s + (n + 1) * width)
            joules[n] += w * (stop - t1)
            t1 = stop
    points = []
    for n, j in enumerate(joules):
        seconds = min(width, end - on_s - n * width)
        if seconds > 0.01:
            points.append([round(n * width / 60, 3), round(j / seconds + base_w)])
    # the last value goes on to the end of the log
    points.append([round((end - on_s) / 60, 3), points[-1][1]])
    return points
