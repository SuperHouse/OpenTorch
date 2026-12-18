// One probe pass against the paste's target curve (oven_sessions/pass_report.html). The data is
// in <script id="pass-data">: {"measured": [[s, °C]], "target": [[s, °C]], "liquidus": 217}.
// The pass is moved in time so that its 40 °C point is where the target curve passes 40 °C.
(function () {
    var data = JSON.parse(document.getElementById('pass-data').textContent);
    var canvas = document.getElementById('pass-chart');
    if (!canvas || !window.Chart) return;
    var styles = getComputedStyle(document.body);
    var text = styles.getPropertyValue('--cui-body-color').trim() || '#212529';
    var muted = styles.getPropertyValue('--cui-secondary-color').trim() || '#6c757d';
    var grid = styles.getPropertyValue('--cui-border-color-translucent').trim() || 'rgba(0,0,0,0.1)';
    var curve = '#D9480F';      // Torch orange, as on the Profiles page
    var xy = function (p) { return {x: p[0], y: p[1]}; };
    var target = data.target.map(xy), measured = data.measured.map(xy);
    var xs = target.concat(measured).map(function (p) { return p.x; });
    var xMin = Math.floor(Math.min.apply(null, xs) / 30) * 30, xMax = Math.ceil(Math.max.apply(null, xs) / 30) * 30;

    new Chart(canvas, {
        type: 'line',
        data: {
            datasets: [
                {label: 'Probe T1', data: measured, borderColor: text, backgroundColor: text, borderWidth: 2,
                 pointRadius: 0, pointHitRadius: 6, tension: 0},
                {label: 'Target', data: target, borderColor: curve, backgroundColor: curve, borderWidth: 2,
                 borderDash: [7, 5], pointRadius: 4, pointBorderColor: '#fff', pointBorderWidth: 2, tension: 0},
                {label: 'Liquidus ' + data.liquidus + ' °C', data: [{x: xMin, y: data.liquidus}, {x: xMax, y: data.liquidus}],
                 borderColor: muted, backgroundColor: muted, borderWidth: 1.5, borderDash: [3, 4], pointRadius: 0, pointHitRadius: 0}
            ]
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            animation: false,
            interaction: {mode: 'nearest', intersect: false, axis: 'x'},
            plugins: {
                legend: {labels: {color: text, boxHeight: 2, boxWidth: 18}},
                tooltip: {
                    filter: function (item) { return item.datasetIndex < 2; },
                    callbacks: {
                        title: function (items) { return Math.round(items[0].raw.x) + ' s'; },
                        label: function (item) { return item.dataset.label + ': ' + Math.round(item.raw.y) + ' °C'; }
                    }
                }
            },
            scales: {
                x: {type: 'linear', min: xMin, max: xMax,
                    title: {display: true, text: 'Time on the target curve (s)', color: muted},
                    ticks: {color: muted}, grid: {color: grid}},
                y: {min: 0, suggestedMax: 260,
                    ticks: {color: muted, callback: function (v) { return v + ' °C'; }}, grid: {color: grid}}
            }
        }
    });
})();
