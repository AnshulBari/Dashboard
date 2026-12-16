"""Build a compact published-source inventory. Does not write to the database.

python scripts/audit_catalog_coverage.py --download
Downloaded archives remain offline; only source IDs, dates and edition metadata
are packaged for the public coverage report. A source match is not all cricket.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from hashlib import sha256
import argparse
import json
from pathlib import Path
import sys
from zipfile import ZipFile, is_zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from data_pipeline.ingestion.completed_scorecards import _scope
from data_pipeline.pipeline.competition_names import canonical_competition_name

ARCHIVES = {'ODI': 'odis_male_json.zip', 'T20I': 't20s_male_json.zip',
            'Test': 'tests_male_json.zip', 'T20': 'ipl_json.zip'}


def inventory(paths):
    matches = {}
    archives = []
    for expected_format, path in paths.items():
        with ZipFile(path) as archive:
            for name in archive.namelist():
                if not name.endswith('.json') or not Path(name).stem.isdigit():
                    continue
                data = json.loads(archive.read(name))
                info = data['info']
                fmt, competition = _scope(info)
                if not fmt:
                    continue
                if fmt != expected_format:
                    raise ValueError(f'Unexpected format in {path.name}: {fmt}')
                mid = Path(name).stem
                row = [fmt, info['dates'][0], canonical_competition_name(competition), str(info.get('season') or info['dates'][0][:4])]
                # IPL source season is a year; tournament year labels use first date.
                row[3] = info['dates'][0][:4]
                if mid in matches and matches[mid] != row:
                    raise ValueError(f'Conflicting source ID {mid}')
                matches[mid] = row
        archives.append({'format': expected_format, 'url': f'https://cricsheet.org/downloads/{path.name}',
                         'sha256': sha256(path.read_bytes()).hexdigest()})
    return {'checked_at': datetime.now(timezone.utc).isoformat(), 'scope': 'Men’s matches between two Test-playing nations, plus IPL',
            'source_url': 'https://cricsheet.org/downloads/', 'archives': archives, 'matches': matches}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--download', action='store_true')
    parser.add_argument('--retained', action='store_true', help='Audit the existing offline format archives without downloading')
    parser.add_argument('--directory', type=Path, default=Path('data/raw/coverage-audit'))
    parser.add_argument('--output', type=Path, default=Path('backend/data/coverage_inventory.json'))
    args = parser.parse_args()
    paths = {fmt: args.directory / name for fmt, name in ARCHIVES.items()}
    if args.retained:
        if args.download:
            parser.error('--retained and --download cannot be combined')
        paths = {'ODI': Path('data/raw/odi/odis_json.zip'), 'T20I': Path('data/raw/t20i/t20s_json.zip'),
                 'Test': Path('data/raw/test/tests_male_json.zip'), 'T20': Path('data/raw/ipl_json.zip')}
    if args.download:
        import httpx
        args.directory.mkdir(parents=True, exist_ok=True)
        def download(item):
            fmt, path = item
            temporary = path.with_suffix('.download')
            with httpx.stream('GET', f'https://cricsheet.org/downloads/{path.name}', timeout=60) as response:
                response.raise_for_status()
                size = 0
                with temporary.open('wb') as output:
                    for chunk in response.iter_bytes():
                        size += len(chunk)
                        if size > 128 * 1024 * 1024:
                            raise ValueError('Archive exceeds limit')
                        output.write(chunk)
            if not is_zipfile(temporary):
                raise ValueError(f'{fmt}: source did not return ZIP')
            temporary.replace(path)
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(download, paths.items()))
    result = inventory(paths)
    if args.retained:
        result['archive_note'] = 'Inventory built from retained official Cricsheet archives; downloads were unavailable at audit time. Later releases may not be listed.'
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, separators=(',', ':'), ensure_ascii=False) + '\n', encoding='utf-8')
    print(json.dumps({'eligible_matches': len(result['matches']), 'output': str(args.output)}))


if __name__ == '__main__':
    main()
