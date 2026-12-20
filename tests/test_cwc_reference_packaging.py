"""Tournament reference data must work without a local source-data folder."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

from backend.services.cwc_reference import cwc_edition, expand_rows, load_cwc_reference


ROOT = Path(__file__).resolve().parents[1]


def test_bundled_reference_matches_reviewed_source():
    source = json.loads((ROOT / 'data/reference/cwc_official_stats.json').read_text(encoding='utf-8'))
    assert load_cwc_reference() == source
    edition = cwc_edition('ICC Cricket World Cup', '2023')
    assert edition is not None
    batters = expand_rows('batting', edition['batting'])
    assert batters[0]['player'] == 'V Kohli'
    assert batters[0]['runs'] == 765
    assert batters[1]['player'] == 'RG Sharma'
    assert batters[1]['runs'] == 597


def test_reference_imports_in_isolated_runtime_without_data_folder(tmp_path):
    package = tmp_path / 'backend'
    services = package / 'services'
    services.mkdir(parents=True)
    (package / '__init__.py').write_text('')
    (services / '__init__.py').write_text('')
    shutil.copy2(ROOT / 'backend/cwc_snapshot.py', package)
    shutil.copy2(ROOT / 'backend/services/cwc_reference.py', services)
    code = '''
from backend.services.cwc_reference import cwc_edition, expand_rows, reference_player_aliases
edition = cwc_edition('ICC Cricket World Cup', '2023')
assert edition['statistical_matches'] == 48
assert expand_rows('batting', edition['batting'])[0]['runs'] == 765
assert 'Joe Root' in reference_player_aliases('JE Root')
assert 'Rohit Sharma' not in reference_player_aliases('RG Sharma')
assert 'Rohit Sharma' in reference_player_aliases('RG Sharma', include_ambiguous=True)
print('bundled reference loaded')
'''
    env = {**os.environ, 'PYTHONPATH': str(tmp_path)}
    result = subprocess.run([sys.executable, '-c', code], cwd=tmp_path, env=env,
                            capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stderr
    assert 'bundled reference loaded' in result.stdout
