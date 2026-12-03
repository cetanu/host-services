#!/usr/bin/python3
from pathlib import Path
import os
import pwd
import shutil
import tempfile

from jinja2 import Environment, FileSystemLoader, StrictUndefined
from deployment import config, download, install, run, service, unit

HERE = Path(__file__).resolve().parent
FILES = HERE / 'files'


def main():
    settings = config(HERE)
    envoy = settings['envoy_proxy']
    for name, home in [('envoy', '/var/lib/envoy'), ('deployment-webhook', '/nonexistent')]:
        try:
            pwd.getpwnam(name)
            continue
        except KeyError:
            pass
        run('useradd', '--system', '--home-dir', home, '--shell', '/usr/sbin/nologin', name)
    for directory in ['/var/lib/envoy-acme', '/var/lib/deployment-reconciler', '/var/lib/host-services']:
        Path(directory).mkdir(parents=True, exist_ok=True)
    acme_storage = Path('/var/lib/envoy-acme')
    acme_storage.chmod(0o700)
    secret = acme_storage / 'secret.json'
    if not secret.exists():
        secret.write_text('{"resources":[]}')
    secret.chmod(0o600)
    shutil.chown('/var/lib/envoy-acme', user='envoy', group='envoy')
    shutil.chown(secret, user='envoy', group='envoy')
    Path('/var/lib/deployment-reconciler').chmod(0o750)
    shutil.chown('/var/lib/deployment-reconciler', user='deployment-webhook', group='deployment-webhook')
    Path('/etc/deployment-webhook.json').chmod(0o640)
    shutil.chown('/etc/deployment-webhook.json', user='root', group='deployment-webhook')

    ddns_changed = install(FILES / 'update-ddns.sh', '/usr/local/libexec/update-ddns', 0o755)
    ddns_changed |= unit(FILES / 'update-ddns.service', 'update-ddns.service')
    unit(FILES / 'update-ddns.timer', 'update-ddns.timer')
    initialized = Path('/var/lib/host-services/ddns-initialized')
    if ddns_changed or not initialized.exists():
        run('systemctl', 'start', 'update-ddns.service')
        initialized.touch()
    service('update-ddns.timer', False)

    webhook_changed = install(FILES / 'deployment-webhook.py', '/usr/local/libexec/deployment-webhook', 0o755)
    webhook_changed |= unit(FILES / 'deployment-webhook.service', 'deployment-webhook.service')
    service('deployment-webhook.service', webhook_changed, ['/usr/local/libexec/deployment-webhook', '/etc/deployment-webhook.json', '/etc/systemd/system/deployment-webhook.service'])

    with tempfile.TemporaryDirectory() as temporary:
        stage = Path(temporary)
        binary = download(envoy['envoy_url'], envoy['envoy_source_hash'], stage, '/usr/local/bin/envoy')
        changed = install(binary, '/usr/local/bin/envoy', 0o755)
        module = download(envoy['module_url'], envoy['module_source_hash'], stage, '/usr/local/lib/envoy/modules/libenvoy_acme_dynmod.so')
        changed |= install(module, '/usr/local/lib/envoy/modules/libenvoy_acme_dynmod.so', 0o755)
        rendered = stage / 'envoy.yaml'
        rendered.write_text(Environment(loader=FileSystemLoader(FILES), undefined=StrictUndefined).get_template('envoy.yaml.jinja').render(config=settings))
        run('/usr/local/bin/envoy', '--mode', 'validate', '--concurrency', '1', '--config-path', str(rendered),
            env=dict(os.environ, ENVOY_DYNAMIC_MODULES_SEARCH_PATH='/usr/local/lib/envoy/modules'))
        changed |= install(rendered, '/etc/envoy/envoy.yaml', 0o640, 'envoy')
    changed |= unit(FILES / 'envoy.service', 'envoy.service')
    service('envoy.service', changed, ['/usr/local/bin/envoy', '/usr/local/lib/envoy/modules/libenvoy_acme_dynmod.so', '/etc/envoy/envoy.yaml', '/etc/systemd/system/envoy.service'])


if __name__ == '__main__':
    main()
