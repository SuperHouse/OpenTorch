import tempfile
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.staticfiles import finders
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import reverse

from register_satellite.client import RegisterAPIError

from .models import DeviceSettings, ElectricityPrice
from .power import session_energy
from .views import masked_api_key

User = get_user_model()

VENDOR_FILES = [
    'vendor/coreui/css/coreui.min.css',
    'vendor/coreui/js/coreui.bundle.min.js',
    'vendor/coreui-icons/css/free.min.css',
    'vendor/coreui-icons/fonts/CoreUI-Icons-Free.woff',
    'vendor/bootstrap-icons/bootstrap-icons.min.css',
    'vendor/bootstrap-icons/fonts/bootstrap-icons.woff2',
    'vendor/simplebar/simplebar.min.css',
    'vendor/simplebar/simplebar.min.js',
    'vendor/chartjs/chart.umd.js',
]


def make_staff(email='operator@example.com'):
    return User.objects.create_user(username=email, email=email, password='pw-for-tests', is_staff=True)


class PagesNeedLoginTest(TestCase):
    def test_home_redirects_to_login(self):
        response = self.client.get(reverse('home'))
        self.assertRedirects(response, f"{settings.LOGIN_URL}?next=/", fetch_redirect_response=False)

    def test_settings_redirects_when_not_logged_in(self):
        response = self.client.get(reverse('device_settings_edit'))
        self.assertEqual(response.status_code, 302)

    def test_settings_refused_to_a_user_who_is_not_staff(self):
        User.objects.create_user(username='plain', password='pw-for-tests')
        self.client.login(username='plain', password='pw-for-tests')
        response = self.client.get(reverse('device_settings_edit'))
        self.assertEqual(response.status_code, 302)

    def test_login_page_renders(self):
        response = self.client.get(reverse('login'))
        self.assertContains(response, 'Use your Register account')
        self.assertContains(response, 'type="email"')
        self.assertContains(response, 'NO SERVICE')       # the test runner has no opentorchd
        self.assertNotContains(response, 'Recent on this oven')

    def test_login_page_lists_recent_operators(self):
        from datetime import timedelta
        from django.utils import timezone
        User = get_user_model()
        User.objects.create_user('a@example.com', 'a@example.com', 'pw', first_name='Ann', last_name='Lee',
                                 last_login=timezone.now() - timedelta(days=2))
        User.objects.create_user('old@example.com', 'old@example.com', 'pw',
                                 last_login=timezone.now() - timedelta(days=40))
        response = self.client.get(reverse('login'))
        self.assertContains(response, 'Recent on this oven')
        self.assertContains(response, 'data-email="a@example.com"')
        self.assertContains(response, 'Ann Lee')
        self.assertNotContains(response, 'old@example.com')
        self.assertContains(response, 'Someone else')


class LayoutTest(TestCase):
    def setUp(self):
        self.user = make_staff()
        self.client.force_login(self.user)

    def test_settings_renders_with_the_top_bar_and_operator(self):
        response = self.client.get(reverse('device_settings_edit'))
        self.assertContains(response, 'Dashboard')
        self.assertContains(response, 'OpenTorch')
        # A local account without an OperatorProfile shows its Django name.
        self.assertContains(response, 'operator@example.com')

    def test_every_page_has_the_dashboards_bar_and_menu(self):
        """Issue #5: one theme. The other pages have the dashboard's top bar, menu and
        log-out question, with the live state (opbar.js), and no CoreUI sidebar."""
        for name in ('home', 'profiles:list', 'oven_sessions:list', 'device_settings_edit'):
            with self.subTest(name):
                response = self.client.get(reverse(name))
                self.assertContains(response, 'id="op-menu"')
                self.assertContains(response, 'id="op-logout-dialog"')
                self.assertContains(response, 'id="op-bar-config"')
                self.assertContains(response, 'js/opbar.js')
                self.assertNotContains(response, 'id="sidebar"')
        logs = self.client.get(reverse('oven_sessions:list'))
        self.assertContains(logs, 'class="op-menu-item current" aria-current="page"><span>Logs</span>')
        self.assertContains(logs, 'OpBar.live()')
        self.assertContains(logs, 'id="heartbeat-js"')          # safety rule 11
        self.assertNotContains(self.client.get(reverse('home')), 'OpBar.live()')

    def test_pages_load_nothing_from_a_cdn(self):
        for name in ('home', 'device_settings_edit', 'login'):
            response = self.client.get(reverse(name))
            html = response.content.decode()
            self.assertNotIn('cdn.', html, name)
            self.assertNotIn('://unpkg', html, name)

    def test_vendor_files_are_present(self):
        for path in VENDOR_FILES:
            self.assertIsNotNone(finders.find(path), path)

    def test_stylesheet_fonts_are_present(self):
        static = Path(settings.BASE_DIR) / 'static' / 'vendor'
        self.assertTrue((static / 'coreui-icons' / 'fonts' / 'CoreUI-Icons-Free.woff').exists())
        self.assertTrue((static / 'bootstrap-icons' / 'fonts' / 'bootstrap-icons.woff').exists())

    def test_admin_link_only_for_superuser(self):
        response = self.client.get(reverse('home'))
        self.assertNotContains(response, reverse('admin:index'))


