// The dark-mode button in the top bar: stored for the operator on the oven (core.views.
// toggle_theme), then the page loads again, so the charts take the new colours too.
// getCookie() is in script.js.
(function () {
    document.querySelectorAll('[data-theme-toggle]').forEach(function (btn) {
        btn.addEventListener('click', function () {
            btn.disabled = true;
            fetch(btn.dataset.url, {
                method: 'POST', credentials: 'same-origin',
                headers: {'X-CSRFToken': getCookie('csrftoken'), 'Accept': 'application/json'}
            }).then(function (r) { return r.json(); }).then(function (reply) {
                document.documentElement.dataset.theme = reply.theme;
                window.location.reload();
            }).catch(function () { btn.disabled = false; });
        });
    });
})();
