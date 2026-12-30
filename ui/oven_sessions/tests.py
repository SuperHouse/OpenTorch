"""Tests of the session history and the upload queue. The session files are written here the
way opentorchd writes them (controller/oven/sessionrecord.py, oven/sessionlog.py); a test
against the real service is in operator_view/tests.py."""
import json
import shutil
import tempfile
import uuid
from datetime import datetime, timedelta
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from register_satellite.client import RegisterAPIError

from core.models import DeviceSettings, ElectricityPrice
from profiles.sync import sync_profiles
from profiles.tests import FakeClient, version

from . import records, uploads
from .models import ProbePass, Upload

User = get_user_model()

HEAT_ON = '2026-12-18T14:40:06.000+11:00'
LOG_HEADER = 'time,elapsed_s,state,device,pv,out,sv,note\n'


def write_session(folder, name='session-20261218-144002.csv', status=None, rows=None, **changes):
    """A log and its record as opentorchd leaves them after a session that was stopped and
    has cooled down. `changes` replace fields of the record."""
    data = {
        'format': 1, 'uuid': str(uuid.uuid4()), 'log': name,
        'profile': {'name': 'AIM M8 SAC305: Trial 1 v2', 'belt_hz': 5.8, 'source': 'register',
                    'version': '12', 'draft': False, 'setpoints': [180] * 10 + [255, 260]},
        'user': 'op@example.com', 'from': 'KIOSK',
        'heat_on': HEAT_ON, 'heat_on_s': 3.6, 'ready_s': 423.6, 'heat_off_s': 1203.6,
        'end_reason': 'stopped', 'end_text': 'stop by op@example.com', 'misses': 2,
        'changes': [], 'log_closed': True,
    }
    data.update(changes)
    if rows is None:
        rows = ['14:40:02.736,0.0,event,,,,,start requested',
                '14:40:06.316,3.6,event,,,,,"HEAT ON: Z1, Z2"',
                '14:40:08.000,5.3,heating,Z1,25,100,180,',
                '14:40:08.100,5.4,heating,T1,22,100,375,',
                '14:40:08.200,5.5,heating,T2,1360,0,375,open',
                '14:40:09.000,6.3,heating,Z1,,,,miss: no reply',
                '14:47:06.000,423.6,event,,,,,STATE HEATING -> READY: every zone within 10',
                '15:00:06.000,1203.6,event,,,,,HEAT OFF (stop by op@example.com)',
                '15:05:00.000,1497.0,cooling,Z1,120,0,180,']
    (folder / name).write_text(LOG_HEADER + '\n'.join(rows) + '\n')
    (folder / name).with_suffix('.json').write_text(json.dumps(data))
    return data


class FakePost:
    def __init__(self, data):
        self.data = data

    def json(self):
        return self.data


class UploadClient:
    """Answers like RegisterClient.post() for POST reflow/sessions/."""

    def __init__(self, error=None):
        self.error = error
        self.sent = []

    def post(self, path, json=None, data=None, files=None):
        name, f, kind = files['log_file']
        self.sent.append({'path': path, 'data': __import__('json').loads(data['data']),
                          'file_name': name, 'log': f.read(), 'kind': kind})
        if self.error:
            raise self.error
        return FakePost({'id': 31, 'session_uuid': self.sent[-1]['data']['session_uuid']})


class LogDirTestCase(TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix='otlogs'))
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        patcher = override_settings(OPENTORCH_LOG_DIR=self.dir)
        patcher.enable()
        self.addCleanup(patcher.disable)


