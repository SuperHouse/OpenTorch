import copy
from datetime import timedelta
from decimal import Decimal
from io import StringIO
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import DeviceSettings
from register_satellite.client import RegisterAPIError

from .models import OvenInfo, PasteProfile, SettingsVersion, SyncState
from .sync import SyncError, sync_due, sync_profiles


def _row(row, zones):
    return [{'zone': zone, 'label': label, 'row': row, 'column': column, 'span': span}
            for zone, label, column, span in zones]


# As Register's GET reflow/oven/ answers for the R350 (register/pyproj/reflow/r350.py).
OVEN = {
    'id': 1,
    'name': 'Reflow 1',
    'oven_type': {
        'id': 1,
        'name': 'Torch R350',
        'zone_count': 12,
        'zone_layout': sorted(
            _row('top', [(1, 'T1', 1, 1), (3, 'T2', 2, 1), (5, 'T3', 3, 1), (7, 'T4', 4, 1), (9, 'Conv.', 5, 3)])
            + _row('bottom', [(2, 'B1', 1, 1), (4, 'B2', 2, 1), (6, 'B3', 3, 1), (8, 'B4', 4, 1),
                              (10, 'B5', 5, 1), (11, 'B6', 6, 1), (12, 'B7', 7, 1)]),
            key=lambda z: z['zone']),
        'sv_max': 280,
        'belt_hz_min': 1.0,
        'belt_hz_max': 15.0,
    },
}

PROFILE = {
    'id': 2, 'name': 'AIM M8 SAC305', 'paste': 'AIM M8 no-clean', 'alloy': 'SAC305',
    'liquidus_c': 217, 'notes': '',
    'points': [
        {'phase': 'START', 'time_s': 0, 'temp_c': 25},
        {'phase': 'HEAT', 'time_s': 90, 'temp_c': 150},
        {'phase': 'SOAK', 'time_s': 160, 'temp_c': 200},
        {'phase': 'SPIKE', 'time_s': 225, 'temp_c': 240},
        {'phase': 'COOL', 'time_s': 300, 'temp_c': 100},
    ],
}

VERSION = {
    'id': 12, 'settings_id': 3, 'name': 'Trial 1', 'oven_type_id': 1, 'version': 2,
    'created_dt': '2026-12-16T09:15:00Z', 'notes': 'Zone 12 up 5 °C', 'source': 'REGISTER',
    'created_by': 'Jane Operator', 'operator_email': '', 'based_on_id': 11,
    'zone_svs': [180, 180, 175, 175, 170, 170, 170, 170, 160, 160, 255, 265],
    'belt_hz': 5.8,
    'profile': PROFILE,
}


def version(**changes):
    data = copy.deepcopy(VERSION)
    data.update(changes)
    return data


class FakeResponse:
    def __init__(self, data):
        self.data = data

    def json(self):
        if isinstance(self.data, Exception):
            raise self.data
        return self.data


class FakeClient:
    """Answers like RegisterClient.get() for the two reflow endpoints."""

    def __init__(self, oven=OVEN, settings=None, error=None):
        self.answers = {'reflow/oven/': oven, 'reflow/settings/': [VERSION] if settings is None else settings}
        self.error = error
        self.calls = []

    def get(self, path, params=None):
        self.calls.append(path)
        if self.error:
            raise self.error
        return FakeResponse(self.answers[path])


