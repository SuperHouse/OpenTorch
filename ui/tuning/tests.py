"""Tests of tuning: drafts and revisions, the Tune page, the changes during a draft session (on
the real service with the simulated oven), and the upload of a saved draft to Register."""
import json
import shutil
import tempfile
from decimal import Decimal
from pathlib import Path

from django.test import TestCase, override_settings
from django.urls import reverse

from register_satellite.client import RegisterAPIError

from operator_view.tests import ServiceTestCase, login
from oven_sessions import uploads as session_uploads
from oven_sessions.tests import UploadClient, write_session
from profiles.models import ChosenProfile, SettingsVersion
from profiles.sync import sync_profiles
from profiles.tests import FakeClient, version

from . import drafts, uploads
from .models import Draft, Revision


def synced(**changes):
    """One synced settings version (Register id 12, set 3, "Trial 1" v2)."""
    sync_profiles(FakeClient(settings=[version(**changes)]))
    return SettingsVersion.objects.get(register_id=changes.get('id', 12))


class FakeAnswer:
    def __init__(self, data):
        self.data = data

    def json(self):
        return self.data


class SettingsClient:
    """Answers POST reflow/settings/ with the next of `answers`: an exception to raise, or the
    data of a new version."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.sent = []

    def post(self, path, json=None, data=None, files=None):
        self.sent.append((path, json))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return FakeAnswer(answer)


class DraftTest(TestCase):
    def setUp(self):
        self.version = synced()

    def test_tune_makes_revision_1_and_reuses_the_open_draft(self):
        d = drafts.tune(self.version, 'op@example.com')
        self.assertEqual(d.zone_svs, self.version.zone_svs)
        self.assertEqual(d.belt_hz, self.version.belt_hz)
        self.assertEqual(d.revision, 1)
        self.assertEqual(d.revisions.get().changes, 'Copy of Trial 1 v2')
        self.assertEqual(d.title(), 'Trial 1, draft from v2')
        self.assertEqual(drafts.tune(self.version, 'other@example.com'), d)
        d.state = Draft.State.SAVED
        d.save()
        self.assertNotEqual(drafts.tune(self.version, 'op@example.com'), d)

    def test_start_profile(self):
        d = drafts.tune(self.version, 'op@example.com')
        p = drafts.start_profile(d)
        self.assertEqual(p['source'], f'draft:{d.pk}')
        self.assertEqual(p['version'], '1')
        self.assertTrue(p['draft'])
        self.assertEqual(p['paste_id'], 2)
        self.assertEqual(p['setpoints'], self.version.zone_svs)
        self.assertEqual(p['name'], 'AIM M8 SAC305: Trial 1 (draft)')

    def test_apply_without_a_session(self):
        d = drafts.tune(self.version, 'op@example.com')
        svs = list(d.zone_svs)
        svs[2] += 5
        r = drafts.apply(d, svs, 5.9, 'op@example.com', status=None)
        self.assertEqual(r.number, 2)
        self.assertEqual(r.changes, 'Z3 175→180, belt 5.80→5.90 Hz')
        self.assertEqual(r.session_log, '')
        d.refresh_from_db()
        self.assertEqual((d.revision, d.zone_svs[2], d.belt_hz), (2, 180, Decimal('5.90')))

    def test_apply_checks(self):
        d = drafts.tune(self.version, 'op@example.com')
        for svs, hz, text in [(d.zone_svs, d.belt_hz, 'Nothing has changed'),
                              (d.zone_svs[:11], 5.8, 'Give 12 setpoints'),
                              ([300] + d.zone_svs[1:], 5.8, 'from 0 to 280'),
                              (['x'] + d.zone_svs[1:], 5.8, 'from 0 to 280'),
                              (d.zone_svs, 'fast', 'must be a number'),
                              (d.zone_svs, 20, 'from 1.00 to 15.00 Hz')]:
            with self.subTest(text):
                with self.assertRaisesRegex(drafts.TuneError, text):
                    drafts.apply(d, list(svs), hz, 'op@example.com', status=None)
        self.assertEqual(d.revisions.count(), 1)

    def test_save_and_discard(self):
        d = drafts.tune(self.version, 'op@example.com')
        drafts.save(d, 'op@example.com', '  Peak 245  ')
        self.assertEqual((d.state, d.upload_state, d.notes), ('SAVED', 'WAITING', 'Peak 245'))
        with self.assertRaisesRegex(drafts.TuneError, 'cannot be changed'):
            drafts.apply(d, d.zone_svs, 6.0, 'op@example.com', status=None)
        with self.assertRaises(drafts.TuneError):
            drafts.discard(d, status=None)
        d2 = drafts.tune(self.version, 'op@example.com')
        running = {'heating': True, 'profile': {'source': d2.source}}
        with self.assertRaisesRegex(drafts.TuneError, 'Stop its session first'):
            drafts.discard(d2, running)
        drafts.discard(d2, {'heating': False})
        self.assertEqual(d2.state, 'DISCARDED')


class SettingsUploadTest(TestCase):
    def setUp(self):
        self.version = synced()
        self.draft = drafts.tune(self.version, 'op@example.com')
        svs = list(self.draft.zone_svs)
        svs[11] = 260
        drafts.apply(self.draft, svs, 5.8, 'op@example.com', status=None)
        drafts.save(self.draft, 'op@example.com', 'Z12 down')

    def answer(self, **changes):
        return version(id=13, version=3, source='OVEN', based_on_id=12, notes='Z12 down',
                       zone_svs=self.draft.zone_svs, **changes)

    def test_next_version(self):
        chosen = ChosenProfile.get_solo()
        chosen.version = self.version
        chosen.save()
        client = SettingsClient(self.answer())
        self.assertTrue(uploads.send(self.draft, client))
        path, sent = client.sent[0]
        self.assertEqual(path, 'reflow/settings/')
        self.assertEqual(sent, {'zone_svs': self.draft.zone_svs, 'belt_hz': 5.8, 'notes': 'Z12 down',
                                'operator_email': 'op@example.com', 'settings_id': 3, 'based_on_id': 12})
        self.draft.refresh_from_db()
        self.assertEqual(self.draft.upload_state, 'UPLOADED')
        new = SettingsVersion.objects.get(register_id=13)
        self.assertEqual(self.draft.saved_version, new)
        self.assertTrue(new.listed)
        self.assertFalse(SettingsVersion.objects.get(register_id=12).listed)
        self.assertEqual(ChosenProfile.get_solo().version, new)      # "In use" follows the set

    def test_conflict_goes_as_a_new_set(self):
        client = SettingsClient(RegisterAPIError('Version 3 is newer.', 409),
                                RegisterAPIError('The name is in use.', 409),
                                self.answer(settings_id=4, name='Trial 1 (oven, 18 Dec) 2'))
        self.assertTrue(uploads.send(self.draft, client))
        names = [sent.get('name') for _, sent in client.sent]
        self.assertEqual(names[0], None)
        self.assertRegex(names[1], r'^Trial 1 \(oven, \d+ \w+\)$')
        self.assertEqual(names[2], names[1] + ' 2')
        self.assertEqual(client.sent[1][1]['based_on_id'], 12)
        self.assertEqual(client.sent[1][1]['profile_id'], 2)
        self.assertNotIn('settings_id', client.sent[1][1])
        self.draft.refresh_from_db()
        self.assertEqual(self.draft.upload_state, 'UPLOADED')
        self.assertIn('Sent as a new set', self.draft.last_error)

    def test_set_gone(self):
        client = SettingsClient(RegisterAPIError('Not found.', 404), self.answer(settings_id=5))
        uploads.send(self.draft, client)
        self.assertIsNone(client.sent[1][1]['based_on_id'])
        self.draft.refresh_from_db()
        self.assertTrue(self.draft.set_gone)
        self.assertEqual(self.draft.upload_state, 'UPLOADED')

    def test_refused_and_try_again(self):
        uploads.send(self.draft, SettingsClient(RegisterAPIError('SV over the cap.', 422)))
        self.draft.refresh_from_db()
        self.assertEqual(self.draft.upload_state, 'REFUSED')
        self.assertIn('SV over the cap.', self.draft.last_error)
        uploads.try_again(self.draft)
        self.assertEqual(uploads.waiting(), [self.draft])

    def test_no_answer_waits(self):
        self.assertFalse(uploads.send(self.draft, SettingsClient(RegisterAPIError('down', None))))
        self.draft.refresh_from_db()
        self.assertEqual(self.draft.upload_state, 'WAITING')
        self.assertEqual(self.draft.last_error, 'Register cannot be reached.')
        self.assertEqual(uploads.waiting(), [])
        self.assertEqual(uploads.waiting(now_too=True), [self.draft])


class DraftSessionUploadTest(TestCase):
    """A session of a draft goes to Register with profile_id and no settings version; the saved
    drafts go first."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix='ottune'))
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        patcher = override_settings(OPENTORCH_LOG_DIR=self.dir)
        patcher.enable()
        self.addCleanup(patcher.disable)
        self.draft = drafts.tune(synced(), 'op@example.com')

    def test_payload_and_order(self):
        profile = drafts.start_profile(self.draft) | {'setpoints': self.draft.zone_svs}
        write_session(self.dir, profile=profile)
        session_uploads.scan(status=None)
        drafts.save(self.draft, 'op@example.com', '')

        class Both(UploadClient):
            def post(inner, path, json=None, data=None, files=None):
                if path == 'reflow/settings/':
                    inner.sent.append({'path': path})
                    return FakeAnswer(version(id=13, version=3, source='OVEN'))
                return super().post(path, json=json, data=data, files=files)

        client = Both()
        result = session_uploads.upload_waiting(client=client, now_too=True, status=None)
        self.assertEqual([s['path'] for s in client.sent], ['reflow/settings/', 'reflow/sessions/'])
        data = client.sent[1]['data']
        self.assertIsNone(data['settings_version_id'])
        self.assertEqual(data['profile_id'], 2)
        self.assertIn('1 saved draft sent, 1 uploaded', result.summary())


