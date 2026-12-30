// The chart of one session (oven_sessions/session_list.html): every zone's PV and the probes,
// in minutes from heat-on, with markers for heat-on, ready, each change and heat-off.
// The data is in <script id="session-data">:
//   {"zones": {"Z1": [[min, °C], ...]}, "probes": {"T1": [...]}, "colors": {"Z1": "#..."},
//    "markers": [[min, "Heat on"], ...], "setpoints": [SV of zone 1, ...],
//    "power": {"points": [[min, W], ...], "base_w": W} or null}
// Under it, the estimated power on the same time axis (issue #12).
(function () {
    var data = JSON.parse(document.getElementById('session-data').textContent);
    var canvas = document.getElementById('session-chart');
    if (!canvas || !window.Chart) {
        return;
    }
    var styles = getComputedStyle(document.body);
    var muted = styles.getPropertyValue('--cui-secondary-color').trim() || '#6c757d';
    var grid = styles.getPropertyValue('--cui-border-color-translucent').trim() || 'rgba(0,0,0,0.1)';

    // from operator.css, near white in dark mode
    var probeColor = getComputedStyle(canvas).getPropertyValue('--op-probe').trim() || '#111827';

    function points(list) {
        return list.map(function (p) { return {x: p[0], y: p[1]}; });
    }

    var datasets = Object.keys(data.zones).map(function (name) {
        var zone = parseInt(name.slice(1), 10);
        var sv = data.setpoints[zone - 1];
        return {
            label: name + (sv ? ' (SV ' + sv + ' °C)' : ' (off)'),
            data: points(data.zones[name]),
            borderColor: data.colors[name] || muted,
            borderWidth: 1.5,
            pointRadius: 0,
            tension: 0
        };
    });
    Object.keys(data.probes).forEach(function (name) {
        datasets.push({
            label: 'Probe ' + name,
            data: points(data.probes[name]),
            borderColor: probeColor,
            borderWidth: 2,
            pointRadius: 0,
            tension: 0
        });
    });

    // Both charts have the same time axis and the same plot area, so that they line up.
    var first = 0, last = 0;
    var lines = datasets.map(function (d) { return d.data; });
    if (data.power) lines.push(points(data.power.points));
    lines.forEach(function (line) {
        if (!line.length) return;
        first = Math.min(first, line[0].x);
        last = Math.max(last, line[line.length - 1].x);
    });
    function timeAxis() {
        return {
            type: 'linear',
            min: first,
            max: last || 1,
            // whole minutes only: a short session would get 0.05 min steps
            ticks: {color: muted, includeBounds: false, callback: function (v) { return Number.isInteger(v) ? v + ' min' : ''; }},
            grid: {color: grid},
            border: {display: false}
        };
    }
    function axisWidth(scale) { scale.width = 60; }

    // Vertical lines with a label at the top, for the events of the session.
    var markers = {
        id: 'markers',
        afterDatasetsDraw: function (chart) {
            var x = chart.scales.x, area = chart.chartArea, ctx = chart.ctx;
            ctx.save();
            ctx.font = '12px system-ui, sans-serif';
            ctx.fillStyle = muted;
            ctx.strokeStyle = muted;
            ctx.setLineDash([4, 3]);
            if (chart.canvas.id === 'power-chart') ctx.fillStyle = 'transparent';   // the labels are on the chart above
            data.markers.forEach(function (m) {
                var px = x.getPixelForValue(m[0]);
                if (px < area.left - 1 || px > area.right + 1) {
                    return;
                }
                ctx.beginPath();
                ctx.moveTo(px, area.top);
                ctx.lineTo(px, area.bottom);
                ctx.stroke();
                ctx.textAlign = px > area.right - 60 ? 'right' : 'left';
                ctx.fillText(m[1], px + (ctx.textAlign === 'right' ? -4 : 4), area.top + 12);
            });
            ctx.restore();
        }
    };

    new Chart(canvas, {
        type: 'line',
        data: {datasets: datasets},
        options: {
            responsive: true,
            maintainAspectRatio: false,
            animation: false,
            parsing: false,
            normalized: true,
            interaction: {mode: 'nearest', axis: 'x', intersect: false},
            plugins: {
                legend: {display: false},
                tooltip: {
                    callbacks: {
                        title: function (items) { return items.length ? items[0].parsed.x.toFixed(1) + ' min' : ''; },
                        label: function (item) { return item.dataset.label + ': ' + item.parsed.y + ' °C'; }
                    }
                }
            },
            scales: {
                x: timeAxis(),
                y: {
                    afterFit: axisWidth,
                    min: 0,
                    suggestedMax: 300,
                    ticks: {color: muted, callback: function (v) { return v + ' °C'; }},
                    grid: {color: grid},
                    border: {display: false}
                }
            }
        },
        plugins: [markers]
    });

    var powerCanvas = document.getElementById('power-chart');
    if (!powerCanvas || !data.power) {
        return;
    }
    var powerStyles = getComputedStyle(powerCanvas.parentNode);
    var lineColor = powerStyles.getPropertyValue('--power-line').trim();
    var baseColor = powerStyles.getPropertyValue('--power-base').trim();
    var baseW = data.power.base_w;
    var powerPoints = points(data.power.points);
    function watts(w) { return w < 1000 ? Math.round(w) + ' W' : (w / 1000).toFixed(1) + ' kW'; }
    var powerSets = [{
        label: 'Total', data: powerPoints, borderColor: lineColor, backgroundColor: lineColor + '26',
        borderWidth: 2, pointRadius: 0, stepped: 'before', fill: 'origin'
    }];
    if (baseW) {
        powerSets.push({
            label: 'Base load', data: powerPoints.map(function (p) { return {x: p.x, y: baseW}; }),
            borderColor: baseColor, backgroundColor: baseColor + '40', borderWidth: 2, pointRadius: 0, fill: 'origin'
        });
    }
    new Chart(powerCanvas, {
        type: 'line',
        data: {datasets: powerSets},
        options: {
            responsive: true,
            maintainAspectRatio: false,
            animation: false,
            parsing: false,
            normalized: true,
            interaction: {mode: 'index', intersect: false},
            plugins: {
                legend: {display: false},
                tooltip: {
                    callbacks: {
                        title: function (items) { return items.length ? items[0].parsed.x.toFixed(1) + ' min' : ''; },
                        label: function (item) { return item.dataset.label + ': ' + watts(item.parsed.y); }
                    }
                }
            },
            scales: {
                x: timeAxis(),
                y: {
                    afterFit: axisWidth,
                    min: 0,
                    suggestedMax: 1000,
                    ticks: {color: muted, maxTicksLimit: 6, callback: function (v) { return v / 1000 + ' kW'; }},
                    grid: {color: grid},
                    border: {display: false}
                }
            }
        },
        plugins: [markers]
    });
})();
