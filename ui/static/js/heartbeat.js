// Safety rule 11 on every logged-in page with the sidebar (the dashboard sends its own):
// while a page is open, it tells opentorchd every 15 s that someone is there. Without it, an
// operator who reads the session history during a session would have the session stopped
// after 5 minutes. getCookie() is in script.js.
(function () {
    var tag = document.getElementById('heartbeat-js');
    var url = tag.dataset.url;
    // The server counts each browser login once (operator_view/views.py, heartbeat).
    function beat() {
        fetch(url, {
            method: 'POST', credentials: 'same-origin',
            headers: {'X-CSRFToken': getCookie('csrftoken'), 'Accept': 'application/json'}
        }).catch(function () {});
    }
    beat();
    setInterval(beat, 15000);
})();
