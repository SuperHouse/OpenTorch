// The login page: the clock in the oven's time zone, and the "Recent on this oven" tiles. A
// tap on a tile fills in the email and goes to the password; "Someone else" clears the email.
(function () {
    'use strict';
    var clockEl = document.getElementById('login-clock');
    var hm = new Intl.DateTimeFormat('en-AU', {timeZone: clockEl.dataset.tz || undefined,
                                                hour: '2-digit', minute: '2-digit', hourCycle: 'h23'});
    function tick() { clockEl.textContent = hm.format(new Date()); }
    tick();
    setInterval(tick, 1000);

    var email = document.getElementById('id_username');
    var password = document.getElementById('id_password');
    var tiles = document.querySelectorAll('.login-tile');
    tiles.forEach(function (tile) {
        tile.addEventListener('click', function () {
            tiles.forEach(function (t) { t.setAttribute('aria-pressed', t === tile ? 'true' : 'false'); });
            email.value = tile.dataset.email;
            password.value = '';
            (tile.dataset.email ? password : email).focus();
        });
        if (tile.dataset.email && tile.dataset.email === email.value) tile.setAttribute('aria-pressed', 'true');
    });
})();
