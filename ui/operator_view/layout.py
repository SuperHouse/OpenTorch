"""The zone tiles in the oven's own layout. The layout comes from Register (OvenInfo, after the
first profile sync). Until then the R350's own layout is used, the same as Register's
reflow/r350.py: the operator view must work before the first sync."""
from profiles.models import OvenInfo


def _row(row, zones):
    return [{'zone': zone, 'label': label, 'row': row, 'column': column, 'span': span}
            for zone, label, column, span in zones]


R350_LAYOUT = sorted(
    _row('top', [(1, 'T1', 1, 1), (3, 'T2', 2, 1), (5, 'T3', 3, 1), (7, 'T4', 4, 1), (9, 'Conv.', 5, 3)])
    + _row('bottom', [(2, 'B1', 1, 1), (4, 'B2', 2, 1), (6, 'B3', 3, 1), (8, 'B4', 4, 1),
                      (10, 'B5', 5, 1), (11, 'B6', 6, 1), (12, 'B7', 7, 1)]),
    key=lambda z: z['zone'])

# Line colours of the chart, as in the sketch: top zones in oranges, the convection zone in
# amber, bottom zones in blues. One colour per zone, so a line keeps its colour.
ZONE_COLORS = ['#9A3412', '#1E3A8A', '#C2410C', '#1D4ED8', '#EA580C', '#2563EB', '#FB923C',
               '#3B82F6', '#D97706', '#0369A1', '#0EA5E9', '#60A5FA']


def zone_tiles():
    """{'columns': n, 'top': [...], 'bottom': [...]}: one tile per zone with its grid place."""
    oven = OvenInfo.current()
    layout = oven.zone_layout if oven else R350_LAYOUT
    tiles = [{'zone': z['zone'], 'name': f"Z{z['zone']}", 'label': z['label'], 'row': z['row'],
              'column': z['column'], 'span': z['span'],
              'color': ZONE_COLORS[(z['zone'] - 1) % len(ZONE_COLORS)]} for z in layout]
    return {
        'columns': max(t['column'] + t['span'] - 1 for t in tiles),
        'top': sorted((t for t in tiles if t['row'] == 'top'), key=lambda t: t['column']),
        'bottom': sorted((t for t in tiles if t['row'] == 'bottom'), key=lambda t: t['column']),
    }