class SyncTest(TestCase):
    def test_first_sync_fills_the_cache(self):
        result = sync_profiles(FakeClient())
        self.assertEqual((result.listed, result.new, result.skipped), (1, 1, []))

        oven = OvenInfo.current()
        self.assertEqual(oven.name, 'Reflow 1')
        self.assertEqual(oven.oven_type_name, 'Torch R350')
        self.assertEqual(oven.sv_max, 280)
        self.assertEqual(oven.belt_hz_max, Decimal('15'))

        profile = PasteProfile.objects.get()
        self.assertEqual((profile.register_id, profile.liquidus_c), (2, 217))
        self.assertEqual(profile.points[3], {'phase': 'SPIKE', 'time_s': 225, 'temp_c': 240})

        v = SettingsVersion.objects.get()
        self.assertEqual((v.register_id, v.settings_id, v.version), (12, 3, 2))
        self.assertEqual(v.belt_hz, Decimal('5.80'))
        self.assertEqual(v.zone_svs[11], 265)
        self.assertEqual(v.profile, profile)
        self.assertEqual(v.source, 'REGISTER')
        self.assertEqual(v.based_on_id, 11)
        self.assertTrue(v.listed)

        state = SyncState.get_solo()
        self.assertIsNotNone(state.last_success_dt)
        self.assertEqual(state.last_error, '')

    def test_second_sync_adds_nothing(self):
        sync_profiles(FakeClient())
        result = sync_profiles(FakeClient())
        self.assertEqual((result.listed, result.new), (1, 0))
        self.assertEqual(SettingsVersion.objects.count(), 1)

    def test_a_saved_version_is_never_changed(self):
        sync_profiles(FakeClient())
        sync_profiles(FakeClient(settings=[version(belt_hz=9.0, name='Renamed')]))
        v = SettingsVersion.objects.get()
        self.assertEqual((v.belt_hz, v.name), (Decimal('5.80'), 'Trial 1'))

    def test_the_paste_profile_is_updated(self):
        sync_profiles(FakeClient())
        changed = copy.deepcopy(PROFILE)
        changed['liquidus_c'] = 218
        changed['name'] = 'AIM M8'
        sync_profiles(FakeClient(settings=[version(profile=changed)]))
        profile = PasteProfile.objects.get()
        self.assertEqual((profile.name, profile.liquidus_c), ('AIM M8', 218))

    def test_a_newer_version_replaces_the_old_one_in_the_list(self):
        sync_profiles(FakeClient())
        sync_profiles(FakeClient(settings=[version(id=13, version=3, based_on_id=12)]))
        self.assertEqual(SettingsVersion.objects.count(), 2)
        self.assertFalse(SettingsVersion.objects.get(register_id=12).listed)
        self.assertTrue(SettingsVersion.objects.get(register_id=13).listed)

    def test_a_set_deleted_in_register_is_kept_but_not_listed(self):
        sync_profiles(FakeClient())
        result = sync_profiles(FakeClient(settings=[]))
        self.assertEqual(result.listed, 0)
        v = SettingsVersion.objects.get()
        self.assertFalse(v.listed)

    def test_version_for_another_oven_type_skipped(self):
        result = sync_profiles(FakeClient(settings=[version(oven_type_id=2), version(id=13, settings_id=4)]))
        self.assertEqual(result.listed, 1)
        self.assertEqual(len(result.skipped), 1)
        self.assertIn('another type of oven', result.skipped[0])
        self.assertIn('another type of oven', SyncState.get_solo().last_warnings)

    def test_bad_versions_skipped(self):
        bad_profile = copy.deepcopy(PROFILE)
        bad_profile['points'] = bad_profile['points'][:4]
        backwards = copy.deepcopy(PROFILE)
        backwards['points'][2]['time_s'] = 80
        cases = {
            'setpoints': version(zone_svs=[180] * 11),
            'not from 0 to 280': version(zone_svs=[180] * 11 + [300]),
            'zone 2': version(zone_svs=[180, -1] + [180] * 10),
            'belt': version(belt_hz=20),
            'points': version(profile=bad_profile),
            'go up': version(profile=backwards),
            'no paste profile': version(profile=None),
            'source': version(source='ELSEWHERE'),
            'no id': version(id='12'),
            'cannot read': version(belt_hz='fast'),
        }
        for expected, data in cases.items():
            with self.subTest(expected):
                result = sync_profiles(FakeClient(settings=[data]))
                self.assertEqual(result.listed, 0)
                self.assertIn(expected, result.skipped[0])
        self.assertEqual(SettingsVersion.objects.count(), 0)

    def test_zone_off_is_allowed(self):
        result = sync_profiles(FakeClient(settings=[version(zone_svs=[180] * 11 + [0])]))
        self.assertEqual(result.listed, 1)
        self.assertEqual(SettingsVersion.objects.get().sv_range(), '180 °C')

    def test_register_unreachable_changes_nothing(self):
        sync_profiles(FakeClient())
        error = RegisterAPIError('Connection refused', status_code=None)
        with self.assertRaises(SyncError) as caught:
            sync_profiles(FakeClient(error=error))
        self.assertTrue(caught.exception.offline)
        self.assertTrue(SettingsVersion.objects.get().listed)
        state = SyncState.get_solo()
        self.assertIn('cannot be reached', state.last_error)
        self.assertLess(state.last_success_dt, state.last_attempt_dt)

    def test_register_refuses(self):
        error = RegisterAPIError('Invalid API key', status_code=401)
        with self.assertRaises(SyncError) as caught:
            sync_profiles(FakeClient(error=error))
        self.assertFalse(caught.exception.offline)
        self.assertIn('401', str(caught.exception))

    def test_unreadable_answer_changes_nothing(self):
        sync_profiles(FakeClient())
        for oven, settings in [({'id': 1}, [VERSION]), (OVEN, {'not': 'a list'}), (ValueError('not JSON'), [])]:
            with self.subTest(oven=oven, settings=settings):
                with self.assertRaises(SyncError):
                    sync_profiles(FakeClient(oven=oven, settings=settings))
                self.assertTrue(SettingsVersion.objects.get().listed)
                self.assertIn('cannot read', SyncState.get_solo().last_error)

    def test_success_clears_the_last_error(self):
        with self.assertRaises(SyncError):
            sync_profiles(FakeClient(error=RegisterAPIError('down')))
        sync_profiles(FakeClient())
        self.assertEqual(SyncState.get_solo().last_error, '')

    def test_no_register_settings(self):
        with self.settings(REGISTER_API_URL='', REGISTER_API_KEY=''):
            with self.assertRaises(SyncError) as caught:
                sync_profiles()
        self.assertTrue(caught.exception.offline)