class DeviceSettingsTest(TestCase):
    def setUp(self):
        self.client.force_login(make_staff())

    def test_get_solo_is_one_row(self):
        first = DeviceSettings.get_solo()
        second = DeviceSettings.get_solo()
        self.assertEqual(first.pk, second.pk)
        self.assertEqual(DeviceSettings.objects.count(), 1)

    def test_defaults(self):
        s = DeviceSettings.get_solo()
        self.assertEqual(s.profile_sync_interval, '15m')
        self.assertIsNone(s.belt_mm_per_min_per_hz)
        self.assertEqual(s.timezone, 'Australia/Melbourne')
        self.assertTrue(s.ready_chime)
        self.assertTrue(s.fault_chime)

    def post(self, **changes):
        data = {
            'profile_sync_interval': '1h',
            'belt_mm_per_min_per_hz': '',
            'timezone': 'Australia/Melbourne',
            'ready_chime': 'on',
            'base_load_w': '0',
            'electricity_price': '',
            **{f'zone_{n}_w': '625' for n in range(1, 13)},
        }
        data.update(changes)
        return self.client.post(reverse('device_settings_edit'), data)

    def test_save(self):
        response = self.post(belt_mm_per_min_per_hz='52.5')
        self.assertRedirects(response, reverse('device_settings_edit'))
        s = DeviceSettings.get_solo()
        self.assertEqual(s.profile_sync_interval, '1h')
        self.assertEqual(s.belt_mm_per_min_per_hz, Decimal('52.50'))
        self.assertTrue(s.ready_chime)
        self.assertFalse(s.fault_chime)

    def test_belt_calibration_can_be_cleared(self):
        self.post(belt_mm_per_min_per_hz='52.5')
        self.post(belt_mm_per_min_per_hz='')
        self.assertIsNone(DeviceSettings.get_solo().belt_mm_per_min_per_hz)

    def test_belt_calibration_must_be_above_zero(self):
        response = self.post(belt_mm_per_min_per_hz='0')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Give a speed above 0')

    def test_power_settings(self):
        """Issue #12."""
        s = DeviceSettings.get_solo()
        self.assertEqual((s.zone_watts, s.base_load_w, ElectricityPrice.current()), ([625] * 12, 0, None))
        self.assertRedirects(self.post(zone_9_w='900', base_load_w='350', electricity_price='0.3245'),
                             reverse('device_settings_edit'))
        s = DeviceSettings.get_solo()
        self.assertEqual(s.zone_watts, [625] * 8 + [900] + [625] * 3)
        self.assertEqual((s.base_load_w, ElectricityPrice.current()), (350, Decimal('0.3245')))
        page = self.client.get(reverse('device_settings_edit'))
        self.assertContains(page, 'Z9 · Conv.')
        self.assertContains(page, 'value="900"')
        self.assertEqual(page.context['op_bar_config']['power']['zoneW']['Z9'], 900)
        self.assertEqual(page.context['op_bar_config']['power']['baseW'], 350)
        self.assertContains(page, 'id="op-power"')

    def test_a_new_price_starts_now(self):
        """The first price covers all earlier sessions, the next ones start when they are set."""
        self.post(electricity_price='0.30')
        self.post(electricity_price='0.30')         # no change: no row
        self.assertEqual(list(ElectricityPrice.objects.values_list('from_dt', 'price')), [(None, Decimal('0.30'))])
        self.post(electricity_price='0.35')
        self.post(electricity_price='0.36')         # a correction in the same minute (or the next)
        first, *later = ElectricityPrice.objects.all()
        self.assertEqual((first.from_dt, first.price), (None, Decimal('0.30')))
        self.assertLess(datetime.now(timezone.utc) - later[-1].from_dt, timedelta(minutes=2))
        self.assertEqual(ElectricityPrice.current(), Decimal('0.36'))
        self.post(electricity_price='')
        self.assertIsNone(ElectricityPrice.current())
        self.assertEqual(ElectricityPrice.objects.first().price, Decimal('0.30'))

    def prices(self, *rows, initial=0, **extra):
        data = {'form-TOTAL_FORMS': len(rows), 'form-INITIAL_FORMS': initial}
        for n, (pk, from_dt, price) in enumerate(rows):
            data |= {f'form-{n}-id': pk, f'form-{n}-from_dt': from_dt, f'form-{n}-price': price}
        return self.client.post(reverse('electricity_prices'), data | extra)

    def test_price_list(self):
        url = reverse('electricity_prices')
        old = ElectricityPrice.objects.create(price=Decimal('0.3'))
        future = datetime.now(timezone.utc) + timedelta(days=9)
        self.assertRedirects(self.prices((old.pk, '', '0.31'), ('', '2026-07-01T00:00', '0.33'), initial=1), url)
        rows = list(ElectricityPrice.objects.values_list('from_dt', 'price'))
        self.assertEqual(rows, [(None, Decimal('0.31')),        # midnight in Melbourne
                                (datetime(2026, 6, 30, 14, 0, tzinfo=timezone.utc), Decimal('0.33'))])
        ElectricityPrice.objects.create(from_dt=future, price=1)
        self.assertEqual(ElectricityPrice.current(), Decimal('0.33'))
        page = self.client.get(url)
        self.assertContains(page, 'value="2026-07-01T00:00"')
        self.assertContains(self.client.get(reverse('device_settings_edit')), 'From 1-Jul-2026 00:00')
        ids = list(ElectricityPrice.objects.values_list('pk', flat=True))
        self.prices((ids[0], '', '0.31'), (ids[1], '2026-07-01T00:00', '0.33'), initial=2, **{'form-1-DELETE': 'on'})
        self.assertEqual(ElectricityPrice.objects.count(), 2)

    def test_price_list_refuses(self):
        old = ElectricityPrice.objects.create(price=Decimal('0.3'))
        for new in ([('', '', '0.4')], [('', '2026-07-01T00:00', '-1')], [('', 'x', '0.4')],
                    [('', '2026-07-01T00:00', '0.4'), ('', '2026-07-01T00:00', '0.5')]):
            with self.subTest(new):
                self.assertEqual(self.prices((old.pk, '', '0.3'), *new, initial=1).status_code, 200)
        self.assertEqual(ElectricityPrice.objects.count(), 1)
        self.client.logout()
        self.assertEqual(self.client.get(reverse('electricity_prices')).status_code, 302)

    def test_power_settings_refused(self):
        for bad in ({'zone_3_w': ''}, {'zone_3_w': '-1'}, {'zone_3_w': '9999'},
                    {'base_load_w': '-1'}, {'electricity_price': '-0.1'}):
            with self.subTest(bad):
                self.assertEqual(self.post(**bad).status_code, 200)
        self.assertEqual(DeviceSettings.get_solo().zone_watts, [625] * 12)

    def test_unknown_time_zone_refused(self):
        response = self.post(timezone='Mars/Olympus_Mons')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(DeviceSettings.get_solo().timezone, 'Australia/Melbourne')

    @override_settings(REGISTER_API_URL='https://register.example.com', REGISTER_API_KEY='abcdefghijkl1234')
    def test_register_connection_shown_read_only(self):
        response = self.client.get(reverse('device_settings_edit'))
        self.assertContains(response, 'https://register.example.com')
        self.assertContains(response, '1234')
        self.assertNotContains(response, 'abcdefghijkl1234')

    @override_settings(REGISTER_API_URL='', REGISTER_API_KEY='')
    def test_register_connection_not_set(self):
        response = self.client.get(reverse('device_settings_edit'))
        self.assertContains(response, 'Not set')


