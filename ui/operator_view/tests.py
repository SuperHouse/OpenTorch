"""Tests of the operator view. Most run against the real supervisor service (controller/
oven/server.py) with the simulated oven, in a thread, on a socket in a temporary folder."""
import asyncio
import json
import shutil
import tempfile
import threading
import time
from pathlib import Path

from django.contrib.auth import get_user_model
from django.test import Client as BrowserClient, RequestFactory, TestCase, override_settings
from django.urls import reverse

from unittest import skipUnless

from oven import protocol as pr
from oven.client import Client

try:                        # the service code needs pyserial: requirements-dev.txt
    from oven.server import Service, SocketServer
    from oven.supervisor import Limits
    from tests.test_supervisor import make
    HAVE_SERVICE = True
except ImportError:
    HAVE_SERVICE = False

from profiles.models import ChosenProfile
from profiles.sync import sync_profiles
from profiles.tests import FakeClient, version

from . import supervisor, views
from .views import profile_for_start

User = get_user_model()


def login(test, email='op@example.com', staff=True):
    user = User.objects.create_user(username=email, email=email, password='pw-for-tests', is_staff=staff)
    test.client.force_login(user)
    return user


def choose(svs=None):
    """Sync one settings version and choose it. Low SVs, so the simulated oven gets there."""
    data = version(zone_svs=svs or [40] * 12, belt_hz=5.0)
    sync_profiles(FakeClient(settings=[data]))
    chosen = ChosenProfile.get_solo()
    chosen.version_id = 1
    chosen.version = chosen.version.__class__.objects.get(register_id=data['id'])
    chosen.save()
    return chosen.version


