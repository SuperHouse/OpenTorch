# OpenTorch UI

The browser UI of the OpenTorch reflow oven controller: a Django project, built like
testomatic-ui, and a satellite of SuperHouse Register. Operators log in with their Register
accounts. Later steps add the operator view, the paste profiles synced from Register, and the
session history with uploads to Register.

The UI does not touch the serial port. The supervisor (`opentorchd`, in `../controller/`) owns
the port, and the UI will talk to it only through `controller/oven/client.py`. The design is
in `../replacement-plan.md` ("UI design", "Screens" and "Register integration").

## Status (2026-12-18)

Phase 4, step 1: the skeleton.

- The Testomatic layout: sidebar, top bar with the operator's name and avatar, footer with the
  version, and the login page.
- Login through Register, with the offline fallback, from the shared package
  `register-satellite`.
- The settings page: profile sync interval, belt speed calibration, time zone and the two
  chimes. The Register URL and API key are shown read only.
- A placeholder for the operator view.
- All front-end files are kept in `static/vendor/` (no CDN). See its README.

## Set-up on a development Mac

From the `ui/` folder:

```sh
python3 -m venv .venv
xattr -w com.dropbox.ignored 1 .venv
.venv/bin/pip install -r requirements.txt
cp .env.template .env          # then set SECRET_KEY, and the Register URL and key
.venv/bin/python manage.py migrate
.venv/bin/python manage.py createsuperuser   # a local admin account that works without Register
.venv/bin/python manage.py runserver         # http://127.0.0.1:8002/
```

- **The venv is per machine.** The `xattr` line keeps it out of Dropbox, as for
  `controller/.venv`. Do it before Dropbox uploads the venv. Never copy a venv between the Macs.
- The dev server uses port 8002, so that Register (8000) and testomatic-ui (8001) can run at
  the same time.
- To work on `register-satellite` at the same time, install it from its folder in place of
  the git tag:
  `.venv/bin/pip install -e "$HOME/Dropbox/src/Testomatic-projects/register-satellite[django]"`

## Log in

- With `REGISTER_API_URL` and `REGISTER_API_KEY` set, log in with a Register account (staff).
  The key is the oven's API key from its page in Register (Reflow > Ovens).
- When Register cannot be reached, an operator who logged in once through Register can still
  log in with the same password.
- A local account made with `createsuperuser` works without Register. Only a superuser sees
  the Admin link.

## Tests

```sh
.venv/bin/python manage.py test
```

The tests need `SECRET_KEY`, from `.env` or the environment.