class SyncDueTest(TestCase):
    def set_interval(self, value):
        s = DeviceSettings.get_solo()
        s.profile_sync_interval = value
        s.save()

    def tried(self, minutes_ago):
        state = SyncState.get_solo()
        state.last_attempt_dt = timezone.now() - timedelta(minutes=minutes_ago)
        state.save()

    def test_never_tried_is_due(self):
        self.assertTrue(sync_due())

    def test_every_15_minutes(self):
        self.tried(10)
        self.assertFalse(sync_due())
        self.tried(14.5)    # a 5-minute timer is a little early
        self.assertTrue(sync_due())

    def test_every_hour(self):
        self.set_interval('1h')
        self.tried(30)
        self.assertFalse(sync_due())
        self.tried(61)
        self.assertTrue(sync_due())

    def test_startup_only_is_never_due(self):
        self.set_interval('startup')
        self.assertFalse(sync_due())


class CommandTest(TestCase):
    def run_command(self, *args, client=None):
        out, err = StringIO(), StringIO()
        with mock.patch('profiles.sync.RegisterClient.from_settings', return_value=client or FakeClient()):
            call_command('sync_profiles', *args, stdout=out, stderr=err)
        return out.getvalue(), err.getvalue()

    def test_sync(self):
        out, _ = self.run_command()
        self.assertIn('1 profile from Register, 1 new', out)

    def test_if_due(self):
        self.run_command()
        out, _ = self.run_command('--if-due')
        self.assertIn('Not due', out)
        self.assertEqual(SettingsVersion.objects.count(), 1)

    def test_skipped_versions_reported(self):
        _, err = self.run_command(client=FakeClient(settings=[version(oven_type_id=9)]))
        self.assertIn('Skipped Trial 1 v2', err)

    def test_failure_is_a_command_error(self):
        with self.assertRaises(CommandError):
            self.run_command(client=FakeClient(error=RegisterAPIError('down')))


