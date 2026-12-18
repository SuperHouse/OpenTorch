import shutil
import tempfile

from django.conf import settings
from django.test.runner import DiscoverRunner


class SafeRunner(DiscoverRunner):
    """The tests never reach a real opentorchd or the real Register: a stop or start from a
    test must not act on an oven, and an upload or a login from a test must not reach Register.
    The socket and the log folder point into an empty temporary folder, and the Register URL
    is one that can never answer (.invalid), unless a test sets them itself."""

    def setup_test_environment(self, **kwargs):
        super().setup_test_environment(**kwargs)
        # A short folder: macOS allows only about 100 characters in a socket path.
        self._dir = tempfile.mkdtemp(prefix='otui', dir='/tmp')
        settings.OPENTORCH_SOCKET = f'{self._dir}/none.sock'
        settings.OPENTORCH_LOG_DIR = f'{self._dir}/logs'
        # 2026-12-18: without this, a test of "Upload now" sent a session to the live Register.
        settings.REGISTER_API_URL = 'https://register.test.invalid'
        settings.REGISTER_API_KEY = 'not-a-real-key'

    def teardown_test_environment(self, **kwargs):
        shutil.rmtree(self._dir, ignore_errors=True)
        super().teardown_test_environment(**kwargs)
