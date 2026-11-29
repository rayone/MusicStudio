"""Content-addressed local library of validated music LoRAs."""
from __future__ import annotations

from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
import urllib.request

from plugins.sdk.music_lora import inspect_adapter

MAX_BYTES = 512 * 1024 * 1024
FAMILIES = ('yue2', 'minimax_music3')
_ID = re.compile(r'^(yue2|minimax_music3):([0-9a-f]{64})$')


def catalog():
    directory = Path(__file__).parent
    return (json.loads((directory / 'music_lora_catalog.json').read_text())
            + json.loads((directory / 'particle_catalog.json').read_text()))


def _parse_id(identifier):
    match = _ID.fullmatch(identifier) if isinstance(identifier, str) else None
    if not match:
        raise ValueError('Invalid LoRA ID')
    return match.groups()


def _root(home):
    return Path(home) / 'loras'


@contextmanager
def _lock(home, family, digest, exclusive, nonblocking=False):
    directory = _root(home) / family
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / ('.' + digest + '.lock')).open('a+b') as handle:
        flags = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
        if nonblocking:
            flags |= fcntl.LOCK_NB
        try:
            fcntl.flock(handle, flags)
        except BlockingIOError:
            raise ValueError(f'LoRA is in use: {family}:{digest}') from None
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def _copy(source, destination):
    digest = hashlib.sha256()
    size = 0
    with destination.open('xb') as output:
        while True:
            chunk = source.read(1024 * 1024)
            if not chunk:
                break
            size += len(chunk)
            if size > MAX_BYTES:
                raise ValueError('LoRA exceeds 512 MiB')
            digest.update(chunk)
            output.write(chunk)
    return digest.hexdigest(), size


def install(home, *, family=None, file=None, name=None, catalog_id=None):
    if catalog_id is not None:
        if family is not None or file is not None or name is not None:
            raise ValueError('--catalog cannot be combined with local import arguments')
        entry = next((row for row in catalog() if row['catalog_id'] == catalog_id), None)
        if entry is None:
            raise ValueError(f'Unknown LoRA catalog ID: {catalog_id}')
        family = entry['family']
        try:
            return _read(home, entry['id'], verify=True)
        except ValueError:
            # A missing file or damaged installation needs a fresh validated copy.
            pass
    else:
        entry = None
        if family not in FAMILIES or file is None:
            raise ValueError('Local LoRA import requires --family and --file')
    directory = _root(home) / family
    directory.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.install-', dir=directory) as temporary:
        staging = Path(temporary) / 'entry'
        staging.mkdir()
        weights = staging / 'adapter.safetensors'
        if entry:
            source = entry['source']
            url = 'https://huggingface.co/{repo}/resolve/{revision}/{file}'.format(**source)
            with urllib.request.urlopen(url) as remote:
                digest, size = _copy(remote, weights)
        else:
            path = Path(file)
            if not stat.S_ISREG(path.lstat().st_mode):
                raise ValueError('LoRA source must be a regular non-symlink file')
            with path.open('rb') as source:
                digest, size = _copy(source, weights)
        if entry and (digest != entry['sha256'] or size != entry['bytes']):
            raise ValueError('LoRA catalog size or SHA-256 mismatch')
        layout = inspect_adapter(weights, family)
        if entry and list(layout.stages) != entry['stages']:
            raise ValueError('LoRA catalog stage mismatch')
        if not entry:
            entry = next((row for row in catalog() if row['family'] == family and row['sha256'] == digest), None)
        if entry:
            metadata = {key: value for key, value in entry.items() if key != 'catalog_id'}
        else:
            label = name.strip() if name else ''
            metadata = {'id': f'{family}:{digest}', 'family': family, 'name': label or Path(file).stem,
                        'sha256': digest, 'bytes': size, 'stages': list(layout.stages)}
        (staging / 'adapter.json').write_text(json.dumps(metadata, ensure_ascii=False, sort_keys=True))
        with _lock(home, family, digest, True):
            destination = directory / digest
            if destination.exists():
                try:
                    return _read(home, metadata['id'], verify=True)
                except ValueError:
                    retired = Path(temporary) / 'damaged'
                    os.rename(destination, retired)
                    try:
                        os.rename(staging, destination)
                    except OSError:
                        os.rename(retired, destination)
                        raise
                    return metadata
            os.rename(staging, destination)
        return metadata