class PageTest(TestCase):
    def setUp(self):
        login(self)
        self.version = synced()

    def test_profiles_page_tune_and_drafts(self):
        page = self.client.get(reverse('profiles:list'))
        self.assertContains(page, reverse('tuning:new', args=[self.version.pk]))
        r = self.client.post(reverse('tuning:new', args=[self.version.pk]))
        draft = Draft.objects.get()
        self.assertRedirects(r, reverse('tuning:page', args=[draft.pk]), fetch_redirect_response=False)
        page = self.client.get(reverse('profiles:list'))
        self.assertContains(page, 'Continue tuning (rev 1)')
        self.assertContains(page, 'Drafts on this oven')

    def test_tune_page(self):
        draft = drafts.tune(self.version, 'op@example.com')
        page = self.client.get(reverse('tuning:page', args=[draft.pk]))
        self.assertContains(page, 'Trial 1, draft from v2')
        self.assertContains(page, 'Apply as rev 2')
        config = page.context['config']
        self.assertEqual(config['start']['url'], reverse('tuning:start', args=[draft.pk]))
        self.assertEqual(config['tune']['svs'], draft.zone_svs)
        self.assertEqual(config['tune']['svMax'], 280)

    def test_apply_save_discard_views(self):
        draft = drafts.tune(self.version, 'op@example.com')
        svs = list(draft.zone_svs)
        svs[0] = 185
        r = self.client.post(reverse('tuning:apply', args=[draft.pk]),
                             {'data': json.dumps({'zone_svs': svs, 'belt_hz': 5.8})})
        self.assertEqual(r.json(), {'ok': True, 'revision': 2, 'changes': 'Z1 180→185', 'session': False})
        r = self.client.post(reverse('tuning:apply', args=[draft.pk]),
                             {'data': json.dumps({'zone_svs': svs, 'belt_hz': 5.8})})
        self.assertEqual(r.status_code, 409)
        self.assertEqual(self.client.post(reverse('tuning:apply', args=[draft.pk]), {'data': '{'}).status_code, 400)
        self.client.post(reverse('tuning:save', args=[draft.pk]), {'notes': 'ok'})
        draft.refresh_from_db()
        self.assertEqual(draft.state, 'SAVED')
        page = self.client.get(reverse('tuning:page', args=[draft.pk]))
        self.assertContains(page, 'Not yet in Register')
        self.assertNotContains(page, 'Apply as rev')  # the bar stays in the page but cannot be shown
        other = drafts.tune(self.version, 'op@example.com')
        r = self.client.post(reverse('tuning:discard', args=[other.pk]))
        self.assertRedirects(r, reverse('profiles:list'), fetch_redirect_response=False)

    def test_login_needed(self):
        self.client.logout()
        draft = drafts.tune(self.version, 'op@example.com')
        r = self.client.get(reverse('tuning:page', args=[draft.pk]))
        self.assertEqual(r.status_code, 302)