class PriceMigrationTest(TransactionTestCase):
    def test_a_price_from_before_the_list_is_kept(self):
        from django.db import connection
        from django.db.migrations.executor import MigrationExecutor
        latest = MigrationExecutor(connection).loader.graph.leaf_nodes()
        self.addCleanup(lambda: MigrationExecutor(connection).migrate(latest))
        executor = MigrationExecutor(connection)
        executor.migrate([('core', '0003_power_settings')])
        old = executor.loader.project_state([('core', '0003_power_settings')]).apps
        old.get_model('core', 'DeviceSettings').objects.create(pk=1, electricity_price='0.32')
        MigrationExecutor(connection).migrate(latest)
        self.assertEqual(list(ElectricityPrice.objects.values_list('from_dt', 'price')), [(None, Decimal('0.32'))])


class SessionEnergyTest(TestCase):
    """Issue #12: 1 kW zones, so that 3600 s at 100 % is 1 kWh."""

    def energy(self, rows, heat_off_s=3700, setpoints=(180, 180, 0), base_w=100):
        with tempfile.NamedTemporaryFile('w', suffix='.csv') as f:
            f.write('time,elapsed_s,state,device,pv,out,sv,note\n' + '\n'.join(rows) + '\n')
            f.flush()
            record = {'heat_on_s': 100, 'heat_off_s': heat_off_s, 'profile': {'setpoints': list(setpoints)}}
            return session_energy(f.name, record, {'Z1': 1000, 'Z2': 1000, 'Z3': 1000}, base_w)

    ROWS = ['x,50,idle,Z1,20,100,180,',             # before heat-on: not counted
            'x,100,heating,Z1,20,100,180,',
            'x,100,heating,Z2,20,50,180,',
            'x,100,heating,Z3,20,100,180,',         # not in the session: not counted
            'x,100,heating,T1,20,100,375,',
            'x,1000,heating,Z1,,,,miss: no reply',  # the last output goes on
            'x,1900,heating,Z1,180,0,180,',
            'x,3700,event,,,,,HEAT OFF',
            'x,3702,cooling,Z1,180,80,180,',        # the PID output after heat-off
            'x,7300,cooling,Z2,90,100,180,']

    def test_heaters_to_heat_off_and_base_load_to_the_end(self):
        e = self.energy(self.ROWS)
        self.assertAlmostEqual(e.heaters_kwh, 0.5 + 0.5)
        self.assertAlmostEqual(e.base_kwh, 0.2)

    def test_cost_uses_the_price_of_the_time(self):
        """Z1 0.5 kWh in the first 1800 s after heat-on, Z2 0.5 kWh over 3600 s, base 0.2 kWh
        over 7200 s."""
        e = self.energy(self.ROWS)
        t0 = datetime(2026, 12, 30, 9, 0, tzinfo=timezone.utc)
        at = lambda s: t0 + timedelta(seconds=s - 100)
        cost = lambda *prices: e.cost(list(prices), at)
        half, one = Decimal('0.5'), Decimal('1')
        before, during, after = at(0), at(1900), at(9000)
        self.assertEqual(cost(), (None, []))
        for prices in ([(None, half)], [(before, half)], [(None, half), (after, one)],
                       [(None, one), (before, half)]):
            got, used = cost(*prices)
            self.assertAlmostEqual(got, Decimal('0.6'))
            self.assertEqual(used, [half])
        got, used = cost((None, half), (during, one))      # 0.8 kWh, then 0.4 kWh
        self.assertAlmostEqual(got, Decimal('0.8'))
        self.assertEqual(used, [half, one])
        self.assertEqual(cost((None, None)), (None, []))
        self.assertEqual(cost((None, half), (during, None)), (None, []))    # a part has no price
        self.assertEqual(cost((during, half)), (None, []))
        self.assertEqual(cost((after, half)), (None, []))

    def test_running_session_counts_to_the_last_row(self):
        e = self.energy(self.ROWS[:7], heat_off_s=None)
        self.assertAlmostEqual(e.heaters_kwh, 0.5 + 0.25)
        self.assertAlmostEqual(e.base_kwh, 0.05)

    def test_power_points(self):
        e = self.energy(self.ROWS)
        at = lambda minute: [w for t, w in e.points if t <= minute][-1]
        self.assertEqual((e.points[0], at(20), at(45), at(90)), ([0.0, 1600], 1600, 600, 100))
        self.assertEqual(e.points[-1], [120.0, 100])        # the end of the log
        self.assertLessEqual(len(e.points), 602)
        area = sum(w * (b - t) for (t, w), (b, _) in zip(e.points, e.points[1:])) / 60 / 1000
        self.assertAlmostEqual(area, e.total_kwh, places=2)

    def test_power_points_never_above_the_ratings(self):
        """Slices of an odd width: a slice must not get the energy of the next one."""
        rows = [f'x,{100 + 2.6 * k:.1f},heating,Z{z},20,100,180,' for k in range(1400) for z in (1, 2)]
        for end in (3700, 3733.3, 3741.7):
            points = self.energy(rows, heat_off_s=end).points
            self.assertEqual(max(w for _, w in points), 2100)
            self.assertEqual({w for t, w in points if 1 < t < 59}, {2100})

    def test_no_log(self):
        self.assertIsNone(session_energy('/nonexistent.csv', {'heat_on_s': 0}, {}, 0))