@skipUnless(HAVE_SERVICE, 'needs pyserial: pip install -r requirements-dev.txt')
class ServiceTestCase(TestCase):
    """Starts the supervisor service with the simulated oven, and points the UI at it."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix='otv', dir='/tmp'))
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.sup, self.oven = make(limits=Limits(belt_cool_pv=30), sensors=True, vfd_every=1)
        self.service = Service(self.sup, self.dir / 'logs', out=lambda text: None, period=0.02)
        self.path = self.dir / 's.sock'
        self.server = SocketServer(self.service, self.path)
        self.thread = threading.Thread(target=self.service.serve, daemon=True)
        self.thread.start()
        self.addCleanup(self.end_service)
        settings_override = override_settings(OPENTORCH_SOCKET=str(self.path), OPENTORCH_LOG_DIR=str(self.dir / 'logs'))
        settings_override.enable()
        self.addCleanup(settings_override.disable)
        self.wait(lambda st: any(st['zones'].values()))

    def end_service(self):
        self.service.shut_down()
        self.thread.join(20)
        self.server.close()

    def wait(self, cond, timeout=15):
        end = time.monotonic() + timeout
        with Client(self.path, timeout=10) as c:
            while not cond(st := c.status()):
                self.assertLess(time.monotonic(), end, st)
                time.sleep(0.02)
        return st


@skipUnless(HAVE_SERVICE, 'needs pyserial: pip install -r requirements-dev.txt')
class OperatorViewTest(ServiceTestCase):
    def test_login_required(self):
        for name in ('home', 'oven_status', 'oven_history'):
            self.assertEqual(self.client.get(reverse(name)).status_code, 302, name)
        for name in ('oven_heartbeat', 'oven_start', 'oven_stop', 'oven_reset'):
            self.assertEqual(self.client.post(reverse(name)).status_code, 302, name)
        self.assertEqual(self.sup.state.name, 'IDLE')

    def test_page_has_the_status_and_the_zones(self):
        login(self)
        response = self.client.get(reverse('home'))
        self.assertContains(response, 'id="op-config"')
        config = response.context['config']
        self.assertEqual(config['status']['state'], 'IDLE')
        self.assertIsNone(config['chosen'])
        self.assertContains(response, 'data-zone="Z9"')
        self.assertContains(response, 'Conv.')               # the R350 layout before a sync
        self.assertContains(response, 'Choose a profile')

    def test_status_json(self):
        login(self)
        data = self.client.get(reverse('oven_status')).json()
        self.assertTrue(data['ok'])
        self.assertEqual(data['status']['state'], 'IDLE')

    def test_heartbeat_counts_each_browser_once(self):
        user = login(self)
        # The status is the snapshot of the last poll round: the count shows on the next one.
        self.assertTrue(self.client.post(reverse('oven_heartbeat')).json()['ok'])
        self.wait(lambda s: s['clients'] == 1)
        # Another page of the same browser (a click in the menu) is the same client
        self.client.post(reverse('oven_heartbeat'))
        self.client.post(reverse('oven_heartbeat'), {'page': 'an old page'})
        # A second browser, logged in as the same user
        other = BrowserClient()
        other.force_login(user)
        other.post(reverse('oven_heartbeat'))
        self.wait(lambda s: s['clients'] == 2)
        time.sleep(1.5)                                     # a few more poll rounds
        self.assertEqual(self.wait(lambda s: True)['clients'], 2)

    def test_start_needs_a_chosen_profile(self):
        login(self)
        response = self.client.post(reverse('oven_start'))
        self.assertEqual(response.status_code, 409)
        self.assertIn('Choose a profile', response.json()['error'])
        self.assertEqual(self.sup.state.name, 'IDLE')

    def test_start_history_and_stop(self):
        login(self)
        # issue #7: the chart has readings in IDLE too, before any session
        self.wait(lambda s: s['state'] == 'IDLE')
        end = time.monotonic() + 10
        while not self.client.get(reverse('oven_history')).json()['series'].get('Z1'):
            self.assertLess(time.monotonic(), end)
            time.sleep(0.05)
        point = self.client.get(reverse('oven_history')).json()['series']['Z1'][-1]
        self.assertEqual(point[1], 20)
        self.assertGreater(point[0], 1.7e12)                    # epoch ms
        chosen = choose()
        reply = self.client.post(reverse('oven_start')).json()
        self.assertTrue(reply['ok'], reply)
        st = reply['status']
        self.assertEqual(st['state'], 'HEATING')
        self.assertEqual(st['session']['user'], 'op@example.com')
        self.assertEqual(st['session']['from'], 'KIOSK')       # the test client is 127.0.0.1
        self.assertEqual(st['profile']['version'], str(chosen.register_id))
        self.assertEqual(st['profile']['setpoints'], [40] * 12)
        self.assertEqual(st['profile']['belt_hz'], 5.0)

        self.wait(lambda s: s['zones']['Z1']['pv'] >= 30)
        history = self.client.get(reverse('oven_history')).json()
        self.assertGreater(len(history['series']['Z1']), 3)
        self.assertEqual(history['series']['Z1'][-1][1] >= 30, True)

        reply = self.client.post(reverse('oven_stop')).json()
        self.assertTrue(reply['ok'], reply)
        self.assertIn(reply['status']['state'], ('COOLING', 'IDLE'))
        self.assertEqual(reply['status']['session']['end_text'], 'stop by op@example.com')

    def test_session_is_queued_for_register(self):
        """From Start on this page to the upload: the record that opentorchd writes is what
        the upload queue reads."""
        from oven_sessions import records, uploads
        from oven_sessions.models import Upload
        from oven_sessions.tests import UploadClient
        login(self)
        chosen = choose()
        st = self.client.post(reverse('oven_start')).json()['status']
        log = st['session']['log']
        self.wait(lambda s: s['zones']['Z1']['pv'] >= 30)
        self.assertEqual(uploads.scan(), [])                    # still heating: not yet
        self.client.post(reverse('oven_stop'))
        self.assertEqual(uploads.scan(), [])                    # cooling: the log is still open
        for z in range(51, 63):
            self.oven.cards[z][pr.PV] = 25                      # cooled at once
        self.wait(lambda s: not s['logging'])
        [upload] = uploads.scan()
        self.assertEqual((upload.log_name, str(upload.session_uuid)), (log, st['session']['uuid']))
        client = UploadClient()
        uploads.upload_waiting(client, status=None)
        sent = client.sent[0]['data']
        self.assertEqual(sent['settings_version_id'], chosen.register_id)
        self.assertEqual(sent['profile_id'], chosen.profile.register_id)
        self.assertEqual((sent['started_from'], sent['end_reason'], sent['operator_email']),
                         ('KIOSK', 'STOPPED', 'op@example.com'))
        self.assertEqual(sent['settings_snapshot']['zone_svs'], [40] * 12)
        session = records.read(log)
        self.assertLessEqual(session.heat_on_dt(), session.heat_off_dt())
        self.assertEqual(Upload.objects.get().state, Upload.State.UPLOADED)

    def test_refusal_is_shown(self):
        login(self)
        choose()
        self.client.post(reverse('oven_start'))
        response = self.client.post(reverse('oven_start'))
        self.assertEqual(response.status_code, 409)
        self.assertFalse(response.json()['ok'])
        self.client.post(reverse('oven_stop'))

    def test_reset_without_fault_refused(self):
        login(self)
        response = self.client.post(reverse('oven_reset'))
        self.assertEqual(response.status_code, 409)
        self.assertIn('no fault', response.json()['error'])

    def test_profile_cannot_be_changed_while_heating(self):
        login(self)
        chosen = choose()
        self.client.post(reverse('oven_start'))
        response = self.client.post(reverse('profiles:use', args=[chosen.pk]), follow=True)
        self.assertContains(response, 'Not while heating')
        response = self.client.post(reverse('device_settings_edit'), {'timezone': 'UTC'}, follow=True)
        self.assertContains(response, 'Not while heating')
        self.client.post(reverse('oven_stop'))

    def test_login_page_shows_when_the_session_stops(self):
        login(self)
        choose()
        self.client.post(reverse('oven_start'))
        self.client.logout()
        response = self.client.get(reverse('login'))
        self.assertContains(response, 'Nobody is logged in. The session stops at')
        login(self, email='other@example.com')
        self.client.post(reverse('oven_stop'))

    async def test_events_stream(self):
        # async: the session is then read on the test's own thread (SQLite test transaction)
        user = await User.objects.acreate(username='op@example.com', email='op@example.com', is_staff=True)
        await self.async_client.aforce_login(user)
        response = await self.async_client.get(reverse('oven_events'))
        self.assertEqual(response['Content-Type'], 'text/event-stream')
        chunks = []
        stream = response.streaming_content
        async for chunk in stream:
            chunks.append(chunk.decode() if isinstance(chunk, bytes) else chunk)
            if len(chunks) == 3:
                break
        await stream.aclose()
        self.assertTrue(chunks[0].startswith('retry: '))
        self.assertTrue(chunks[1].startswith('event: status\n'))
        status = json.loads(chunks[1].split('data: ', 1)[1])['status']
        self.assertEqual(status['state'], 'IDLE')
        self.assertTrue(chunks[2].startswith('event: poll\n'))


class NoServiceTest(TestCase):
    """opentorchd does not run (the test runner's socket is in an empty folder)."""

    def setUp(self):
        login(self)

    def test_page_still_renders(self):
        response = self.client.get(reverse('home'))
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.context['config']['status'])

    def test_status_is_503(self):
        self.assertEqual(self.client.get(reverse('oven_status')).status_code, 503)

    def test_commands_are_503(self):
        response = self.client.post(reverse('oven_stop'))
        self.assertEqual(response.status_code, 503)
        self.assertIn('does not answer', response.json()['error'])

    def test_is_heating_false(self):
        self.assertFalse(supervisor.is_heating())

    def test_history_empty(self):
        self.assertEqual(self.client.get(reverse('oven_history')).json()['series'], {})

    async def test_events_say_lost(self):
        await self.async_client.aforce_login(await User.objects.aget(email='op@example.com'))
        response = await self.async_client.get(reverse('oven_events'))
        chunks = [c.decode() if isinstance(c, bytes) else c async for c in response.streaming_content]
        self.assertTrue(chunks[-1].startswith('event: lost\n'))

    async def test_events_need_login(self):
        response = await self.async_client.get(reverse('oven_events'))
        self.assertEqual(response.status_code, 403)


class StartedFromTest(TestCase):
    def test_kiosk_or_lan(self):
        factory = RequestFactory()
        for addr, expected in [('127.0.0.1', 'KIOSK'), ('::1', 'KIOSK'), ('192.168.1.20', 'LAN')]:
            with self.subTest(addr):
                self.assertEqual(views.started_from(factory.get('/', REMOTE_ADDR=addr)), expected)


class ProfileForStartTest(TestCase):
    def test_from_a_settings_version(self):
        v = choose(svs=[180] * 11 + [0])
        p = profile_for_start(v)
        self.assertEqual(p['setpoints'], [180] * 11 + [0])
        self.assertEqual(p['belt_hz'], 5.0)
        self.assertEqual(p['source'], 'register')
        self.assertEqual(p['version'], '12')
        self.assertEqual(p['name'], 'AIM M8 SAC305: Trial 1 v2')
        self.assertFalse(p['draft'])


