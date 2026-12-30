// The top bar, the menu and the log-out question of every logged-in page (issue #5;
// core/partial-op-bar.html). On the dashboard, Tune and the wall display, operator.js gets the
// status and calls OpBar.render(). On the other pages (core/base-op.html) OpBar.live() gets it
// itself, from the server's SSE relay of opentorchd's events.
//
// This file only shows the state. The supervisor makes every safety decision; the heartbeat
// (safety rule 11) is sent by operator.js or heartbeat.js, not here.
(function () {
    'use strict';

    var root = document.getElementById('op');
    var $ = function (id) { return document.getElementById(id); };
    var cfgTag = $('op-bar-config');
    var cfg = cfgTag ? JSON.parse(cfgTag.textContent) : {};

    var STATE_WORDS = {OFF: 'OFF', IDLE: 'IDLE', HEATING: 'HEATING', READY: 'READY', COOLING: 'COOLING',
                       FAULT: 'FAULT', LOST: 'NO SERVICE', CONNECTING: '…'};

    var last = {state: 'CONNECTING', status: null, lost: false};
    var viewOnly = false;           // the wall display: no question before log-out

    // ------------------------------------------------------------------ times

    var hm = new Intl.DateTimeFormat('en-AU', {timeZone: cfg.timeZone || undefined, hour: '2-digit', minute: '2-digit', hourCycle: 'h23'});
    function clock(t) { return hm.format(t instanceof Date ? t : new Date(t)); }

    function tickClock() { $('op-clock').textContent = clock(new Date()); }
    tickClock();
    setInterval(tickClock, 1000);

    // ------------------------------------------------------------------ the bar

    function hottest(st) {
        var max = null;
        Object.keys(st.zones || {}).forEach(function (k) {
            var z = st.zones[k];
            if (z && (max === null || z.pv > max)) max = z.pv;
        });
        return max;
    }

    // The estimated power now, in W (issue #12; core/power.py has the same sum for a session), or
    // null when it is not known. After heat-off the cards still report an output, so the
    // zones count only while heating, and only those that the session runs.
    function powerW(state, st) {
        if (!st || !cfg.power || state === 'OFF' || state === 'LOST') return null;
        var watts = cfg.power.baseW;
        if (st.heating && st.profile) {
            st.profile.setpoints.forEach(function (sv, i) {
                var name = 'Z' + (i + 1), z = st.zones[name];
                if (sv && z) watts += Math.max(0, Math.min(100, z.out)) / 100 * (cfg.power.zoneW[name] || 0);
            });
        }
        return watts;
    }

    function powerText(w) {
        if (w === null) return '–';
        return w < 1000 ? Math.round(w) + ' W' : (w / 1000).toFixed(1) + ' kW';
    }

    function message(state, st, chosen) {
        if (state === 'LOST') return 'The OpenTorch service does not answer. Use Stop on the oven if it must stop now.';
        if (!st) return 'Connecting…';
        var s = st.session || {};
        var text;
        switch (state) {
        case 'OFF':
            text = st.port_error ? 'USB serial adapter not found' : 'Press the green Start on the oven';
            break;
        case 'IDLE':
            text = 'Heaters off · ' + (chosen ? 'profile chosen' : 'choose a profile');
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

    // state: one of STATE_WORDS. st: the status or null. opts.lost: opentorchd does not answer;
    // opts.chosen: a profile is chosen (else the config's value).
    function render(state, st, opts) {
        opts = opts || {};
        var lost = !!opts.lost;
        last = {state: state, status: st, lost: lost};
        root.dataset.state = state;
        $('op-state').textContent = STATE_WORDS[state] || state;
        $('op-msg').textContent = message(state, st, 'chosen' in opts ? opts.chosen : cfg.chosen);
        $('op-uis').textContent = st && !lost ? (st.clients === 1 ? '1 UI' : st.clients + ' UIs') : '–';
        $('op-power').textContent = powerText(lost ? null : powerW(state, st));
        var heating = !!(st && st.heating && !lost);
        document.querySelectorAll('[data-not-heating]').forEach(function (a) {
            a.classList.toggle('disabled', heating);
            a.setAttribute('aria-disabled', heating ? 'true' : 'false');
        });
    }

    // ------------------------------------------------------------------ menu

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
        var st = last.status;
        if (!viewOnly && st && st.heating && !last.lost && !$('op-logout-form').dataset.confirmed) {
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

    // ------------------------------------------------------------------ live (other pages)

    function live() {
        function show(st) { render(st.state, st); }
        fetch(cfg.urls.status, {credentials: 'same-origin'}).then(function (r) { return r.json(); })
            .then(function (j) { if (j.ok) show(j.status); else render('LOST', null, {lost: true}); })
            .catch(function () {});
        var source = new EventSource(cfg.urls.events);
        function onStatus(e) { show(JSON.parse(e.data).status); }
        source.addEventListener('status', onStatus);
        source.addEventListener('poll', onStatus);
        source.addEventListener('lost', function () { render('LOST', null, {lost: true}); });
    }

    window.OpBar = {
        render: render,
        clock: clock,
        live: live,
        setViewOnly: function (v) { viewOnly = !!v; },
        setMenu: setMenu
    };
})();