class MaskedApiKeyTest(TestCase):
    def test_masks(self):
        self.assertEqual(masked_api_key(''), '')
        self.assertEqual(masked_api_key('short'), '•••••')
        self.assertEqual(masked_api_key('abcdefghijkl1234'), '••••••••1234')


class RegisterLoginTest(TestCase):
    """The login page uses register_satellite's RegisterAuthBackend (tested in that package).
    These check that it is wired in."""

    @override_settings(REGISTER_API_URL='https://register.example.com', REGISTER_API_KEY='key')
    def test_login_through_register(self):
        profile = {'id': 7, 'email': 'ann@example.com', 'full_name': 'Ann Operator', 'avatar_type': 'initials'}
        with mock.patch('register_satellite.client.RegisterClient.verify_operator', return_value=profile):
            response = self.client.post(reverse('login'), {'username': 'ann@example.com', 'password': 'secret'})
        self.assertRedirects(response, '/', fetch_redirect_response=False)
        response = self.client.get(reverse('home'))
        self.assertContains(response, 'Ann Operator')
        self.assertContains(response, 'AO')

    @override_settings(REGISTER_API_URL='https://register.example.com', REGISTER_API_KEY='key')
    def test_login_refused_by_register(self):
        error = RegisterAPIError('Invalid credentials', status_code=401)
        with mock.patch('register_satellite.client.RegisterClient.verify_operator', side_effect=error):
            response = self.client.post(reverse('login'), {'username': 'ann@example.com', 'password': 'wrong'})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'do not match')

    def login(self, error=None, password='secret'):
        profile = {'id': 7, 'email': 'ann@example.com', 'full_name': 'Ann Operator', 'avatar_type': 'initials'}
        with mock.patch('register_satellite.client.RegisterClient.verify_operator',
                        side_effect=error, return_value=profile):
            return self.client.post(reverse('login'), {'username': 'ann@example.com', 'password': password})

    def test_cached_password_is_refused_after_register_says_no(self):
        """Fails with Django's ModelBackend in AUTHENTICATION_BACKENDS (register-satellite 0.1.2)."""
        self.login()
        self.client.logout()
        response = self.login(RegisterAPIError('Invalid credentials', status_code=401))
        self.assertFalse(response.wsgi_request.user.is_authenticated)

    def test_cached_password_works_when_register_is_unavailable(self):
        self.login()
        for error in (RegisterAPIError('Could not reach Register'), RegisterAPIError('Error', status_code=500)):
            self.client.logout()
            response = self.login(error)
            self.assertTrue(response.wsgi_request.user.is_authenticated)

    def test_login_page_tells_why_register_could_not_check(self):
        for error, text in (
                (RegisterAPIError('refused', status_code=401, device_key_refused=True), 'API key'),
                (RegisterAPIError('Error', status_code=500), 'HTTP 500'),
                (RegisterAPIError('Could not reach Register'), 'could not reach Register')):
            response = self.login(error)
            self.assertContains(response, text)
            self.assertNotContains(response, 'do not match')


