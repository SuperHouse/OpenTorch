from decimal import Decimal
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.staticfiles import finders
from django.test import TestCase, override_settings
from django.urls import reverse

from register_satellite.client import RegisterAPIError

from .models import DeviceSettings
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
        self.assertContains(response, 'Log in with your Register account')
        self.assertContains(response, 'type="email"')


class LayoutTest(TestCase):
    def setUp(self):
        self.user = make_staff()
        self.client.force_login(self.user)

    def test_settings_renders_with_sidebar_and_operator(self):
        response = self.client.get(reverse('device_settings_edit'))
        self.assertContains(response, 'Dashboard')
        self.assertContains(response, 'OpenTorch')
        # A local account without an OperatorProfile shows its Django name.
        self.assertContains(response, 'operator@example.com')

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
