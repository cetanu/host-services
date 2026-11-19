# Host services

`deploy/apply.py` manages Envoy, its ACME module, the authenticated deployment
webhook, and dynamic DNS. `deploy/config.yaml` contains artifact checksums and
proxy routes. `deploy/deployment.py` provides shared deployment primitives used
by the application repositories. Runtime dependencies are Ubuntu's `python3`,
`python3-yaml`, `python3-jinja2`, `curl`, `git`, `gnupg`, and `tar`.

The runner and its systemd path, timer, and memory limits are owned by
`stream-infra`. Deploy with `sudo systemctl start deployment-reconcile.service`.
Inspect results with `journalctl -u deployment-reconcile.service`.

Application archives are verified before extraction into content-addressed
release directories. Previous releases remain available on disk. File updates
use atomic replacement; unchanged inputs do not restart services. Deployments
are sequential and stop on failure; a deployment is not a transaction across
all services and does not automatically roll back an unhealthy release.

Run tests with `python3 -m unittest discover -s tests`.