class RegisterSettingsCheckTest(TestCase):
    def run_check(self):
        from .checks import register_settings_check
        return [w.id for w in register_settings_check(None)]

    @override_settings(REGISTER_API_URL='https://register.example.com', REGISTER_API_KEY='key')
    def test_good(self):
        self.assertEqual(self.run_check(), [])

    @override_settings(REGISTER_API_URL='register.example.com', REGISTER_API_KEY='key')
    def test_no_scheme(self):
        self.assertEqual(self.run_check(), ['core.W002'])

    @override_settings(REGISTER_API_URL='', REGISTER_API_KEY='key')
    def test_not_set(self):
        self.assertEqual(self.run_check(), ['core.W001'])


CONFIG = {
    'limits': {'max_sv': 280, 'overtemp_margin': 20, 'comms_fail_polls': 3, 'read_tries': 2,
               'max_belt_hz': 15.0, 'max_sv_no_belt': 100, 'belt_cool_pv': 80, 'ready_band': 10,
               'ready_hold_s': 180, 'ready_lost_band': 15, 'ready_lost_s': 60},
    'ui_timeout_s': 300, 'port': '/dev/cu.usbserial-TEST', 'log_dir': '/tmp/x',
    'started': '2026-12-18T09:00:00+11:00', 'pid': 1,
}