class RecordsTest(LogDirTestCase):
    def test_read_and_times(self):
        data = write_session(self.dir)
        s = records.read(data['log'])
        self.assertEqual(s.uuid, data['uuid'])
        self.assertEqual(s.heat_on_dt().isoformat(), '2026-12-18T14:40:06+11:00')
        self.assertEqual(s.ready_dt() - s.heat_on_dt(), timedelta(seconds=420))
        self.assertEqual(s.heat_off_dt() - s.heat_on_dt(), timedelta(seconds=1200))
        self.assertEqual((s.heating_s(), s.ready_after_s()), (1200, 420))

    def test_only_session_names_and_good_records(self):
        write_session(self.dir)
        for bad in ['../x.csv', 'session-20261218-144002.json', 'run-20261104-1951.csv', '', None]:
            self.assertIsNone(records.read(bad), bad)
        write_session(self.dir, 'session-20261218-150000.csv', format=2)
        write_session(self.dir, 'session-20261218-160000.csv', heat_on=None)   # refused at heat-on
        (self.dir / 'session-20261218-170000.json').write_text('{not json')
        (self.dir / 'session-20261218-170000.csv').write_text(LOG_HEADER)
        (self.dir / 'run-20261104-1951.csv').write_text(LOG_HEADER)            # before records
        self.assertEqual([s.log for s in records.all_sessions()], ['session-20261218-144002.csv'])

    def test_newest_first(self):
        write_session(self.dir, 'session-20261217-090000.csv')
        write_session(self.dir, 'session-20261218-090000.csv')
        write_session(self.dir, 'session-20261218-090000-2.csv')
        self.assertEqual([s.log for s in records.all_sessions()],
                         ['session-20261218-090000.csv', 'session-20261218-090000-2.csv',
                          'session-20261217-090000.csv'])

    def test_state(self):
        name = 'session-20261218-144002.csv'
        open_record = records.Session(write_session(self.dir, log_closed=False, heat_off_s=None,
                                                    end_reason=None))
        self.assertEqual(records.state(open_record, None), records.UNKNOWN)
        now = {'heating': True, 'logging': True, 'session': {'log': name}}
        self.assertEqual(records.state(open_record, now), records.RUNNING)
        cooling = {'heating': False, 'logging': True, 'session': {'log': name}}
        self.assertEqual(records.state(open_record, cooling), records.RUNNING)
        other = {'heating': True, 'logging': True, 'session': {'log': 'session-20261219-080000.csv'}}
        self.assertEqual(records.state(open_record, other), records.ENDED)     # cut short
        closed = records.Session(write_session(self.dir))
        self.assertEqual(records.state(closed, None), records.ENDED)

    def test_cut_short_ends_at_the_last_row(self):
        s = records.Session(write_session(self.dir, log_closed=False, heat_off_s=None,
                                          end_reason=None, end_text=None))
        done = records.completed(s)
        self.assertTrue(done.cut_short)
        self.assertEqual(done.data['heat_off_s'], 1497.0)
        self.assertEqual(done.data['end_reason'], 'fault')
        self.assertIn('opentorchd ended', done.data['end_text'])
        self.assertIs(records.completed(records.Session(write_session(self.dir))).cut_short, False)

    def test_chart(self):
        data = write_session(self.dir)
        chart = records.chart(records.read(data['log']))
        self.assertEqual(chart['zones'], {'Z1': [[0.028, 25], [24.89, 120]]})   # minutes from heat-on
        self.assertEqual(chart['probes'], {'T1': [[0.03, 22]]})                # T2 is open
        self.assertEqual(chart['events'][1], [0.0, 'HEAT ON: Z1, Z2'])


