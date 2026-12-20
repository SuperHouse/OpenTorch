import os

from django.conf import settings
from django.core.checks import Warning, register


@register()
def register_settings_check(app_configs, **kwargs):
    """Warn about Register settings that make every call fail before it is sent. Without a
    scheme, every call fails as "Could not reach Register", so login silently uses the local
    password cache (seen 2026-12-18 with REGISTER_API_URL=portal.superhouse.tv)."""
    url = settings.REGISTER_API_URL
    env_file = os.environ.get('OPENTORCH_ENV_FILE') or 'ui/.env'
    problems = []
    if not url or not settings.REGISTER_API_KEY:
        problems.append(Warning(
            'REGISTER_API_URL or REGISTER_API_KEY is not set, so the oven cannot use Register.',
            hint=f'Set both in {env_file}.',
            id='core.W001',
        ))
    elif not url.startswith(('https://', 'http://')):
        problems.append(Warning(
            f'REGISTER_API_URL "{url}" has no https://, so every call to Register fails.',
            hint=f'In {env_file}, use REGISTER_API_URL=https://{url}',
            id='core.W002',
        ))
    return problems
