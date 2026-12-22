// The operator view (operator_view/operator.html). Live data comes from the server's SSE relay
// of opentorchd's events; the page sends a heartbeat every 15 s (safety rule 11); the action
// button sends start, stop or reset. The supervisor makes every safety decision: this page only
// shows its state and sends requests.
(function () {
    'use strict';

    var cfg = JSON.parse(document.getElementById('op-config').textContent);
    var URLS = window.OP_URLS;
    var root = document.getElementById('op');
    var $ = function (id) { return document.getElementById(id); };

    var CHART_WINDOW_MS = 30 * 60 * 1000;
    var STATE_WORDS = {OFF: 'OFF', IDLE: 'IDLE', HEATING: 'HEATING', READY: 'READY', COOLING: 'COOLING',
                       FAULT: 'FAULT', LOST: 'NO SERVICE', CONNECTING: '…'};
    // Chart colours come from the page's CSS, so dark mode changes them too.
    function cssVar(name) { return getComputedStyle(root).getPropertyValue(name).trim(); }
    var PROBE_COLOR = cssVar('--op-probe') || '#111827';

    var status = cfg.status;        // the last status from opentorchd, or null
    var lost = !status;             // opentorchd does not answer
    var lostText = '';
    var selected = null;            // the zone picked on the tiles, e.g. "Z11"
    var chart = null;
    var historyLoaded = false;      // the chart has opentorchd's history (again after a loss)
    var busy = false;               // a start, stop or reset is on its way

    // ------------------------------------------------------------------ times

    var hm = new Intl.DateTimeFormat('en-AU', {timeZone: cfg.timeZone, hour: '2-digit', minute: '2-digit', hourCycle: 'h23'});
    function clock(t) { return hm.format(t instanceof Date ? t : new Date(t)); }

    function tickClock() { $('op-clock').textContent = clock(new Date()); }
    tickClock();
    setInterval(tickClock, 1000);

    // ------------------------------------------------------------------ requests

    function csrf() { return getCookie('csrftoken'); }

    function post(url, fields) {
        var body = new URLSearchParams(fields || {});
        return fetch(url, {
            method: 'POST', body: body, credentials: 'same-origin',
            headers: {'X-CSRFToken': csrf(), 'Accept': 'application/json'}
        }).then(function (r) {
            if (r.status === 403 || r.redirected) {
                // the login has ended (logged out in another window): go to the login page
                window.location.reload();
                return {ok: false, error: 'Not logged in.'};
            }
            return r.json().catch(function () { return {ok: false, error: 'HTTP ' + r.status}; });
        });
    }

    // Safety rule 11: only a logged-in page counts as an open UI.
    function heartbeat() {
        post(URLS.heartbeat, {page: cfg.pageId}).catch(function () {});
    }
    // The wall display (cfg.viewOnly) sends none: it must never keep a session going.
    if (!cfg.viewOnly) {
        heartbeat();
        setInterval(heartbeat, cfg.heartbeatS * 1000);
    }

    // ------------------------------------------------------------------ live data

    function connect() {
        var source = new EventSource(URLS.events);
        function onStatus(e) {
            var msg = JSON.parse(e.data);
            lost = false;
            update(msg.status);
        }
        source.addEventListener('status', onStatus);
        source.addEventListener('poll', onStatus);
        source.addEventListener('state', function (e) {
            var msg = JSON.parse(e.data);
            if (msg.new === 'READY' && cfg.chimes.ready) chime([660, 880]);
            if (msg.new === 'FAULT' && cfg.chimes.fault) chime([880, 660, 880, 660]);
            refreshStatus();        // the next poll can be 2 s away
        });
        source.addEventListener('lost', function (e) {
            lost = true;
            lostText = JSON.parse(e.data).error || '';
            historyLoaded = false;          // a restarted opentorchd has a new history
            render();
        });
        source.onerror = function () {
            // The browser connects again by itself. Until then, show the last state: the
            // stream also ends for a moment when the server restarts.
        };
    }

    function refreshStatus() {
        fetch(URLS.status, {credentials: 'same-origin'}).then(function (r) { return r.json(); })
            .then(function (j) { if (j.ok) { lost = false; update(j.status); } }).catch(function () {});
    }

    function update(st) {
        var oldLog = status && status.session ? status.session.log : null;
        status = st;
        var log = st.session ? st.session.log : null;
        if (!historyLoaded) {
            loadHistory();
        } else if (chart) {
            addReadings(st);
        }
        if (log !== oldLog) chartMarkers();
        render();
    }

    // ------------------------------------------------------------------ the page

    function render() {
        var st = status;
        var state = lost ? 'LOST' : (st ? st.state : 'CONNECTING');
        root.dataset.state = state;
        $('op-state').textContent = STATE_WORDS[state] || state;
        $('op-msg').textContent = barMessage(state, st);
        $('op-uis').textContent = st && !lost ? (st.clients === 1 ? '1 UI' : st.clients + ' UIs') : '–';
        renderAction(state, st);
        renderProfile(state, st);
        renderProbes(st);
        renderRows(state, st);
        renderZones(state, st);
        renderBelt(st);
        renderMenu(st);
        renderChartState();
        // The Tune page (tune.js) adds to the page after each render.
        document.dispatchEvent(new CustomEvent('op:render', {detail: {state: state, status: st, lost: lost, selected: selected}}));
    }

    function hottest(st) {
        var max = null;
        Object.keys(st.zones || {}).forEach(function (k) {
            var z = st.zones[k];
            if (z && (max === null || z.pv > max)) max = z.pv;
        });
        return max;
    }

    function barMessage(state, st) {
        if (state === 'LOST') return 'The OpenTorch service does not answer. Use Stop on the oven if it must stop now.';
        if (!st) return 'Connecting…';
        var s = st.session || {};
        var text;
        switch (state) {
        case 'OFF':
            text = st.port_error ? 'USB serial adapter not found' : 'Press the green Start on the oven';
            break;
        case 'IDLE':
            text = 'Heaters off · ' + (cfg.chosen ? 'profile chosen' : 'choose a profile');
            break;
        case 'HEATING':
            text = 'Heating up · do not load boards yet';
            break;
        case 'READY':
            text = 'Load boards' + (s.ready ? ' · ready since ' + clock(s.ready) : '');
            break;
        case 'COOLING':
            var h = hottest(st);
            text = (s.ended ? 'Stopped at ' + clock(s.ended) + ' · ' : '') + 'belt cooling'
                + (h !== null ? ', hottest zone ' + h + ' °C' : '');
            break;
        case 'FAULT':
            text = st.fault || 'Fault';
            break;
        default:
            text = '';
        }
        if (st.no_heat_off_ack && st.no_heat_off_ack.length) {
            text += ' · NO HEAT-OFF ACK: ' + st.no_heat_off_ack.join(', ');
        }
        return text;
    }

    function renderAction(state, st) {
        var action = $('op-action'), off = $('op-off');
        var mode = null;
        if (state === 'IDLE' || state === 'COOLING') mode = 'start';
        else if (state === 'HEATING' || state === 'READY') mode = 'stop';
        else if (state === 'FAULT') mode = 'reset';

        if (cfg.viewOnly) {                // the wall display has no controls
            action.hidden = true;
            off.hidden = !!mode;
            if (mode) return;
        }
        off.hidden = !!mode;
        action.hidden = !mode;
        if (!mode) {
            if (state === 'LOST') {
                $('op-off-title').textContent = 'No answer from the service';
                $('op-off-sub').textContent = lostText || 'opentorchd does not run, or does not answer on its socket.';
            } else if (st && st.port_error) {
                $('op-off-title').textContent = 'USB serial adapter not found';
                $('op-off-sub').textContent = st.port_error;
            } else {
                $('op-off-title').textContent = 'Press Start on the oven';
                $('op-off-sub').textContent = 'The oven has no power until the green button is pressed.';
            }
            return;
        }
        action.dataset.mode = mode;
        action.classList.toggle('dark', mode !== 'start');
        var title = $('op-action-title'), sub = $('op-action-sub');
        // The Tune page starts its draft, not the chosen profile.
        var startable = cfg.start ? cfg.start.ok : !!cfg.chosen;
        if (mode === 'start') {
            title.innerHTML = '<i class="bi bi-play-fill" aria-hidden="true"></i>Start heating';
            sub.textContent = cfg.start ? cfg.start.text
                : !cfg.chosen ? 'Choose a profile first.'
                : state === 'COOLING' ? 'Starts a new session with this profile.'
                : 'The belt starts first, then the heaters.';
        } else if (mode === 'stop') {
            title.innerHTML = '<i class="bi bi-stop-fill" aria-hidden="true"></i>Stop heating';
            sub.textContent = 'Heaters off now. The belt keeps running to cool the oven.';
        } else {
            title.textContent = 'Acknowledge fault';
            sub.textContent = 'Start stays locked until the fault is acknowledged.';
        }
        // Stop is never disabled, not even while another request is on its way.
        action.disabled = mode !== 'stop' && (busy || (mode === 'start' && !startable));
    }

    // The card as the server drew it for the chosen profile: put back when the session
    // runs the chosen profile again (during heat-on the status can still carry the
    // previous session's profile for a few seconds).
    var chosenCard = {};
    ['op-profile-name', 'op-profile-source', 'op-settings-name', 'op-settings-line'].forEach(function (id) {
        if ($(id)) chosenCard[id] = $(id).textContent;
    });

    function renderProfile(state, st) {
        if (!$('op-profile')) return;           // the Tune page has its draft card instead
        var running = st && st.heating && st.profile;
        var chosenRuns = running && cfg.chosen && st.profile.source === 'register'
            && st.profile.version === String(cfg.chosen.registerId);
        $('op-change').hidden = !(state === 'IDLE' || state === 'COOLING' || state === 'OFF' || state === 'LOST');
        if (running && !chosenRuns) {
            // a session started with other settings (another UI, or ovenctl)
            $('op-profile-name').textContent = st.profile.name;
            $('op-profile-source').textContent = st.profile.source ? 'From ' + st.profile.source : '';
            $('op-settings-name').textContent = st.profile.version ? 'version ' + st.profile.version : '';
            var on = st.profile.setpoints.filter(function (v) { return v > 0; });
            $('op-settings-line').textContent = 'Belt ' + (st.profile.belt_hz === null ? 'off' : st.profile.belt_hz.toFixed(2) + ' Hz')
                + ' · zone SVs ' + Math.min.apply(null, on) + '–' + Math.max.apply(null, on) + ' °C';
            if ($('op-mini')) $('op-mini').style.display = 'none';
        } else {
            Object.keys(chosenCard).forEach(function (id) { $(id).textContent = chosenCard[id]; });
            if ($('op-mini')) $('op-mini').style.display = '';
        }
    }

    function renderProbes(st) {
        ['T1', 'T2', 'T3', 'T4'].forEach(function (name) {
            var el = $('op-probe-' + name);
            var p = st && !lost && st.sensors ? st.sensors[name] : null;
            el.classList.toggle('open', !p || p.open);
            el.textContent = !p ? '–' : p.open ? 'Open' : p.pv + ' °C';
        });
        // The calibration screen of the session now (or the last one): its passes are found
        // in the log by themselves (oven_sessions/passes.py).
        var link = $('op-passes'), log = st && !lost && st.session ? st.session.log : null;
        if (link) {
            link.hidden = !log || !URLS.passes;
            if (log) link.href = URLS.passes.replace('LOG', encodeURIComponent(log));
        }
    }

    function row(label, value, warn) {
        return '<dt>' + label + '</dt><dd' + (warn ? ' class="warn"' : '') + '>' + value + '</dd>';
    }

    function esc(text) {
        var d = document.createElement('div');
        d.textContent = text;
        return d.innerHTML;
    }

    function beltText(st) {
        var b = st && st.belt;
        if (!b) return 'Not answering';
        if (b.error) return 'Drive error ' + b.error;
        if (b.state === 'stopped') return 'Stopped';
        var text = b.output_hz.toFixed(2) + ' Hz';
        if (cfg.beltMmPerMinPerHz) text += ' (about ' + Math.round(b.output_hz * cfg.beltMmPerMinPerHz) + ' mm/min)';
        return text + (b.state === 'running' ? '' : ', ' + b.state);
    }

    function renderRows(state, st) {
        var html = '';
        if (!st || lost) {
            html = row('Service', 'Not answering', true);
        } else {
            html += row('Belt', esc(beltText(st)), st.belt && st.belt.error);
            html += row('Heaters', st.heating ? 'On (contactor in)' : 'Off');
            if (st.session && !st.session.ended) {
                if (st.session.user) html += row('Operator', esc(st.session.user));
                html += row('Bus misses', st.session.misses + ' this session');
            }
            html += row('Open UIs', st.clients);
            if (st.session && st.session.log && st.logging) html += row('Session log', esc(st.session.log));
            if (st.port_error) html += row('Serial adapter', esc(st.port_error), true);
            if (st.no_heat_off_ack && st.no_heat_off_ack.length) html += row('No heat-off ack', st.no_heat_off_ack.join(', '), true);
        }
        $('op-rows').innerHTML = html;
    }

    function renderBelt(st) {
        var b = st && !lost ? st.belt : null;
        var text;
        if (!b) text = 'Belt not answering';
        else if (b.state === 'stopped') text = 'Belt stopped';
        else text = 'Belt ' + b.output_hz.toFixed(2) + ' Hz' + (st.state === 'COOLING' || st.state === 'FAULT' ? ', cooling' : '');
        $('op-belt').textContent = text;
    }

    function renderZones(state, st) {
        document.querySelectorAll('.op-tile').forEach(function (tile) {
            var name = tile.dataset.zone;
            var z = st && !lost && st.zones ? st.zones[name] : null;
            var heating = !!(st && st.heating);
            var lostZone = state === 'FAULT' && !z;
            tile.classList.toggle('nodata', !z);
            tile.classList.toggle('lost', lostZone);
            tile.classList.toggle('heating', heating && !!z);
            tile.querySelector('[data-pv]').textContent = z ? z.pv : '—';
            tile.querySelector('[data-unit]').textContent = z ? '°C' : '';
            tile.querySelector('[data-sv]').textContent = z ? 'SV ' + z.sv : '';
            tile.querySelector('[data-badge]').textContent = lostZone ? 'LOST' : !z ? 'NO DATA' : heating ? z.out + '%' : 'OFF';
            tile.querySelector('[data-bar]').style.width = (z && heating ? Math.max(0, Math.min(100, z.out)) : 0) + '%';
            tile.setAttribute('aria-pressed', selected === name ? 'true' : 'false');
        });
        renderSelection(st);
    }

    function renderMenu(st) {
        var heating = !!(st && st.heating && !lost);
        document.querySelectorAll('[data-not-heating]').forEach(function (a) {
            a.classList.toggle('disabled', heating);
            a.setAttribute('aria-disabled', heating ? 'true' : 'false');
        });
    }

    // ------------------------------------------------------------------ actions

    $('op-action').addEventListener('click', function () {
        var mode = this.dataset.mode;
        if (cfg.viewOnly) return;
        var url = {start: cfg.start ? cfg.start.url : URLS.start, stop: URLS.stop, reset: URLS.reset}[mode];
        if (!url) return;
        busy = true;
        $('op-error').hidden = true;
        render();
        post(url).then(function (reply) {
            if (reply.ok && reply.status) {
                lost = false;
                update(reply.status);
            } else if (!reply.ok) {
                showError(reply.error || 'The request failed.');
            }
        }).catch(function (e) {
            showError('The request did not reach the UI server: ' + e);
        }).finally(function () {
            busy = false;
            render();
        });
    });

    function showError(text) {
        var el = $('op-error');
        el.textContent = text;
        el.hidden = false;
        clearTimeout(showError.timer);
        showError.timer = setTimeout(function () { el.hidden = true; }, 15000);
    }

    // Menu
    var menu = $('op-menu'), scrim = $('op-scrim'), menuBtn = $('op-menu-btn');
    function setMenu(open) {
        menu.hidden = !open;
        scrim.hidden = !open;
        menuBtn.setAttribute('aria-expanded', open ? 'true' : 'false');
    }
    menuBtn.addEventListener('click', function () { setMenu(menu.hidden); });
    scrim.addEventListener('click', function () { setMenu(false); });
    document.addEventListener('keydown', function (e) { if (e.key === 'Escape') { setMenu(false); $('op-logout-dialog').hidden = true; } });

    // Log out while heating: ask first (safety rule 11)
    $('op-logout-form').addEventListener('submit', function (e) {
        if (!cfg.viewOnly && status && status.heating && !lost && !$('op-logout-form').dataset.confirmed) {
            e.preventDefault();
            setMenu(false);
            $('op-logout-at').textContent = clock(new Date(Date.now() + 5 * 60 * 1000));
            $('op-logout-dialog').hidden = false;
        }
    });
    $('op-logout-stay').addEventListener('click', function () { $('op-logout-dialog').hidden = true; });
    $('op-logout-go').addEventListener('click', function () {
        var form = $('op-logout-form');
        form.dataset.confirmed = '1';
        form.submit();
    });

    // Zone selection
    document.querySelectorAll('.op-tile').forEach(function (tile) {
        tile.addEventListener('click', function () {
            selected = selected === tile.dataset.zone ? null : tile.dataset.zone;
            renderZones(lost ? 'LOST' : (status ? status.state : ''), status);
            styleChart();
            document.dispatchEvent(new CustomEvent('op:select', {detail: {selected: selected}}));
        });
    });

    function renderSelection(st) {
        var info = $('op-sel-info'), key = $('op-chart-key');
        if (!selected) {
            info.hidden = true;
            key.hidden = false;
            return;
        }
        var tile = document.querySelector('.op-tile[data-zone="' + selected + '"]');
        var z = st && !lost && st.zones ? st.zones[selected] : null;
        var trip = z && z.trips_at ? z.trips_at + ' °C' + (z.trips_at_next ? ' (' + z.trips_at_next + ' °C next)' : '') : '–';
        info.innerHTML = '<span><i style="background:' + tile.dataset.color + ';height:4px"></i><b>' + selected + ' · ' + esc(tile.dataset.label) + '</b></span>'
            + '<span>PV <b>' + (z ? z.pv + ' °C' : '–') + '</b></span>'
            + '<span>SV <b>' + (z ? z.sv + ' °C' : '–') + '</b></span>'
            + '<span>Output <b>' + (z && st.heating ? z.out + ' %' : 'off') + '</b></span>'
            + '<span>Trip <b>' + trip + '</b></span>'
            + '<span>Tap again to clear</span>';
        info.hidden = false;
        key.hidden = true;
    }

    // ------------------------------------------------------------------ chart

    // The chart always shows the last 30 minutes, in every state (issue #7). Its history comes
    // from opentorchd; a missing reading (no reply, oven off, open probe) is a gap in the line.
    function hasReadings() {
        return !!chart && chart.data.datasets.some(function (d) {
            return d.kind !== 'sv' && d.data.some(function (p) { return p.y !== null; });
        });
    }

    function renderChartState() {
        var empty = $('op-chart-empty');
        empty.hidden = hasReadings();
        empty.textContent = lost ? 'No readings: the service does not answer.'
            : status && status.state === 'OFF' ? 'No readings while the oven is off. They come back when it answers after Start.'
            : 'No readings yet.';
        $('op-chart').style.visibility = empty.hidden ? '' : 'hidden';
    }

    function tiles() { return Array.prototype.slice.call(document.querySelectorAll('.op-tile')); }

    function makeChart() {
        var datasets = tiles().sort(function (a, b) { return parseInt(a.dataset.zone.slice(1)) - parseInt(b.dataset.zone.slice(1)); })
            .map(function (tile) {
                return {label: tile.dataset.zone, data: [], borderColor: tile.dataset.color, backgroundColor: tile.dataset.color,
                        borderWidth: 1.6, pointRadius: 0, pointHitRadius: 6, tension: 0, kind: 'zone'};
            });
        ['T1', 'T2', 'T3', 'T4'].forEach(function (name) {
            datasets.push({label: 'Probe ' + name, data: [], borderColor: PROBE_COLOR, backgroundColor: PROBE_COLOR,
                           borderWidth: 3, pointRadius: 0, pointHitRadius: 6, tension: 0, kind: 'probe', probe: name});
        });
        datasets.push({label: 'SV', data: [], borderColor: cssVar('--op-sel') || '#321fdb', borderWidth: 2, borderDash: [7, 5],
                       pointRadius: 0, pointHitRadius: 0, kind: 'sv'});

        var muted = cssVar('--op-muted') || '#636f83', grid = cssVar('--op-grid') || '#ebedef';
        chart = new Chart($('op-chart'), {
            type: 'line',
            data: {datasets: datasets},
            options: {
                responsive: true,
                maintainAspectRatio: false,
                animation: false,
                parsing: false,
                normalized: true,
                interaction: {mode: 'nearest', intersect: false},
                plugins: {
                    legend: {display: false},
                    tooltip: {
                        filter: function (item) { return item.dataset.kind !== 'sv' && item.parsed.y !== null; },
                        callbacks: {
                            title: function (items) { return clock(items[0].parsed.x); },
                            label: function (item) { return item.dataset.label + ': ' + item.parsed.y + ' °C'; }
                        }
                    }
                },
                scales: {
                    x: {
                        type: 'linear',
                        // a tick every 5 minutes (multiples of 5 min since the epoch fall on the
                        // local 5-minute marks in every time zone with a whole-hour or half-hour offset)
                        ticks: {color: muted, stepSize: 5 * 60 * 1000, includeBounds: false, callback: function (v) { return clock(v); }},
                        grid: {color: grid},
                        border: {display: false}
                    },
                    y: {
                        min: 0,
                        suggestedMax: 300,
                        ticks: {color: muted, callback: function (v) { return v + ' °C'; }},
                        grid: {color: grid},
                        border: {display: false}
                    }
                }
            },
            plugins: [markerPlugin]
        });
        styleChart();
    }

    // Event markers: heat-on, READY, the stop or fault, from the session's times.
    var markers = [];
    function chartMarkers() {
        markers = [];
        var s = status && status.session;
        if (!s) return;
        if (s.started) markers.push({t: Date.parse(s.started), label: 'Heat on', color: '#636f83'});
        if (s.ready) markers.push({t: Date.parse(s.ready), label: 'READY', color: '#15803d'});
        if (s.ended) markers.push({t: Date.parse(s.ended), label: s.end_reason === 'fault' ? 'Fault, heaters off' : 'Cool-down began',
                                   color: s.end_reason === 'fault' ? '#b91c1c' : '#a16207'});
    }

    var markerPlugin = {
        id: 'opMarkers',
        afterDatasetsDraw: function (c) {
            var x = c.scales.x, area = c.chartArea, ctx = c.ctx;
            markers.forEach(function (m) {
                if (m.t < x.min || m.t > x.max) return;
                var px = x.getPixelForValue(m.t);
                ctx.save();
                ctx.strokeStyle = m.color;
                ctx.lineWidth = 1.5;
                ctx.setLineDash([4, 4]);
                ctx.beginPath();
                ctx.moveTo(px, area.top);
                ctx.lineTo(px, area.bottom);
                ctx.stroke();
                ctx.setLineDash([]);
                ctx.fillStyle = m.color;
                ctx.font = 'bold 12px system-ui, sans-serif';
                var right = px > area.right - 150;
                ctx.textAlign = right ? 'right' : 'left';
                ctx.fillText(m.label, px + (right ? -6 : 6), area.top + 14);
                ctx.restore();
            });
        }
    };

    function styleChart() {
        if (!chart) return;
        chart.data.datasets.forEach(function (d) {
            if (d.kind === 'zone') {
                var on = d.label === selected;
                d.borderWidth = on ? 3.2 : 1.6;
                d.borderColor = selected && !on ? fade(d.backgroundColor) : d.backgroundColor;
            } else if (d.kind === 'sv') {
                var z = selected && status && status.zones ? status.zones[selected] : null;
                var xs = chart.data.datasets[0].data;
                d.data = z && xs.length ? [{x: xs[0].x, y: z.sv}, {x: xs[xs.length - 1].x, y: z.sv}] : [];
                if (selected) d.borderColor = document.querySelector('.op-tile[data-zone="' + selected + '"]').dataset.color;
            }
        });
        trimWindow();
        chart.update('none');
    }

    function fade(hex) {
        var n = parseInt(hex.slice(1), 16);
        return 'rgba(' + (n >> 16) + ',' + ((n >> 8) & 255) + ',' + (n & 255) + ',0.3)';
    }

    function trimWindow() {
        var latest = 0;
        chart.data.datasets.forEach(function (d) { if (d.data.length) latest = Math.max(latest, d.data[d.data.length - 1].x); });
        if (!latest) return;
        var start = latest - CHART_WINDOW_MS;
        chart.data.datasets.forEach(function (d) {
            while (d.data.length && d.data[0].x < start) d.data.shift();
        });
        // The axis always spans the 30-minute window: a new session draws from the left edge.
        var min = Math.max(start, firstX());
        chart.options.scales.x.min = min;
        chart.options.scales.x.max = min + CHART_WINDOW_MS;
    }

    function firstX() {
        var first = Infinity;
        chart.data.datasets.forEach(function (d) { if (d.data.length && d.kind !== 'sv') first = Math.min(first, d.data[0].x); });
        return first === Infinity ? 0 : first;
    }

    // One point per status; a device without a reading gets null, so the line has a gap there.
    // A gap is only added after a real point (no runs of nulls).
    function addReadings(st) {
        var t = Date.parse(st.time);
        chart.data.datasets.forEach(function (d) {
            if (d.kind === 'sv') return;
            var r = d.kind === 'zone' ? st.zones[d.label]
                : st.sensors[d.probe] && !st.sensors[d.probe].open ? st.sensors[d.probe] : null;
            var last = d.data.length ? d.data[d.data.length - 1] : null;
            if (last && last.x >= t) return;
            if (r) d.data.push({x: t, y: r.pv});
            else if (last && last.y !== null) d.data.push({x: t, y: null});
        });
        styleChart();
    }

    function loadHistory() {
        historyLoaded = true;
        if (!chart) makeChart();
        fetch(URLS.history, {credentials: 'same-origin'}).then(function (r) { return r.json(); }).then(function (h) {
            chart.data.datasets.forEach(function (d) {
                var name = d.kind === 'zone' ? d.label : d.kind === 'probe' ? d.probe : null;
                d.data = name && h.series[name] ? h.series[name].map(function (p) { return {x: p[0], y: p[1]}; }) : [];
            });
            chartMarkers();
            if (status && !lost) addReadings(status);
            else styleChart();
            renderChartState();
        }).catch(function () { historyLoaded = false; });
    }

    // ------------------------------------------------------------------ chimes

    // A short chime on READY and on a fault (switched in Settings). Chromium in kiosk mode needs
    // --autoplay-policy=no-user-gesture-required to play it before the first tap.
    var audio = null;
    function chime(freqs) {
        try {
            audio = audio || new (window.AudioContext || window.webkitAudioContext)();
            var t = audio.currentTime;
            freqs.forEach(function (f, i) {
                var osc = audio.createOscillator(), gain = audio.createGain();
                osc.frequency.value = f;
                gain.gain.setValueAtTime(0.0001, t + i * 0.28);
                gain.gain.exponentialRampToValueAtTime(0.3, t + i * 0.28 + 0.02);
                gain.gain.exponentialRampToValueAtTime(0.0001, t + i * 0.28 + 0.26);
                osc.connect(gain).connect(audio.destination);
                osc.start(t + i * 0.28);
                osc.stop(t + i * 0.28 + 0.3);
            });
        } catch (e) { /* no sound on this browser */ }
    }

    // ------------------------------------------------------------------ start

    // For tune.js
    window.OP = {
        post: post, showError: showError, clock: clock, esc: esc,
        update: function (st) { lost = false; update(st); },
        render: function () { render(); },
        status: function () { return lost ? null : status; }
    };

    if (status) update(status); else render();
    connect();
})();