class UploadTest(LogDirTestCase):
    def setUp(self):
        super().setUp()
        sync_profiles(FakeClient(settings=[version(id=12)]))

    def test_scan_makes_one_upload_per_ended_session(self):
        write_session(self.dir)
        write_session(self.dir, 'session-20261218-160000.csv', log_closed=False, heat_off_s=None,
                      end_reason=None)
        now = {'heating': True, 'logging': True, 'session': {'log': 'session-20261218-160000.csv'}}
        made = uploads.scan(status=now)
        self.assertEqual([u.log_name for u in made], ['session-20261218-144002.csv'])
        self.assertEqual(made[0].state, Upload.State.WAITING)
        self.assertEqual(uploads.scan(status=now), [])                      # once only

    def test_settings_not_from_register_are_local_only(self):
        write_session(self.dir, profile={'name': 'cli', 'belt_hz': None, 'source': 'cli', 'version': '',
                                         'draft': False, 'setpoints': [60] + [0] * 11})
        [upload] = uploads.scan(status=None)
        self.assertEqual(upload.state, Upload.State.LOCAL)
        self.assertIn('not from Register', upload.last_error)

    def test_uploads_off_sends_nothing(self):
        write_session(self.dir)
        client = UploadClient()
        with override_settings(OPENTORCH_UPLOADS=False):
            result = uploads.upload_waiting(client=client, now_too=True, status=None)
        self.assertIn('uploads are off', result.summary())
        self.assertEqual(Upload.objects.get().state, Upload.State.WAITING)     # still waiting
        self.assertEqual(client.sent, [])

    def test_simulated_sessions_are_local_only(self):
        write_session(self.dir, simulated=True)             # settings from Register, but --fake
        [upload] = uploads.scan(status=None)
        self.assertEqual(upload.state, Upload.State.LOCAL)
        self.assertIn('simulated', upload.last_error)

    def test_payload(self):
        data = write_session(self.dir, changes=[{'at_s': 603.6, 'user': 'jo@example.com', 'version': '3',
                                                 'setpoints': [181] * 12, 'belt_hz': 6.0}])
        p = uploads.payload(records.read(data['log']))
        self.assertEqual(p['session_uuid'], data['uuid'])
        self.assertEqual((p['settings_version_id'], p['profile_id']), (12, 2))
        self.assertEqual(p['settings_snapshot'], {
            'name': 'AIM M8 SAC305: Trial 1 v2', 'draft': False, 'zone_svs': data['profile']['setpoints'],
            'belt_hz': 5.8, 'revisions': [{'revision': 3, 'at_s': 603.6, 'zone_svs': [181] * 12, 'belt_hz': 6.0}]})
        self.assertEqual((p['operator_email'], p['started_from']), ('op@example.com', 'KIOSK'))
        self.assertEqual(p['heat_on_dt'], '2026-12-18T14:40:06+11:00')
        self.assertEqual(p['ready_dt'], '2026-12-18T14:47:06+11:00')
        self.assertEqual(p['heat_off_dt'], '2026-12-18T15:00:06+11:00')
        self.assertEqual((p['end_reason'], p['fault_reason'], p['bus_misses'], p['passes']),
                         ('STOPPED', '', 2, []))

    def test_end_reasons(self):
        for reason, text, expected in [('fault', 'over-temperature Z3', ('FAULT', 'over-temperature Z3')),
                                       ('no UI', 'no UI for 5 min', ('NO_UI', 'no UI for 5 min')),
                                       ('service stopped', 'opentorchd stopped', ('STOPPED', 'opentorchd stopped'))]:
            with self.subTest(reason):
                data = write_session(self.dir, end_reason=reason, end_text=text, ready_s=None, user='jon')
                p = uploads.payload(records.read(data['log']))
                self.assertEqual((p['end_reason'], p['fault_reason']), expected)
                self.assertIsNone(p['ready_dt'])
                self.assertEqual(p['operator_email'], '')               # not an email: ovenctl's user

    def test_upload(self):
        data = write_session(self.dir)
        client = UploadClient()
        result = uploads.upload_waiting(client, status=None)
        self.assertEqual(len(result.uploaded), 1)
        [sent] = client.sent
        self.assertEqual(sent['path'], 'reflow/sessions/')
        self.assertEqual(sent['data']['session_uuid'], data['uuid'])
        self.assertEqual((sent['file_name'], sent['kind']), (data['log'], 'text/csv'))
        self.assertTrue(sent['log'].startswith(LOG_HEADER.encode()))
        upload = Upload.objects.get()
        self.assertEqual((upload.state, upload.register_id, upload.attempts), (Upload.State.UPLOADED, 31, 1))
        self.assertEqual(uploads.upload_waiting(client, status=None).summary(), 'Nothing to upload.')
        self.assertEqual(len(client.sent), 1)

    def test_no_answer_waits_longer_each_time_and_stops_the_round(self):
        write_session(self.dir)
        write_session(self.dir, 'session-20261218-160000.csv')
        client = UploadClient(error=RegisterAPIError('Could not reach Register: timeout'))
        result = uploads.upload_waiting(client, status=None)
        self.assertEqual(len(client.sent), 1)                  # the second is not tried
        self.assertEqual(result.error, 'Register cannot be reached.')
        upload = Upload.objects.get(log_name='session-20261218-144002.csv')
        self.assertEqual(upload.state, Upload.State.WAITING)
        self.assertAlmostEqual((upload.next_try_dt - timezone.now()).total_seconds(), 60, delta=5)
        # next round: the first is not due yet, the second (never tried) is
        uploads.upload_waiting(client, status=None)
        self.assertEqual([s['file_name'] for s in client.sent],
                         ['session-20261218-144002.csv', 'session-20261218-160000.csv'])
        for attempts, minutes in [(2, 2), (3, 5), (5, 30), (6, 60), (9, 60)]:
            upload.attempts = attempts
            uploads._retry(upload, 'x')
            self.assertAlmostEqual((upload.next_try_dt - timezone.now()).total_seconds(), minutes * 60, delta=5)
        uploads.upload_waiting(client, now_too=True, status=None)       # "Upload now"
        self.assertEqual(len(client.sent), 3)

    def test_server_error_goes_on_to_the_next(self):
        write_session(self.dir)
        write_session(self.dir, 'session-20261218-160000.csv')
        client = UploadClient(error=RegisterAPIError('Server Error', status_code=500))
        result = uploads.upload_waiting(client, status=None)
        self.assertEqual((len(client.sent), len(result.failed)), (2, 2))
        self.assertIn('500', Upload.objects.first().last_error)

    def test_refused(self):
        data = write_session(self.dir)
        client = UploadClient(error=RegisterAPIError('heat_off_dt: Heat off is before heat on.', status_code=400))
        result = uploads.upload_waiting(client, status=None)
        self.assertEqual(len(result.refused), 1)
        upload = Upload.objects.get()
        self.assertEqual(upload.state, Upload.State.REFUSED)
        self.assertIn('Heat off is before heat on', upload.last_error)
        uploads.upload_waiting(client, now_too=True, status=None)
        self.assertEqual(len(client.sent), 1)                  # never again by itself
        uploads.try_again(upload)
        client.error = None
        uploads.upload_waiting(client, status=None)
        self.assertEqual(Upload.objects.get().state, Upload.State.UPLOADED)
        self.assertEqual(client.sent[-1]['data']['session_uuid'], data['uuid'])

    def test_missing_log_is_refused(self):
        data = write_session(self.dir)
        uploads.scan(status=None)
        (self.dir / data['log']).unlink()
        uploads.upload_waiting(UploadClient(), status=None)
        upload = Upload.objects.get()
        self.assertEqual(upload.state, Upload.State.REFUSED)
        self.assertIn('log cannot be read', upload.last_error)

    def test_command(self):
        write_session(self.dir)
        with self.settings(REGISTER_API_URL='', REGISTER_API_KEY=''):
            call_command('upload_sessions', stdout=open('/dev/null', 'w'))
        upload = Upload.objects.get()
        self.assertEqual(upload.state, Upload.State.WAITING)
        self.assertIn('must both be configured', upload.last_error)