class TuneSessionTest(ServiceTestCase):
    """Start a draft, then change it while it heats: the supervisor gets a `set`."""

    def test_start_and_change_during_the_session(self):
        login(self)
        version_ = synced(zone_svs=[40] * 12, belt_hz=5.0)
        draft = drafts.tune(version_, 'op@example.com')
        r = self.client.post(reverse('tuning:start', args=[draft.pk]))
        self.assertTrue(r.json()['ok'], r.json())
        st = self.wait(lambda s: s['heating'] and s['profile'])
        self.assertEqual(st['profile']['source'], draft.source)
        self.assertEqual(st['profile']['paste_id'], 2)

        svs = [40] * 12
        svs[2] = 45
        r = self.client.post(reverse('tuning:apply', args=[draft.pk]),
                             {'data': json.dumps({'zone_svs': svs, 'belt_hz': 5.2})})
        self.assertEqual(r.json()['revision'], 2, r.json())
        self.assertTrue(r.json()['session'])
        self.wait(lambda s: s['zones']['Z3'] and s['zones']['Z3']['sv'] == 45)
        self.assertTrue(Revision.objects.get(draft=draft, number=2).session_log)

        svs[4] = 0      # a zone cannot be turned off during a session
        r = self.client.post(reverse('tuning:apply', args=[draft.pk]),
                             {'data': json.dumps({'zone_svs': svs, 'belt_hz': 5.2})})
        self.assertEqual(r.status_code, 409)
        self.assertIn('cannot be turned on or off', r.json()['error'])
        r = self.client.post(reverse('tuning:discard', args=[draft.pk]))
        draft.refresh_from_db()
        self.assertEqual(draft.state, 'OPEN')
        self.client.post(reverse('oven_stop'))
