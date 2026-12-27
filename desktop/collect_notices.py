"""Collect license texts from the clean Windows build environment."""
from importlib.metadata import distributions
from pathlib import Path
import shutil
import sys

dest = Path(__file__).resolve().parents[1] / 'licenses' / 'python'
dest.mkdir(parents=True, exist_ok=True)
shutil.copyfile(Path(sys.base_prefix) / 'LICENSE.txt', dest / 'Python-LICENSE.txt')
versions = [sys.version]
for dist in distributions():
    name = dist.metadata['Name']
    versions.append(f'{name}=={dist.version}')
    for entry in dist.files or ():
        if not entry.name.lower().startswith(('license', 'licence', 'copying', 'notice', 'authors')):
            continue
        src = Path(dist.locate_file(entry))
        if src.is_file() and src.suffix.lower() in ('', '.txt', '.md', '.rst', '.html'):
            target = dest / name / entry.name
            target.parent.mkdir(exist_ok=True)
            shutil.copyfile(src, target)
(dest / 'versions.txt').write_text('\n'.join(sorted(versions)), encoding='utf-8')
