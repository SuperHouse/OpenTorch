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
from django.test import RequestFactory, TestCase, override_settings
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
from .history import session_history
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

    def test_heartbeat_counts_the_page(self):
        login(self)
        # The status is the snapshot of the last poll round: the count shows on the next one.
        self.assertTrue(self.client.post(reverse('oven_heartbeat'), {'page': 'abc'}).json()['ok'])
        self.wait(lambda s: s['clients'] == 1)
        self.client.post(reverse('oven_heartbeat'), {'page': 'def'})     # a second page
        self.wait(lambda s: s['clients'] == 2)

    def test_start_needs_a_chosen_profile(self):
        login(self)
        response = self.client.post(reverse('oven_start'))
        self.assertEqual(response.status_code, 409)
        self.assertIn('Choose a profile', response.json()['error'])
        self.assertEqual(self.sup.state.name, 'IDLE')

    def test_start_history_and_stop(self):
        login(self)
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
        self.assertEqual(history['log'], st['session']['log'])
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
        self.assertContains(response, 'nobody is logged in')
        self.assertContains(response, 'The session stops at')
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


class HistoryTest(TestCase):
    def write_log(self, name, rows):
        folder = Path(tempfile.mkdtemp(prefix='oth', dir='/tmp'))
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        lines = ['time,elapsed_s,state,device,pv,out,sv,note'] + rows
        (folder / name).write_text('\n'.join(lines) + '\n')
        return folder

    def test_reads_zones_and_probes(self):
        folder = self.write_log('session-20261218-235958.csv', [
            '23:59:58.000,0.0,event,,,,,"start requested"',
            '23:59:59.500,1.5,HEATING,Z1,25,100,180,',
            '23:59:59.600,1.6,HEATING,T1,24,100,375,',
            '23:59:59.700,1.7,HEATING,T2,1360,0,375,',
            '00:00:02.000,4.0,HEATING,Z1,27,100,180,',
            '00:00:02.100,4.1,HEATING,Z2,,,,no reply',
        ])
        with self.settings(OPENTORCH_LOG_DIR=str(folder)):
            series = session_history('session-20261218-235958.csv')
        self.assertEqual([p[1] for p in series['Z1']], [25, 27])
        self.assertEqual(series['Z1'][1][0] - series['Z1'][0][0], 2500)     # over midnight
        self.assertEqual([p[1] for p in series['T1']], [24])
        self.assertNotIn('T2', series)          # open probe
        self.assertNotIn('Z2', series)          # no reply

    def test_only_a_log_name(self):
        for bad in ('../etc/passwd', '/tmp/session-20261218-120000.csv', 'session-x.csv', '', None):
            self.assertEqual(session_history(bad), {}, bad)