class PageTest(LogDirTestCase):
    def setUp(self):
        super().setUp()
        self.user = User.objects.create_user(username='op@example.com', email='op@example.com',
                                             password='pw-for-tests', is_staff=True)
        self.client.force_login(self.user)

    def test_login_required(self):
        self.client.logout()
        self.assertEqual(self.client.get(reverse('oven_sessions:list')).status_code, 302)

    def test_empty(self):
        response = self.client.get(reverse('oven_sessions:list'))
        self.assertContains(response, 'No sessions yet.')

    def test_list_and_detail(self):
        write_session(self.dir)
        write_session(self.dir, 'session-20261218-160000.csv', end_reason='fault',
                      end_text='over-temperature: Z3 312 °C', heat_on='2026-12-18T16:00:04.000+11:00')
        response = self.client.get(reverse('oven_sessions:list'))
        self.assertContains(response, 'Fault: over-temperature: Z3 312 °C', count=2)   # row and detail
        self.assertContains(response, 'Stopped by op@example.com')
        self.assertContains(response, 'session-data')                                   # the chart
        self.assertEqual(Upload.objects.count(), 2)

        response = self.client.get(reverse('oven_sessions:list') + '?log=session-20261218-144002.csv')
        self.assertContains(response, 'Touchscreen')
        self.assertContains(response, '<dt>Time to ready</dt><dd>7 min</dd>', html=True)
        response = self.client.get(reverse('oven_sessions:list') + '?f=faults')
        self.assertNotContains(response, 'Stopped by op@example.com')
        response = self.client.get(reverse('oven_sessions:list') + '?f=not-uploaded')
        self.assertContains(response, 'Waiting')

    def test_energy_and_cost(self):
        """Issue #12: Z1 at 625 W for 1198.3 s, and 1 kW of base load for 1493.4 s."""
        write_session(self.dir)
        s = DeviceSettings.get_solo()
        s.base_load_w = 1000
        s.save()
        response = self.client.get(reverse('oven_sessions:list'))
        self.assertContains(response, '0.62 kWh')
        self.assertContains(response, 'heaters 0.21, base load 0.41')
        self.assertNotContains(response, 'Energy cost')
        self.assertContains(response, 'id="power-chart"')
        self.assertEqual(response.context['chart']['power']['base_w'], 1000)
        ElectricityPrice.objects.create(price='0.5')
        response = self.client.get(reverse('oven_sessions:list'))
        self.assertContains(response, '$0.31')
        self.assertContains(response, 'At $0.50/kWh')
        # a price from after the session does not change it
        ElectricityPrice.objects.create(from_dt=datetime.fromisoformat(HEAT_ON) + timedelta(days=1), price='2')
        self.assertContains(self.client.get(reverse('oven_sessions:list')), '$0.31')
        # from heat-on + 1200 s (heat-off): 0.54 kWh at $0.50, then 0.08 kWh at $2
        ElectricityPrice.objects.create(from_dt=datetime.fromisoformat(HEAT_ON) + timedelta(seconds=1200), price='2')
        response = self.client.get(reverse('oven_sessions:list'))
        self.assertContains(response, '$0.43')
        self.assertContains(response, 'At $0.50, then $2.00/kWh')

    def test_upload_now_and_try_again(self):
        write_session(self.dir)
        response = self.client.post(reverse('oven_sessions:upload_now'), {'f': 'all'})
        self.assertRedirects(response, reverse('oven_sessions:list') + '?f=all', fetch_redirect_response=False)
        upload = Upload.objects.get()
        self.assertEqual(upload.state, Upload.State.WAITING)          # the test Register never answers
        self.assertEqual(upload.last_error, 'Register cannot be reached.')
        url = reverse('oven_sessions:try_again', args=[upload.log_name])
        self.assertEqual(self.client.post(url).status_code, 404)      # only for a refused upload
        upload.state = Upload.State.REFUSED
        upload.save()
        self.client.post(url)
        self.assertEqual(Upload.objects.get().state, Upload.State.WAITING)

    def test_log_file(self):
        data = write_session(self.dir)
        response = self.client.get(reverse('oven_sessions:log_file', args=[data['log']]))
        self.assertEqual(response['Content-Type'], 'text/csv')
        self.assertTrue(b''.join(response.streaming_content).startswith(LOG_HEADER.encode()))
        for bad in ['session-20261218-999999.csv', 'x.csv']:
            self.assertEqual(self.client.get(reverse('oven_sessions:log_file', args=[bad])).status_code, 404)

    def test_pages_send_the_heartbeat(self):
        response = self.client.get(reverse('oven_sessions:list'))
        self.assertContains(response, 'js/heartbeat.js')
        self.assertContains(response, reverse('oven_heartbeat'))

    def test_called_logs(self):
        response = self.client.get(reverse('oven_sessions:list'))
        self.assertContains(response, 'OpenTorch: Logs')            # the browser tab
        self.assertContains(response, '<h1 class="op-page-title">Logs</h1>', html=True)
        self.assertNotContains(response, 'Session history')


