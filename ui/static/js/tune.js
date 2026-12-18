// The Tune page (tuning/tune.html), on top of operator.js. The steppers change the waiting
// values; "Apply" sends them as a new revision of the draft. During a session of this draft
// the server sends them to opentorchd (`set`), and the supervisor checks them (safety rule 12).
(function () {
    'use strict';

    var cfg = JSON.parse(document.getElementById('op-config').textContent);
    var tune = cfg.tune;
    var $ = function (id) { return document.getElementById(id); };
    var OP = window.OP;

    var svs = tune.svs.slice();     // the waiting values
    var hz = tune.beltHz;
    var selected = null;
    var last = {state: null, status: null};
    var sending = false;

    function zoneIndex(name) { return parseInt(String(name).slice(1), 10) - 1; }

    function running(st) {
        return !!(st && st.heating && st.profile && st.profile.source === tune.source);
    }

    function changes() {
        var list = [];
        svs.forEach(function (sv, i) {
            if (sv !== tune.svs[i]) list.push('Z' + (i + 1) + ' ' + tune.svs[i] + '→' + sv);
        });
        if (Math.abs(hz - tune.beltHz) > 0.001) list.push('belt ' + tune.beltHz.toFixed(2) + '→' + hz.toFixed(2) + ' Hz');
        return list;
    }

    function draw() {
        var st = last.status;
        var thisRuns = running(st);
        // The tiles: during a session of this draft they show the oven's SVs (from the cards);
        // else the SVs that Start would write. A waiting change shows as "a→b".
        document.querySelectorAll('.op-tile').forEach(function (tile) {
            var i = zoneIndex(tile.dataset.zone);
            if (isNaN(i) || i >= svs.length) return;
            var z = st && st.zones ? st.zones[tile.dataset.zone] : null;
            var now = thisRuns && z ? z.sv : tune.svs[i];
            var pending = svs[i] !== tune.svs[i];
            tile.classList.toggle('tune-pending', pending);
            tile.querySelector('[data-sv]').textContent = pending ? now + '→' + svs[i] : 'SV ' + now;
        });

        if (tune.open) {
            var i = selected ? zoneIndex(selected) : -1;
            var has = i >= 0 && i < svs.length;
            $('tune-zone-label').textContent = has ? 'Zone ' + selected : 'Zone';
            $('tune-zone-value').textContent = has ? 'SV ' + svs[i] + ' °C' : 'Tap a zone';
            document.querySelectorAll('[data-sv-step]').forEach(function (b) {
                var step = parseInt(b.dataset.svStep, 10);
                b.disabled = sending || !has || svs[i] + step < 0 || svs[i] + step > tune.svMax;
            });
            $('tune-belt-value').textContent = hz.toFixed(2) + ' Hz';
            document.querySelectorAll('[data-hz-step]').forEach(function (b) {
                var next = hz + parseFloat(b.dataset.hzStep);
                b.disabled = sending || next < tune.beltMin - 0.001 || next > tune.beltMax + 0.001;
            });
        }

        if (!tune.open) return;
        var list = changes();
        $('tune-bar').hidden = !list.length;
        if (list.length) {
            $('tune-bar-count').textContent = list.length === 1 ? '1 change' : list.length + ' changes';
            $('tune-bar-list').textContent = list.join(', ');
            $('tune-bar-when').textContent = thisRuns ? 'The oven takes it at once; it goes back to HEATING until the zones settle.'
                : running(st) === false && st && st.heating ? 'Another profile runs: used when this draft starts.'
                : 'Used when this draft starts.';
            $('tune-apply').disabled = sending;
            $('tune-undo').disabled = sending;
        }
    }

    document.addEventListener('op:render', function (e) {
        last = e.detail;
        selected = e.detail.selected;
        draw();
    });

    document.addEventListener('op:select', function (e) {
        selected = e.detail.selected;
        draw();
    });

    document.querySelectorAll('[data-sv-step]').forEach(function (b) {
        b.addEventListener('click', function () {
            var i = zoneIndex(selected);
            svs[i] = Math.max(0, Math.min(tune.svMax, svs[i] + parseInt(b.dataset.svStep, 10)));
            draw();
        });
    });
    document.querySelectorAll('[data-hz-step]').forEach(function (b) {
        b.addEventListener('click', function () {
            hz = Math.round((hz + parseFloat(b.dataset.hzStep)) * 100) / 100;
            draw();
        });
    });

    if (!tune.open) { draw(); return; }

    $('tune-undo').addEventListener('click', function () {
        svs = tune.svs.slice();
        hz = tune.beltHz;
        draw();
    });

    $('tune-apply').addEventListener('click', function () {
        sending = true;
        draw();
        OP.post(tune.applyUrl, {data: JSON.stringify({zone_svs: svs, belt_hz: hz})}).then(function (reply) {
            if (reply.ok) {
                window.removeEventListener('beforeunload', warn);
                window.location.reload();
                return;
            }
            OP.showError(reply.error || 'The change was not applied.');
        }).catch(function (e) {
            OP.showError('The request did not reach the UI server: ' + e);
        }).finally(function () {
            sending = false;
            draw();
        });
    });

    function warn(e) {
        if (changes().length) { e.preventDefault(); e.returnValue = ''; }
    }
    window.addEventListener('beforeunload', warn);

    // Save as version: a dialog for the notes
    var dialog = $('tune-save-dialog');
    if (dialog) {
        $('tune-save-btn').addEventListener('click', function () {
            if (changes().length) {
                OP.showError('Apply or undo the waiting changes first.');
                return;
            }
            dialog.hidden = false;
            $('tune-notes').focus();
        });
        $('tune-save-cancel').addEventListener('click', function () { dialog.hidden = true; });
    }
    var discard = $('tune-discard-form');
    if (discard) {
        discard.addEventListener('submit', function (e) {
            if (!window.confirm('Discard this draft? Its revisions stay in the session logs only.')) e.preventDefault();
        });
    }

    draw();
})();