class SettingsSystemTest(TestCase):
    """The read-only side of the Settings page."""

    def setUp(self):
        self.client.force_login(make_staff())

    def test_limits_from_the_supervisor(self):
        from core import system
        rows = dict((label, value) for label, value, _ in system.limit_rows(CONFIG))
        self.assertEqual(rows['Highest SV'], '280 °C')
        self.assertEqual(rows['Over-temperature trip'], 'SV + 20 °C')
        self.assertEqual(rows['READY'], '±10 °C for 3 min')
        self.assertEqual(rows['No-UI timeout'], '5 min')
        with mock.patch('operator_view.supervisor.config', return_value=CONFIG):
            response = self.client.get(reverse('device_settings_edit'))
        self.assertContains(response, 'Safety limits')
        self.assertContains(response, '/dev/cu.usbserial-TEST')
        self.assertContains(response, '18-Dec-2026 09:00')
        self.assertContains(response, reverse('wall'))

    def test_no_service(self):
        response = self.client.get(reverse('device_settings_edit'))
        self.assertContains(response, 'its limits cannot be shown')

    def test_sync_now_comes_back_here(self):
        with mock.patch('profiles.views.sync_profiles', side_effect=__import__('profiles.sync', fromlist=['x']).SyncError('No.')):
            response = self.client.post(reverse('profiles:sync'), {'back': 'settings'})
        self.assertRedirects(response, reverse('device_settings_edit'), fetch_redirect_response=False)


class ThemeAndKeyboardTest(TestCase):
    def test_dark_mode_is_per_user(self):
        user = make_staff()
        self.client.force_login(user)
        self.assertContains(self.client.get(reverse('profiles:list')), 'data-theme="light"')
        self.assertEqual(self.client.post(reverse('toggle_theme')).json()['theme'], 'dark')
        self.assertContains(self.client.get(reverse('profiles:list')), 'data-theme="dark"')
        self.client.force_login(make_staff('other@example.com'))
        self.assertContains(self.client.get(reverse('profiles:list')), 'data-theme="light"')

    def test_keyboard_only_for_the_kiosk(self):
        url = reverse('login')
        self.assertContains(self.client.get(url, REMOTE_ADDR='127.0.0.1'), 'js/keyboard.js')
        self.assertNotContains(self.client.get(url, REMOTE_ADDR='192.168.1.20'), 'js/keyboard.js')
        with override_settings(OPENTORCH_KEYBOARD='always'):
            self.assertContains(self.client.get(url, REMOTE_ADDR='192.168.1.20'), 'js/keyboard.js')
        with override_settings(OPENTORCH_KEYBOARD='never'):
            self.assertNotContains(self.client.get(url, REMOTE_ADDR='127.0.0.1'), 'js/keyboard.js')


class WallTest(TestCase):
    def test_wall_is_view_only_and_dark(self):
        self.assertEqual(self.client.get(reverse('wall')).status_code, 302)     # a login is needed
        self.client.force_login(make_staff())
        response = self.client.get(reverse('wall'))
        self.assertContains(response, 'data-theme="dark"')
        self.assertContains(response, 'op-wall')
        self.assertTrue(response.context['config']['viewOnly'])

    def test_wall_is_in_both_menus(self):
        self.client.force_login(make_staff())
        wall = reverse('wall')
        settings_page = self.client.get(reverse('device_settings_edit'))      # the same menu
        self.assertContains(settings_page, f'href="{wall}"')
        self.assertContains(settings_page, 'Wall display')
        dashboard = self.client.get(reverse('home'))                          # the dashboard menu
        self.assertContains(dashboard, f'<a href="{wall}" class="op-menu-item">')
        on_wall = self.client.get(wall)
        self.assertContains(on_wall, f'<a href="{wall}" class="op-menu-item current" aria-current="page">')