def install_family_pack(home, family):
    entries = [row for row in catalog() if row['family'] == family]
    if not entries:
        raise ValueError(f'No LoRA pack for {family}')
    return [install(home, catalog_id=row['catalog_id']) for row in entries]


def _read(home, identifier, *, verify):
    family, digest = _parse_id(identifier)
    directory = _root(home) / family / digest
    if not directory.is_dir():
        raise ValueError(f'LoRA is not installed: {identifier}')
    try:
        metadata = json.loads((directory / 'adapter.json').read_text())
        weights = directory / 'adapter.safetensors'
        if metadata['id'] != identifier or metadata['family'] != family or metadata['sha256'] != digest:
            raise ValueError('Invalid LoRA metadata')
        if not weights.is_file() or weights.is_symlink():
            raise ValueError('Missing LoRA weights')
        if verify:
            h = hashlib.sha256()
            with weights.open('rb') as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b''):
                    h.update(chunk)
            if h.hexdigest() != digest or weights.stat().st_size != metadata['bytes']:
                raise ValueError('LoRA weights failed integrity check')
            if list(inspect_adapter(weights, family).stages) != metadata['stages']:
                raise ValueError('LoRA stage mismatch')
        return metadata
    except (OSError, KeyError, TypeError, json.JSONDecodeError) as error:
        raise ValueError(f'Invalid LoRA installation: {identifier}') from error


def list_loras(home):
    rows = {row['id']: dict(row, installed=False) for row in catalog()}
    for family in FAMILIES:
        directory = _root(home) / family
        if not directory.is_dir():
            continue
        for child in directory.iterdir():
            identifier = f'{family}:{child.name}'
            if not child.is_dir() or not _ID.fullmatch(identifier):
                continue
            try:
                row = _read(home, identifier, verify=True)
                rows[identifier] = row | rows.get(identifier, {}) | {'installed': True}
            except ValueError as error:
                try:
                    name = json.loads((child / 'adapter.json').read_text()).get('name') or child.name[:12]
                except (OSError, ValueError, AttributeError):
                    name = child.name[:12]
                rows[identifier] = dict(rows.get(identifier, {}), id=identifier, family=family,
                                        name=name, sha256=child.name, installed=True, error=str(error))
    return sorted(rows.values(), key=lambda row: (row['family'], not row['installed'], row['name'].casefold(), row['id']))


def remove(home, identifier):
    family, digest = _parse_id(identifier)
    with _lock(home, family, digest, True, nonblocking=True):
        directory = _root(home) / family / digest
        if not directory.is_dir():
            raise ValueError(f'LoRA is not installed: {identifier}')
        retired = Path(tempfile.mkdtemp(prefix='.retired-', dir=directory.parent))
        retired.rmdir()
        os.rename(directory, retired)
    shutil.rmtree(retired)
    return {'id': identifier, 'removed': True}


@contextmanager
def resolve(home, selection, family, *, particle=False):
    """Hold the shared lock until generation has finished using the weights."""
    if selection is None:
        yield None
        return
    if not isinstance(selection, dict):
        raise ValueError('Invalid LoRA selection')
    identifier = selection.get('id')
    selected_family, digest = _parse_id(identifier)
    if selected_family != family:
        raise ValueError('LoRA is incompatible with selected model')
    with _lock(home, family, digest, False):
        metadata = _read(home, identifier, verify=True)
        if particle and metadata.get('pack') != 'particle' and not any(
            row['id'] == identifier and row.get('pack') == 'particle' for row in catalog()
        ):
            raise ValueError('Not a Particle Effects adapter')
        supplied = selection.get('strengths', {})
        if not isinstance(supplied, dict) or set(supplied) - set(metadata['stages']):
            raise ValueError('Invalid LoRA stages')
        strengths = {}
        maximum = 1 if particle else 2
        for stage in metadata['stages']:
            value = supplied.get(stage, 1.0)
            if (isinstance(value, bool) or not isinstance(value, (int, float))
                    or not 0 <= value <= maximum):
                raise ValueError(f'Adapter strengths must be finite numbers between 0 and {maximum}')
            strengths[stage] = float(value)
        if not particle and not any(strengths.values()):
            raise ValueError('LoRA strengths cannot all be zero')
        descriptor = {key: metadata[key] for key in ('id', 'name', 'sha256', 'source') if key in metadata}
        descriptor['strengths'] = strengths
        descriptor['path'] = str((_root(home) / family / digest / 'adapter.safetensors').resolve())
        yield descriptor
