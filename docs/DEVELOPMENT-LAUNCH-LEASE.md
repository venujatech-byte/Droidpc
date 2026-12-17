# Droidpc development host lease

`droidpc-cli launch` starts the SELinux development wrapper. All such
launches, including explicit runs of that wrapper from another checkout,
share the exclusive lease on the root-owned `/run/droidpc-probe` directory.
If a launch is already using it, a second wrapper exits with code 75
before it checks or changes policy. The lease stays held until the probe
has stopped and policy cleanup has finished. The directory is meant to
remain in place; do not remove or replace it while launching Droidpc.

The wrapper rejects a pre-existing `droidpc_probe` policy at any priority,
including disabled copies. It installs its new temporary package at
priority 400 and compares the same slot against the package before
removing it. A failed comparison leaves the policy untouched and reports
an error. A cleanup error is reported even if the probe already failed; in
that case the probe's failure status takes precedence.

On HUP, INT or TERM the wrapper asks the running probe to stop, waits for
it, then cleans up and reports the signal status. If the host or wrapper is
killed abruptly, the policy might remain. If the next launch reports an
existing module, first verify that the old probe is no longer running and
inspect the policy inventory; there is no automatic deletion of a stale or
unknown policy.

The lease is advisory. Do not run the raw `probe-android-init.sh` directly
or modify `droidpc_probe` through a separate administrative command while
the wrapper is active. This change prevents competing development wrapper
launches; it does not turn the development probe into an isolation boundary
for untrusted Android apps.

To exercise the entry point without real policy changes, sudo, or mounts:

```sh
python3 -B -m unittest discover -s scripts/tests -p test_probe_selinux_lease.py
```

The tests use the actual Linux `flock` command on a temporary directory and
fake the SELinux commands and guest process.
