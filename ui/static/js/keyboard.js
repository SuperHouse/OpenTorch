// The kiosk's on-screen keyboard (replacement-plan.md, "Screens", Login). Chromium in kiosk
// mode has none, so every text field on the touchscreen uses this one: letters, @ . .com,
// numbers, shift, delete, and Next / the form's own button on the last field. A number field
// (type="number", or inputmode="decimal" / "numeric") gets a number pad. Only loaded when the
// page is for the kiosk (core.context_processors.keyboard). data-osk="off" leaves a field out.
(function () {
    'use strict';

    var FIELDS = 'input[type=text], input[type=email], input[type=password], input[type=search], '
        + 'input[type=number], input:not([type]), textarea';
    var LETTERS = ['qwertyuiop', 'asdfghjkl', 'zxcvbnm'];
    var DIGITS = ['1234567890', '-/:;()$&@"', '.,?!\''];

    var target = null;
    var shift = false, digits = false;

    var panel = document.createElement('div');
    panel.className = 'osk';
    panel.hidden = true;
    panel.setAttribute('role', 'group');
    panel.setAttribute('aria-label', 'On-screen keyboard');
    document.body.appendChild(panel);

    function fields() {
        return Array.prototype.slice.call(document.querySelectorAll(FIELDS)).filter(function (el) {
            return el.dataset.osk !== 'off' && !el.disabled && !el.readOnly && el.offsetParent !== null;
        });
    }

    // A type="number" field goes blank when a script gives it a half-typed number: "0" and
    // then "." is "0.", which is not a number yet, so no decimal could be typed (2026-12-30).
    // Here they are text fields that keep the number pad. The server checks the values.
    document.querySelectorAll('input[type=number]').forEach(function (el) {
        if (el.dataset.osk === 'off') return;
        el.type = 'text';
        el.inputMode = 'decimal';
    });

    function isNumber(el) {
        return el.type === 'number' || el.inputMode === 'decimal' || el.inputMode === 'numeric';
    }

    // The next field of the same form, or null if this is the last one.
    function nextField(el) {
        var list = fields().filter(function (f) { return f.form === el.form; });
        var i = list.indexOf(el);
        return i >= 0 && i < list.length - 1 ? list[i + 1] : null;
    }

    function submitLabel(el) {
        if (el.tagName === 'TEXTAREA') return 'Done';
        if (nextField(el)) return 'Next';
        var btn = el.form && el.form.querySelector('button[type=submit], button:not([type]), input[type=submit]');
        return btn ? (btn.textContent || btn.value || 'Done').trim() : 'Done';
    }

    // ------------------------------------------------------------------ typing

    function changed() {
        target.dispatchEvent(new Event('input', {bubbles: true}));
    }

    // Email fields have no caret position in the DOM: they get text at the end.
    function insert(text) {
        if (!target) return;
        try {
            if (typeof target.selectionStart === 'number' && target.selectionStart !== null) {
                target.setRangeText(text, target.selectionStart, target.selectionEnd, 'end');
                changed();
                return;
            }
        } catch (e) { /* no selection on this type of field */ }
        target.value += text;
        changed();
    }

    function backspace() {
        if (!target) return;
        try {
            var a = target.selectionStart, b = target.selectionEnd;
            if (typeof a === 'number' && a !== null) {
                if (a === b && a > 0) a -= 1;
                target.setRangeText('', a, b, 'end');
                changed();
                return;
            }
        } catch (e) { /* as above */ }
        target.value = target.value.slice(0, -1);
        changed();
    }

    function enter() {
        if (!target) return;
        var next = target.tagName === 'TEXTAREA' ? null : nextField(target);
        if (next) {
            next.focus();
            // type on at the end of what is there (an email field has no caret position)
            try { next.setSelectionRange(next.value.length, next.value.length); } catch (e) { /* email */ }
        } else if (target.tagName !== 'TEXTAREA' && target.form) {
            var form = target.form;
            hide();
            if (form.requestSubmit) form.requestSubmit(); else form.submit();
        } else {
            hide();
        }
    }

    // ------------------------------------------------------------------ drawing

    function key(label, opts) {
        opts = opts || {};
        var b = document.createElement('button');
        b.type = 'button';
        b.className = 'osk-key' + (opts.cls ? ' ' + opts.cls : '');
        b.textContent = label;
        b.setAttribute('aria-label', opts.aria || label);
        if (opts.grow) b.style.flexGrow = opts.grow;
        // pointerdown, and no focus change: the field keeps its focus and caret
        b.addEventListener('pointerdown', function (e) { e.preventDefault(); });
        b.addEventListener('click', function (e) {
            e.preventDefault();
            (opts.press || function () { insert(label); })();
        });
        return b;
    }

    function row(keys) {
        var r = document.createElement('div');
        r.className = 'osk-row';
        keys.forEach(function (k) { r.appendChild(k); });
        return r;
    }

    function chars(text) {
        return text.split('').map(function (ch) {
            var c = shift && !digits ? ch.toUpperCase() : ch;
            return key(c, {press: function () {
                insert(c);
                if (shift) { shift = false; draw(); }
            }});
        });
    }

    function draw() {
        panel.innerHTML = '';
        if (!target) return;
        var ok = submitLabel(target);
        if (isNumber(target)) {
            panel.classList.add('osk-pad');
            ['123', '456', '789'].forEach(function (r) { panel.appendChild(row(chars(r))); });
            panel.appendChild(row([key('.'), key('0'), key('⌫', {aria: 'Delete', cls: 'osk-fn', press: backspace})]));
            panel.appendChild(row([key('Hide', {cls: 'osk-fn', press: hide}), key(ok, {cls: 'osk-go', grow: 2, press: enter})]));
            return;
        }
        panel.classList.remove('osk-pad');
        var set = digits ? DIGITS : LETTERS;
        panel.appendChild(row(chars(set[0]).concat([key('⌫', {aria: 'Delete', cls: 'osk-fn', grow: 1.5, press: backspace})])));
        panel.appendChild(row(chars(set[1]).concat(digits ? [] : [key('@'), key('-')])));
        panel.appendChild(row([key('⇧', {aria: 'Shift', cls: 'osk-fn' + (shift ? ' osk-on' : ''), grow: 1.5,
                                         press: function () { shift = !shift; draw(); }})]
            .concat(chars(set[2]))
            .concat([key('.'), key('_'), key('.com', {grow: 1.5})])));
        panel.appendChild(row([
            key(digits ? 'abc' : '123', {aria: digits ? 'Letters' : 'Numbers', cls: 'osk-fn', grow: 1.5,
                                         press: function () { digits = !digits; draw(); }}),
            key('space', {aria: 'Space', grow: 5, press: function () { insert(' '); }}),
            key('Hide', {cls: 'osk-fn', grow: 1.2, press: hide}),
            key(ok, {cls: 'osk-go', grow: 2, press: enter})
        ]));
    }

    function show(el) {
        if (target !== el) { shift = false; digits = false; }
        target = el;
        draw();
        panel.hidden = false;
        document.documentElement.classList.add('osk-open');
        el.scrollIntoView({block: 'nearest'});
    }

    function hide() {
        panel.hidden = true;
        document.documentElement.classList.remove('osk-open');
        if (target) target.blur();
        target = null;
    }

    // inputmode="none": no keyboard of the system's own on top of ours (a number field keeps
    // its inputmode, which says that it gets the number pad).
    function wants(el) {
        return el && el.matches && el.matches(FIELDS) && el.dataset.osk !== 'off';
    }

    function open(el) {
        if (!isNumber(el)) el.inputMode = 'none';
        show(el);
    }

    document.addEventListener('focusin', function (e) {
        if (wants(e.target)) open(e.target);
    });
    // A tap on a field opens the keyboard also when the field already has focus, which then
    // gives no focusin: an autofocus field (the login page's email), or after Hide.
    document.addEventListener('pointerdown', function (e) {
        if (panel.contains(e.target)) return;
        if (wants(e.target)) {
            if (panel.hidden || target !== e.target) open(e.target);
            return;
        }
        if (!panel.hidden) hide();
    });
    // An autofocus field: no system keyboard on it either.
    if (wants(document.activeElement) && !isNumber(document.activeElement)) {
        document.activeElement.inputMode = 'none';
    }

    window.OSK = {show: show, hide: hide};
})();
