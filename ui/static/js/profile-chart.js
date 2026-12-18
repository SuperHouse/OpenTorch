// The target curve of a paste profile (profiles/profile_list.html), with the liquidus line.
// The data is in <script id="target-data">: {"points": [{x, y, label}], "liquidus": 217}.
(function () {
    var data = JSON.parse(document.getElementById('target-data').textContent);
    var canvas = document.getElementById('target-chart');
    if (!canvas || !window.Chart) {
        return;
    }
    var styles = getComputedStyle(document.body);
    var text = styles.getPropertyValue('--cui-body-color').trim() || '#212529';
    var muted = styles.getPropertyValue('--cui-secondary-color').trim() || '#6c757d';
    var grid = styles.getPropertyValue('--cui-border-color-translucent').trim() || 'rgba(0,0,0,0.1)';
    var curve = '#D9480F';      // Torch orange, as in media/zone-positions.svg
    var lastX = data.points[data.points.length - 1].x;

    // The liquidus label, at the left end of its line, where the curve is still below it.
    var liquidusLabel = {
        id: 'liquidusLabel',
        afterDatasetsDraw: function (chart) {
            var y = chart.scales.y.getPixelForValue(data.liquidus);
            var ctx = chart.ctx;
            ctx.save();
            ctx.fillStyle = muted;
            ctx.font = '12px system-ui, sans-serif';
            ctx.textAlign = 'left';
            ctx.fillText('Liquidus ' + data.liquidus + ' °C', chart.chartArea.left + 6, y - 6);
            ctx.restore();
        }
    };

    new Chart(canvas, {
        type: 'line',
        data: {
            datasets: [
                {
                    label: 'Target',
                    data: data.points,
                    borderColor: curve,
                    backgroundColor: curve,
                    borderWidth: 2,
                    pointRadius: 4,
                    pointHoverRadius: 6,
                    pointBorderColor: '#fff',
                    pointBorderWidth: 2,
                    tension: 0
                },
                {
                    label: 'Liquidus',
                    data: [{x: 0, y: data.liquidus}, {x: lastX, y: data.liquidus}],
                    borderColor: muted,
                    borderWidth: 1.5,
                    borderDash: [5, 4],
                    pointRadius: 0,
                    pointHitRadius: 0
                }
            ]
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            animation: false,
            interaction: {mode: 'nearest', intersect: false, axis: 'x'},
            plugins: {
                legend: {display: false},
                tooltip: {
                    filter: function (item) { return item.datasetIndex === 0; },
                    displayColors: false,
                    callbacks: {
                        title: function (items) { return items[0].raw.label; },
                        label: function (item) { return item.raw.x + ' s, ' + item.raw.y + ' °C'; }
                    }
                }
            },
            scales: {
                x: {
                    type: 'linear',
                    min: 0,
                    max: lastX,
                    title: {display: true, text: 'Time (s)', color: muted},
                    ticks: {color: muted},
                    grid: {color: grid},
                    border: {display: false}
                },
                y: {
                    min: 0,
                    suggestedMax: Math.max.apply(null, data.points.map(function (p) { return p.y; }).concat([data.liquidus])) + 20,
                    title: {display: true, text: '°C', color: muted},
                    ticks: {color: muted},
                    grid: {color: grid},
                    border: {display: false}
                }
            }
        },
        plugins: [liquidusLabel]
    });
})();
