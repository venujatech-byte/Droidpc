#!/usr/bin/env python3
"""Check guest cgroup placement inside one delegated user service."""

import os
from pathlib import Path
import sys


UNIT = 'droidpc-cgroup-placement.service'
CONTROLLERS = {'cpu', 'memory', 'pids'}


def membership():
    lines = Path('/proc/self/cgroup').read_text().splitlines()
    row = next((line for line in lines if line.startswith('0::')), '')
    path = Path(row[3:])
    if not path.is_absolute() or '..' in path.parts:
        raise RuntimeError('No safe cgroup v2 membership')
    return path


def child(bootstrap):
    if membership() != Path('/'):
        raise RuntimeError('Cgroup namespace is not rooted at droidpc-init')
    android_init = bootstrap / 'android-init'
    android_init.mkdir()
    (android_init / 'cgroup.procs').write_text(str(os.getpid()))
    (bootstrap / 'cgroup.subtree_control').write_text(
        '+cpu +memory +pids'
    )
    if membership() != Path('/android-init'):
        raise RuntimeError('Child did not move below the namespace root')
    enabled = set(
        (bootstrap / 'cgroup.subtree_control').read_text().split()
    )
    if not CONTROLLERS <= enabled:
        raise RuntimeError(f'Namespace-root controllers not enabled: {enabled}')
    available = set(
        (bootstrap / 'cgroup.controllers').read_text().split()
    )
    if not CONTROLLERS <= available:
        raise RuntimeError(f'Namespace-root controllers unavailable: {available}')
    if bootstrap.name != 'droidpc-init':
        raise RuntimeError('Unexpected namespace root cgroup')
    if (bootstrap.parent / 'cgroup.procs').read_text().strip():
        raise RuntimeError('Init cgroup still contains a process')

    service = bootstrap / 'droidpc-test-service'
    service.mkdir()
    (service / 'cgroup.procs').write_text(str(os.getpid()))
    if membership() != Path('/droidpc-test-service'):
        raise RuntimeError('Could not move a process below Android init')
    print('PASS cgroup namespace and mount root align at droidpc-init', flush=True)
    print('PASS namespace root enabled cpu memory pids for child groups', flush=True)
    print('PASS process moved into an init-owned service cgroup', flush=True)


def parent():
    if os.geteuid() == 0:
        raise RuntimeError('Run as the normal user, without sudo')
    group = membership()
    if group.name != UNIT:
        raise RuntimeError(f'Run inside {UNIT}')
    root = Path('/sys/fs/cgroup') / group.relative_to('/')
    if (root / 'cgroup.procs').read_text().split() != [str(os.getpid())]:
        raise RuntimeError('The service must contain only this process')
    available = set((root / 'cgroup.controllers').read_text().split())
    if not CONTROLLERS <= available:
        raise RuntimeError(f'Missing controllers: {CONTROLLERS - available}')

    manager = root / 'manager'
    guest = root / 'guest'
    init = guest / 'init'
    bootstrap = init / 'droidpc-init'
    android_init = bootstrap / 'android-init'
    service = bootstrap / 'droidpc-test-service'
    manager.mkdir()
    (manager / 'cgroup.procs').write_text(str(os.getpid()))
    (root / 'cgroup.subtree_control').write_text(
        '+cpu +memory +pids'
    )
    guest.mkdir()
    (guest / 'cgroup.subtree_control').write_text(
        '+cpu +memory +pids'
    )
    init.mkdir()
    (init / 'cgroup.subtree_control').write_text(
        '+cpu +memory +pids'
    )
    bootstrap.mkdir()
    try:
        pid = os.fork()
        if pid == 0:
            (bootstrap / 'cgroup.procs').write_text(str(os.getpid()))
            os.execv('/usr/bin/unshare', [
                'unshare', '--user', '--map-auto',
                '--map-root-user', '--cgroup',
                '/usr/bin/python3', str(Path(__file__).resolve()),
                'child', str(bootstrap),
            ])
        _, status = os.waitpid(pid, 0)
        if not os.WIFEXITED(status) or os.WEXITSTATUS(status) != 0:
            raise RuntimeError(f'Guest child failed: status {status}')
    finally:
        if service.exists():
            service.rmdir()
        if android_init.exists():
            android_init.rmdir()
        if init.exists():
            if bootstrap.exists():
                (bootstrap / 'cgroup.subtree_control').write_text(
                    '-cpu -memory -pids'
                )
                bootstrap.rmdir()
            (init / 'cgroup.subtree_control').write_text(
                '-cpu -memory -pids'
            )
            init.rmdir()
        if guest.exists():
            (guest / 'cgroup.subtree_control').write_text(
                '-cpu -memory -pids'
            )
        guest.rmdir()
        (root / 'cgroup.subtree_control').write_text(
            '-cpu -memory -pids'
        )
        (root / 'cgroup.procs').write_text(str(os.getpid()))
        manager.rmdir()
    print('PASS temporary guest cgroup removed')


if __name__ == '__main__':
    try:
        if len(sys.argv) == 1:
            parent()
        elif len(sys.argv) == 3 and sys.argv[1] == 'child':
            child(Path(sys.argv[2]))
        else:
            raise RuntimeError('Invalid probe arguments')
    except (OSError, RuntimeError) as error:
        raise SystemExit(f'FAIL: {error}') from error