def pass_rows(start=600.0, peak=245, step=2.5, tail_c=30):
    """Log rows of probe T1 for one pass: 25 °C, up to `peak` in about 4 minutes, then down."""
    rows, t, v = [], start, 25.0
    up = True
    while True:
        rows.append(f'14:50:00.000,{t:.1f},ready,T1,{v:.0f},100,375,')
        if up:
            v += 2.0 if v < 150 else 0.8 if v < 200 else 1.6
            up = v < peak
        else:
            v -= 3.0
            if v <= tail_c:
                rows.append(f'14:59:00.000,{t + step:.1f},ready,T1,{tail_c},100,375,')
                break
        t += step
    return rows


class PassTest(LogDirTestCase):
    def setUp(self):
        super().setUp()
        sync_profiles(FakeClient(settings=[version()]))
        self.user = User.objects.create_user('op@example.com', 'op@example.com', 'pw', is_staff=True)
        self.client.force_login(self.user)

    def write(self, rows, **changes):
        base = ['14:40:02.736,0.0,event,,,,,start requested',
                '14:40:06.316,3.6,event,,,,,"HEAT ON: Z1, Z2"']
        return write_session(self.dir, rows=base + rows, **changes)

    def test_found_and_measured(self):
        from . import passes
        self.write(pass_rows())
        session = records.read('session-20261218-144002.csv')
        paste = passes.paste_for(session)
        self.assertEqual(paste.register_id, 2)
        target = passes.target_for(paste)
        self.assertEqual((target.heat, target.liquidus), ((150, 90), 217))
        [found] = passes.find(session, target)
        self.assertTrue(found.complete)
        self.assertIsNone(found.revision)                # not a draft
        m = found.register_measures()
        self.assertEqual(m['peak_c'], 245)
        self.assertGreater(m['tal_s'], 0)
        rows = passes.comparison(found, target)
        self.assertEqual(rows[0]['label'], 'Peak')
        self.assertEqual(rows[0]['measured'], 245)

    def test_draft_revision_at_the_pass(self):
        from . import passes
        profile = {'name': 'x (draft)', 'source': 'draft:1', 'version': '2', 'draft': True, 'paste_id': 2,
                   'setpoints': [180] * 12, 'belt_hz': 5.8}
        self.write(pass_rows(start=900), profile=profile,
                   changes=[{'at_s': 500, 'user': 'op', 'version': '3', 'setpoints': [180] * 12, 'belt_hz': 5.8},
                            {'at_s': 2000, 'user': 'op', 'version': '4', 'setpoints': [180] * 12, 'belt_hz': 5.8}])
        [found] = passes.find(records.read('session-20261218-144002.csv'))
        self.assertEqual(found.revision, 3)

    def test_not_over_yet(self):
        from . import passes
        rows = pass_rows()[:60]                          # still above 40 °C at the end of the log
        self.write(rows, heat_off_s=None, end_reason=None, log_closed=False)
        [found] = passes.find(records.read('session-20261218-144002.csv'))
        self.assertFalse(found.complete)
        r = self.client.post(reverse('oven_sessions:pass_decide', args=['session-20261218-144002.csv']),
                             {'start_s': found.key, 'action': 'save'})
        self.assertFalse(ProbePass.objects.exists())
        self.assertEqual(r.status_code, 302)

    def test_over_below_100(self):
        """2026-12-28: the board leaves the oven at about 100 °C and cools slowly on the
        conveyor; the pass is over below 100 °C, in a session that is still running."""
        from . import passes
        self.write(pass_rows(tail_c=80), heat_off_s=None, end_reason=None, log_closed=False)
        [found] = passes.find(records.read('session-20261218-144002.csv'))
        self.assertTrue(found.complete)
        self.assertLess(found.trace[-1][1], 100)
        self.assertGreaterEqual(found.trace[-2][1], 100)

    def test_page_save_discard(self):
        self.write(pass_rows() + pass_rows(start=1500, peak=235))
        url = reverse('oven_sessions:passes', args=['session-20261218-144002.csv'])
        page = self.client.get(url)
        self.assertContains(page, 'Probe pass 2')
        self.assertContains(page, 'Time above liquidus (217 °C)')
        page = self.client.get(url + '?n=1')
        found = page.context['found']
        self.client.post(reverse('oven_sessions:pass_decide', args=['session-20261218-144002.csv']),
                         {'start_s': found.key, 'action': 'save'})
        pp = ProbePass.objects.get()
        self.assertEqual((pp.state, pp.upload_state, pp.by), ('SAVED', 'WAITING', 'op@example.com'))
        self.assertEqual(pp.measures['peak_c'], 245)
        self.client.post(reverse('oven_sessions:pass_decide', args=['session-20261218-144002.csv']),
                         {'start_s': found.key, 'action': 'discard'})
        pp.refresh_from_db()
        self.assertEqual((pp.state, pp.upload_state), ('DISCARDED', ''))
        self.assertContains(self.client.get(reverse('oven_sessions:list')), '2</a>')

    def test_no_pass(self):
        self.write([])
        page = self.client.get(reverse('oven_sessions:passes', args=['session-20261218-144002.csv']))
        self.assertContains(page, 'No probe pass in this session yet')

    def test_saved_pass_goes_with_its_session(self):
        self.write(pass_rows())
        url = reverse('oven_sessions:passes', args=['session-20261218-144002.csv'])
        found = self.client.get(url).context['found']
        self.client.post(reverse('oven_sessions:pass_decide', args=['session-20261218-144002.csv']),
                         {'start_s': found.key, 'action': 'save'})
        client = UploadClient()
        uploads.upload_waiting(client=client, now_too=True, status=None)
        [sent] = client.sent[0]['data']['passes']
        self.assertEqual(sent['peak_c'], 245)
        self.assertEqual(sent['start_s'], found.key)
        self.assertEqual(ProbePass.objects.get().upload_state, 'UPLOADED')

    def test_pass_saved_after_its_session(self):
        self.write(pass_rows())
        uploads.upload_waiting(client=UploadClient(), now_too=True, status=None)
        found = self.client.get(reverse('oven_sessions:passes', args=['session-20261218-144002.csv'])).context['found']
        self.client.post(reverse('oven_sessions:pass_decide', args=['session-20261218-144002.csv']),
                         {'start_s': found.key, 'action': 'save'})

        class PassClient:
            def __init__(self, error=None):
                self.error, self.sent = error, []

            def post(self, path, json=None, data=None, files=None):
                self.sent.append((path, json))
                if self.error:
                    raise self.error
                return FakePost({'id': 7})

        uuid_ = Upload.objects.get().session_uuid
        failing = PassClient(RegisterAPIError('Not found.', 404))
        uploads.upload_waiting(client=failing, now_too=True, status=None)
        self.assertEqual(failing.sent[0][0], f'reflow/sessions/{uuid_}/passes/')
        pp = ProbePass.objects.get()
        self.assertEqual(pp.upload_state, 'WAITING')
        self.assertIsNotNone(pp.next_try_dt)
        result = uploads.upload_waiting(client=PassClient(), now_too=True, status=None)
        pp.refresh_from_db()
        self.assertEqual((pp.upload_state, pp.register_id), ('UPLOADED', 7))
        self.assertIn('1 probe pass sent', result.summary())

    def test_local_session_makes_its_passes_local(self):
        self.write(pass_rows(), profile={'name': 'TOML', 'source': 'file', 'version': '', 'draft': False,
                                         'setpoints': [180] * 12, 'belt_hz': 5.8})
        found = self.client.get(reverse('oven_sessions:passes', args=['session-20261218-144002.csv'])).context['found']
        self.client.post(reverse('oven_sessions:pass_decide', args=['session-20261218-144002.csv']),
                         {'start_s': found.key, 'action': 'save'})
        uploads.scan(status=None)
        self.assertEqual(ProbePass.objects.get().upload_state, 'LOCAL')