class ProfilePageTest(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_user(username='op@example.com', email='op@example.com',
                                                    password='pw-for-tests', is_staff=True)
        self.client.force_login(user)

    def test_login_required(self):
        self.client.logout()
        self.assertEqual(self.client.get(reverse('profiles:list')).status_code, 302)

    def test_empty(self):
        response = self.client.get(reverse('profiles:list'))
        self.assertContains(response, 'No profiles yet')
        self.assertContains(response, 'Not yet')

    def test_list_and_selected(self):
        sync_profiles(FakeClient(settings=[version(), version(id=20, settings_id=5, name='Trial 2', version=1)]))
        response = self.client.get(reverse('profiles:list'))
        self.assertContains(response, 'AIM M8 SAC305')
        self.assertContains(response, 'Trial 1 v2 · 5.80 Hz')
        self.assertContains(response, 'Trial 2 v1')
        self.assertContains(response, 'Torch R350 settings')
        self.assertContains(response, 'liquidus 217 °C')
        self.assertContains(response, '265 °C')     # zone 12 in the zone grid
        self.assertContains(response, 'Conv.')
        self.assertContains(response, 'id="target-data"')
        self.assertNotContains(response, 'mm/min')  # no belt calibration yet

        other = SettingsVersion.objects.get(register_id=20)
        response = self.client.get(reverse('profiles:list'), {'v': other.pk})
        self.assertEqual(response.context['selected'], other)

    def test_belt_speed_in_mm_per_min_when_calibrated(self):
        s = DeviceSettings.get_solo()
        s.belt_mm_per_min_per_hz = Decimal('52.5')
        s.save()
        sync_profiles(FakeClient())
        response = self.client.get(reverse('profiles:list'))
        self.assertContains(response, 'about 304 mm/min')   # 5.8 Hz × 52.5

    def test_unlisted_version_not_shown(self):
        sync_profiles(FakeClient())
        sync_profiles(FakeClient(settings=[]))
        response = self.client.get(reverse('profiles:list'))
        self.assertContains(response, 'No profiles yet')

    def test_last_error_shown(self):
        with self.assertRaises(SyncError):
            sync_profiles(FakeClient(error=RegisterAPIError('Connection refused')))
        response = self.client.get(reverse('profiles:list'))
        self.assertContains(response, 'Register cannot be reached')

    def test_update_now(self):
        with mock.patch('profiles.sync.RegisterClient.from_settings', return_value=FakeClient()):
            response = self.client.post(reverse('profiles:sync'), follow=True)
        self.assertContains(response, '1 profile from Register, 1 new.')
        self.assertContains(response, 'alert-success')

    def test_update_now_keeps_the_selection(self):
        with mock.patch('profiles.sync.RegisterClient.from_settings', return_value=FakeClient()):
            response = self.client.post(reverse('profiles:sync'), {'v': '7'})
        self.assertEqual(response['Location'], reverse('profiles:list') + '?v=7')

    def test_update_now_when_register_is_down(self):
        client = FakeClient(error=RegisterAPIError('Connection refused'))
        with mock.patch('profiles.sync.RegisterClient.from_settings', return_value=client):
            response = self.client.post(reverse('profiles:sync'), follow=True)
        self.assertContains(response, 'The oven keeps the profiles it has.')
        self.assertContains(response, 'alert-danger')

    def test_update_now_needs_post(self):
        self.assertEqual(self.client.get(reverse('profiles:sync')).status_code, 405)


class SparklineTest(TestCase):
    def test_points_scaled_into_the_box(self):
        profile = PasteProfile(name='p', liquidus_c=217, points=PROFILE['points'])
        spark = profile.sparkline(width=100, height=30, pad=0)
        first, *_, last = spark['points'].split()
        self.assertEqual(first, f'0.0,{round(30 - 30 * 25 / 240, 1)}')
        self.assertEqual(last.split(',')[0], '100.0')
        self.assertEqual(spark['liquidus_y'], round(30 - 30 * 217 / 240, 1))
