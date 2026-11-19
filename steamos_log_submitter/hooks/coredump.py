#!/usr/bin/python
# SPDX-License-Identifier: LGPL-2.1-or-later
# vim:ts=4:sw=4:et
#
# Copyright (c) 2022-2026 Valve Software
# Maintainer: Vicki Pfau <vi@endrift.com>
import importlib.machinery
import logging
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Iterable
from typing import BinaryIO

import steamos_log_submitter as sls
import steamos_log_submitter.helpers
from steamos_log_submitter.logging import reconfigure_logging
from steamos_log_submitter.hooks import trigger

__loader__: importlib.machinery.SourceFileLoader
logger = logging.getLogger(__loader__.name)


def tee(infd: BinaryIO, outprocs: Iterable[subprocess.Popen]) -> None:
    while True:
        buffer = infd.read(4096)
        if not buffer:
            break
        for proc in outprocs:
            if not proc.stdin:
                continue
            try:
                proc.stdin.write(buffer)
            except Exception:
                pass

    for proc in outprocs:
        if proc.stdin:
            try:
                proc.stdin.close()
            except Exception:
                pass
        try:
            proc.wait(5)
        except Exception:
            pass


def should_collect(path: str) -> bool:
    if path.startswith('/tmp/.mount_'):
        # AppImage
        return False
    if path.startswith('/app'):
        # Flatpak
        return False
    if '/.local/share/Steam/' in path:
        # Steam-managed application, has its own handler
        return False
    if '/homebrew/' in path:
        # Homebrew package manager
        return False

    return True


def kernel_pidfd(F: str | None) -> int | None:
    # %F expands to the number of a pidfd the kernel installed in this process
    # (Linux >= 6.16), or to an empty string on older kernels.
    if not F:
        return None
    try:
        fd = int(F)
    except ValueError:
        return None
    try:
        os.fstat(fd)
    except OSError:
        logger.warning(f'pidfd {fd} passed in core_pattern is not open')
        return None
    return fd


def run() -> bool:
    P, e, u, g, s, t, c, h, f, E, *tail = sys.argv[1:]
    d = tail.pop(0) if tail else None
    F = tail.pop(0) if tail else None

    logger.info(f'Process {P} ({e}) dumped core with signal {s} at {time.ctime(int(t))}')
    try:
        appid = sls.util.get_appid(int(P))
    except ValueError:
        appid = None
    minidump = f'{t}-{e}-{P}-{appid}.dmp'
    tmpfile = f'{sls.pending}/minidump/.staging-{minidump}'
    systemd_args = [P, u, g, s, t, c, h]
    pass_fds: tuple[int, ...] = ()
    if d is not None:
        # %d (dumpability) lets systemd-coredump grant the user read access to their own core
        systemd_args.append(d)
    else:
        logger.warning('No dumpability (%d) passed in core_pattern, core will only be readable by root')
    if F is not None:
        pidfd = kernel_pidfd(F)
        # %F (pidfd) makes the metadata trustworthy (belongs to the crashed process)
        if pidfd is not None:
            systemd_args.append(str(pidfd))
            # Hand over the pidfd explicitly so that Popen doesn't close it.
            pass_fds = (pidfd,)
    systemd = subprocess.Popen(['/usr/lib/systemd/systemd-coredump', *systemd_args], stdin=subprocess.PIPE, pass_fds=pass_fds)

    path = E.replace('!', '/')
    if should_collect(path):
        breakpad = subprocess.Popen(['/usr/lib/breakpad/core_handler', P, tmpfile], stdin=subprocess.PIPE)
        tee(sys.stdin.buffer, (breakpad, systemd))

        if breakpad.returncode:
            logger.error(f'Breakpad core_handler failed with status {breakpad.returncode}')

        cgroup = None
        try:
            cgroup = sls.util.read_file(f'/proc/{P}/cgroup')
        except OSError as exc:
            logger.warning(f'Failed to read cgroup: {exc}')

        try:
            os.setxattr(tmpfile, 'user.executable', f.encode())
            os.setxattr(tmpfile, 'user.comm', e.encode())

            os.setxattr(tmpfile, 'user.path', path.encode())
            if cgroup:
                assert isinstance(cgroup, str)
                os.setxattr(tmpfile, 'user.cgroup', cgroup.encode())

            build_id = sls.util.get_exe_build_id(path)
            if build_id is not None:
                os.setxattr(tmpfile, 'user.build_id', build_id.encode())

            package = sls.util.get_path_package(path)
            if package is not None:
                os.setxattr(tmpfile, 'user.pkgname', package[0].encode())
                os.setxattr(tmpfile, 'user.pkgver', package[1].encode())
        except OSError as e:
            logger.warning('Failed to set xattrs', exc_info=e)

        shutil.chown(tmpfile, user='steamos-log-submitter')
        os.rename(tmpfile, f'{sls.pending}/minidump/{minidump}')
    else:
        tee(sys.stdin.buffer, (systemd,))

    if systemd.returncode:
        logger.error(f'systemd-coredump failed with status {systemd.returncode}')

    return should_collect(E)


if __name__ == '__main__':  # pragma: no cover
    reconfigure_logging('/var/log/steamos-log-submitter/coredump.log', remote=True)
    try:
        if run():
            trigger('minidump')
    except Exception as e:
        logger.critical('Unhandled exception', exc_info=e)
