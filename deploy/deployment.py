"""Small deployment primitives; downloads and hashes are streamed to disk."""
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

import yaml


def run(*args, **kwargs):
    return subprocess.run(args, check=True, **kwargs)


def config(directory):
    def decrypt(value):
        if isinstance(value, dict):
            return {key: decrypt(item) for key, item in value.items()}
        if isinstance(value, list):
            return [decrypt(item) for item in value]
        if isinstance(value, str) and value.startswith('-----BEGIN PGP MESSAGE-----'):
            return run('gpg', '--batch', '--homedir', '/etc/deployment-gpg', '--decrypt',
                       input=value, text=True, stdout=subprocess.PIPE).stdout.strip()
        return value
    return decrypt(yaml.safe_load((directory / 'config.yaml').read_text()))


def install(source, destination, mode=0o644, group='root'):
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    changed = not destination.exists() or not same(source, destination)
    if changed:
        with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as temporary:
            stage = Path(temporary.name)
            try:
                with open(source, 'rb') as incoming:
                    shutil.copyfileobj(incoming, temporary)
                temporary.flush()
                os.fchmod(temporary.fileno(), mode)
                shutil.chown(stage, user='root', group=group)
                stage.replace(destination)
            finally:
                stage.unlink(missing_ok=True)
    os.chmod(destination, mode)
    shutil.chown(destination, user='root', group=group)
    return changed


def digest(path):
    with open(path, 'rb') as stream:
        return _digest(stream)


def _digest(stream):
    hasher = hashlib.sha256()
    for chunk in iter(lambda: stream.read(1024 * 1024), b''):
        hasher.update(chunk)
    return hasher.hexdigest()


def same(left, right):
    return Path(left).stat().st_size == Path(right).stat().st_size and digest(left) == digest(right)


def download(url, checksum, directory, existing=None):
    """Return a verified artifact; never buffer release bodies in Python."""
    target = directory / 'artifact'
    if checksum.startswith('https://'):
        sums = directory / 'checksums'
        run('curl', '--fail', '--location', '--silent', '--show-error', '--retry', '3', checksum, '-o', str(sums))
        lines = sums.read_text().splitlines()
        filename = url.rsplit('/', 1)[-1]
        matches = [line.split()[0] for line in lines if len(line.split()) >= 2 and line.split()[-1].lstrip('*').removeprefix('./') == filename]
        if len(lines) == 1 and len(lines[0].split()) == 1:
            matches = [lines[0].strip()]
        if len(matches) != 1:
            raise ValueError('Checksum file must identify exactly one artifact')
        expected = matches[0]
    else:
        expected = checksum.removeprefix('sha256=')
    if not re.fullmatch('[a-fA-F0-9]{64}', expected):
        raise ValueError('Invalid SHA256 checksum')
    if existing is not None and Path(existing).is_file() and digest(existing) == expected.lower():
        return Path(existing)
    run('curl', '--fail', '--location', '--silent', '--show-error', '--retry', '3', url, '-o', str(target))
    if digest(target) != expected.lower():
        raise ValueError('Artifact checksum mismatch')
    return target


def release(url, checksum, root, executable):
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root) as temporary:
        stage = Path(temporary)
        artifact = download(url, checksum, stage, root / 'artifact')
        version = root / digest(artifact)
        if not version.exists():
            unpacked = stage / 'unpacked'
            unpacked.mkdir()
            # Release archives are trusted only after checksum verification.
            run('tar', '--extract', '--file', str(artifact), '--directory', str(unpacked), '--no-same-owner')
            if not (unpacked / executable).is_file():
                raise ValueError(f'Release is missing {executable}')
            unpacked.rename(version)
        artifact.replace(root / 'artifact')
        current = root / 'current'
        changed = not current.is_symlink() or current.resolve() != version
        if changed:
            link = root / '.next'
            link.unlink(missing_ok=True)
            link.symlink_to(version)
            link.replace(current)
        return changed


def service(name, changed, inputs=()):
    state = Path('/var/lib/deployment-reconciler/applied')
    state.mkdir(parents=True, exist_ok=True)
    record = state / name
    fingerprint = hashlib.sha256('\n'.join(digest(path) for path in inputs).encode()).hexdigest()
    changed |= bool(inputs) and (not record.exists() or record.read_text() != fingerprint)
    run('systemctl', 'enable', name)
    if changed:
        run('systemctl', 'restart', name)
    else:
        run('systemctl', 'start', name)
    record.write_text(fingerprint)


def unit(source, name):
    changed = install(source, '/etc/systemd/system/' + name)
    if changed:
        run('systemctl', 'daemon-reload')
    return changed
