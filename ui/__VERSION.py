from pathlib import Path

# The git repository is OpenTorch as a whole, one folder above ui/.
_git_head = Path(__file__).resolve().parent.parent / '.git' / 'HEAD'


def _branch_suffix():
    try:
        content = _git_head.read_text().strip()
        if content.startswith('ref: refs/heads/'):
            branch = content[len('ref: refs/heads/'):]
            if branch != 'main':
                return f'-{branch}'
    except OSError:
        pass
    return ''


VERSION = '2026.12.18.1' + _branch_suffix()
