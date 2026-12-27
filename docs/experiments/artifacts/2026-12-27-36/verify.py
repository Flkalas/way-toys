"""Check both sets of journals and their original patches after the merge."""
import os
from pathlib import Path
import re
import subprocess
import tempfile


def git(*args, **options):
    return subprocess.check_output(['git', *args], **options)


root = Path('docs/experiments')
journals = [root/f'2026-12-27-{number:02}.md' for number in range(1,36)]
links = 0
for note in [*journals, *Path('docs').glob('*.ko.md'), Path('README.md')]:
    text = note.read_text()
    if note in journals:
        assert text.startswith(f'# {note.stem} '), note
    for label, target in re.findall(r'\[(\d+)회차[^\]]*\]\((?:experiments/)?\d{4}-\d\d-\d\d-(\d\d)\.md', text):
        assert int(label) == int(target), (note, label, target)
    for url in re.findall(r'\]\(([^)]+)\)', text):
        if '2026-12-27-' in url and '://' not in url:
            assert (note.parent / url.split('#')[0]).exists(), (note, url)
            links += 1
print(f'{len(journals)} journal numbers, {links} local references')

for number, note in enumerate(journals[:5], 1):
    assert git('show', f'd2c17fa:{note}') == note.read_bytes(), note
    for name in git('ls-tree', '-r', '--name-only', 'd2c17fa', '--',
                    root/'artifacts'/note.stem).decode().splitlines():
        assert git('show', f'd2c17fa:{name}') == Path(name).read_bytes()
print('Original PNG saving records are unchanged')

assets = checks = 0
with tempfile.TemporaryDirectory() as work:
    env = dict(os.environ, GIT_INDEX_FILE=str(Path(work)/'journal.index'))
    for note in journals[5:]:
        old_id, commit = re.search(r'번호는 `([\d-]+)`, 최초 커밋은 `([a-f\d]+)`', note.read_text()).groups()
        old_note = root/(old_id+'.md')
        assert git('show', f'{commit}:{old_note}').splitlines()[0].split(b' ', 2)[-1].decode() == (
            note.read_text().splitlines()[0].split(' ', 2)[-1])
        old = root/'artifacts'/old_id
        for name in git('ls-tree', '-r', '--name-only', commit, '--', old).decode().splitlines():
            data = git('show', f'{commit}:{name}')
            current = root/'artifacts'/note.stem/Path(name).relative_to(old)
            expected = data
            if current.name == 'first.patch' and old_id == '2026-12-27-27':
                expected = data.replace(old_id.encode(), note.stem.encode())
            assert expected == current.read_bytes(), current
            assets += 1
            if current.suffix == '.patch':
                git('read-tree', commit, env=env)
                subprocess.run(['git','apply','--cached','--check','-'], input=data, env=env, check=True)
                checks += 1
print(f'{assets} relocated artifacts, {checks} original patches applicable')
