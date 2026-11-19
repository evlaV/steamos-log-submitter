#!/usr/bin/python
# SPDX-License-Identifier: LGPL-2.1-or-later
# vim:ts=4:sw=4:et
#
# Copyright (c) 2023-2026 Valve Software
# Maintainer: Vicki Pfau <vi@endrift.com>
import io
import os
import shutil
import subprocess
import sys

import steamos_log_submitter as sls
import steamos_log_submitter.hooks.coredump as hook

from .. import always_raise, unreachable, Popen, BytesIO
from .. import count_hits  # NOQA: F401


def test_tee_basic() -> None:
    out = io.BytesIO(b'a' * 4095 + b'b' * 4097)
    in_a = Popen(stdin=BytesIO())
    in_b = Popen(stdin=BytesIO())

    assert in_a.stdin
    assert in_b.stdin

    hook.tee(out, (in_a, in_b))  # type: ignore[arg-type]

    assert in_a.stdin.getvalue() == out.getvalue()
    assert in_b.stdin.getvalue() == out.getvalue()


def test_tee_missing_stdin() -> None:
    out = io.BytesIO(b'a' * 4095 + b'b' * 4097)
    in_a = Popen()
    in_b = Popen(stdin=BytesIO())

    assert not in_a.stdin
    assert in_b.stdin

    hook.tee(out, (in_a, in_b))  # type: ignore[arg-type]

    assert in_a.stdin is None
    assert in_b.stdin.getvalue() == out.getvalue()


def test_tee_broken_in() -> None:
    out = io.BytesIO(b'a' * 4095 + b'b' * 4097)
    in_a = Popen(stdin=BytesIO())
    in_b = Popen(stdin=BytesIO())

    assert in_a.stdin
    in_a.stdin.write = always_raise(OSError)  # type: ignore[method-assign]

    assert in_b.stdin

    hook.tee(out, (in_a, in_b))  # type: ignore[arg-type]

    assert in_a.stdin.getvalue() == b''
    assert in_b.stdin.getvalue() == out.getvalue()


def test_tee_broken_close(count_hits) -> None:
    out = io.BytesIO(b'a' * 4095 + b'b' * 4097)
    in_a = Popen(stdin=io.BytesIO(), wait=count_hits)

    assert in_a.stdin
    in_a.stdin.close = always_raise(OSError)  # type: ignore[method-assign]
    hook.tee(out, (in_a,))  # type: ignore[arg-type]

    assert in_a.stdin.getvalue() == out.getvalue()
    assert count_hits.hits == 1


def test_should_collect() -> None:
    assert hook.should_collect('/usr/bin/true')
    assert hook.should_collect('/usr/lib/Xorg')
    assert hook.should_collect('/tmp/virus')
    assert not hook.should_collect('/tmp/.mount_not_a_virus')
    assert hook.should_collect('/home/deck/.local/bin/ruby')
    assert not hook.should_collect('/home/deck/.local/share/Steam/ubuntu12_64/secret')
    assert not hook.should_collect('/app/bin/ikea')
    assert not hook.should_collect('/home/deck/homebrew/bin/crashomatic')


def test_basic(monkeypatch) -> None:
    attempt = 0
    tmpfile = f'{sls.pending}/minidump/.staging-1-e-P-None.dmp'

    def fake_subprocess(*args, **kwargs) -> Popen:
        nonlocal attempt
        ret = Popen(stdin=io.BytesIO(), returncode=0)
        assert attempt < 3
        if attempt == 0:
            assert args[0] == ['/usr/lib/systemd/systemd-coredump', 'P', 'u', 'g', 's', '1', 'c', 'h']
        elif attempt == 1:
            assert args[0] == ['/usr/lib/breakpad/core_handler', 'P', tmpfile]
        elif attempt == 2:
            assert args[0] == ['/usr/bin/pacman', '-Qo', 'E']
            ret.returncode = 1
        attempt += 1
        return ret

    def setxattr(filename: str, name: str, value: bytes) -> None:
        assert filename == tmpfile
        if name == 'user.executable':
            assert value == b'f'
        elif name == 'user.comm':
            assert value == b'e'
        elif name == 'user.path':
            assert value == b'E'
        else:
            assert False

    monkeypatch.setattr(hook, 'tee', lambda *_: None)
    monkeypatch.setattr(os, 'rename', lambda *_: None)
    monkeypatch.setattr(os, 'setxattr', setxattr)
    monkeypatch.setattr(shutil, 'chown', lambda *args, **kwargs: None)
    monkeypatch.setattr(subprocess, 'Popen', fake_subprocess)
    monkeypatch.setattr(subprocess, 'run', fake_subprocess)
    monkeypatch.setattr(sys, 'argv', ['python', 'P', 'e', 'u', 'g', 's', '1', 'c', 'h', 'f', 'E'])

    assert hook.run()


def test_broken_xattr(monkeypatch, count_hits) -> None:
    def fake_subprocess(*args, **kwargs) -> Popen:
        ret = Popen()
        ret.stdin = io.BytesIO()
        return ret

    monkeypatch.setattr(hook, 'tee', lambda *_: None)
    monkeypatch.setattr(os, 'rename', count_hits)
    monkeypatch.setattr(os, 'setxattr', always_raise(OSError))
    monkeypatch.setattr(shutil, 'chown', lambda *args, **kwargs: None)
    monkeypatch.setattr(subprocess, 'Popen', fake_subprocess)
    monkeypatch.setattr(sys, 'argv', ['python', 'P', 'e', 'u', 'g', 's', '1', 'c', 'h', 'f', 'E'])

    assert hook.run()

    assert count_hits.hits == 1


def test_buildid(monkeypatch) -> None:
    def setxattr(filename: str, name: str, value: bytes) -> None:
        if name == 'user.build_id':
            assert value == b'119204b9ea6bcb6be2919ff01d9fe44902088c4c'

    monkeypatch.setattr(hook, 'tee', lambda *_: None)
    monkeypatch.setattr(os, 'rename', lambda *_: None)
    monkeypatch.setattr(os, 'setxattr', setxattr)
    monkeypatch.setattr(shutil, 'chown', lambda *args, **kwargs: None)
    monkeypatch.setattr(subprocess, 'Popen', lambda *args, **kwargs: Popen(stdin=io.BytesIO(), returncode=0))
    monkeypatch.setattr(subprocess, 'run', lambda *args, **kwargs: Popen(stdin=io.BytesIO(), returncode=1))
    monkeypatch.setattr(sys, 'argv', ['python', '', '', '', '', '', '1', '', '', '',
                                      os.path.dirname(os.path.abspath(__file__)) + '/elf'])

    assert hook.run()


def test_package(monkeypatch, count_hits) -> None:
    tmpfile = f'{sls.pending}/minidump/.staging-1-e-P-None.dmp'

    def fake_subprocess(*args, **kwargs) -> subprocess.CompletedProcess:
        assert args[0] == ['/usr/bin/pacman', '-Qo', 'E']
        count_hits()
        return subprocess.CompletedProcess(args=args[0], stdout='E is owned by steam 0.6.9\n', returncode=0)

    def setxattr(filename: str, name: str, value: bytes) -> None:
        assert filename == tmpfile
        if name == 'user.pkgname':
            assert value == b'steam'
        elif name == 'user.pkgver':
            assert value == b'0.6.9'
        else:
            return
        count_hits()

    monkeypatch.setattr(hook, 'tee', lambda *_: None)
    monkeypatch.setattr(os, 'rename', lambda *_: None)
    monkeypatch.setattr(os, 'setxattr', setxattr)
    monkeypatch.setattr(shutil, 'chown', lambda *args, **kwargs: None)
    monkeypatch.setattr(subprocess, 'Popen', lambda *args, **kwargs: Popen(stdin=io.BytesIO(), returncode=0))
    monkeypatch.setattr(subprocess, 'run', fake_subprocess)
    monkeypatch.setattr(sys, 'argv', ['python', 'P', 'e', 'u', 'g', 's', '1', 'c', 'h', 'f', 'E'])

    assert hook.run()

    assert count_hits.hits == 3


def run_systemd_coredump(monkeypatch, *extra: str) -> tuple[list[str], dict]:
    calls = []

    def fake_subprocess(*args, **kwargs) -> Popen:
        calls.append((args[0], kwargs))
        ret = Popen()
        ret.stdin = io.BytesIO()
        return ret

    monkeypatch.setattr(hook, 'tee', lambda *_: None)
    monkeypatch.setattr(os, 'rename', lambda *_: None)
    monkeypatch.setattr(os, 'setxattr', unreachable)
    monkeypatch.setattr(shutil, 'chown', lambda *args, **kwargs: None)
    monkeypatch.setattr(subprocess, 'Popen', fake_subprocess)
    monkeypatch.setattr(sys, 'argv', ['python', 'P', 'e', 'u', 'g', 's', '1', 'c', 'h', 'f', '/home/deck/.local/share/Steam/ubuntu12_64/cef.so', *extra])

    assert not hook.run()
    assert len(calls) == 1
    return calls[0]


def test_no_collect(monkeypatch) -> None:
    args, _ = run_systemd_coredump(monkeypatch)
    assert args == ['/usr/lib/systemd/systemd-coredump', 'P', 'u', 'g', 's', '1', 'c', 'h']


def test_dumpable(monkeypatch) -> None:
    args, _ = run_systemd_coredump(monkeypatch, 'd')
    assert args == ['/usr/lib/systemd/systemd-coredump', 'P', 'u', 'g', 's', '1', 'c', 'h', 'd']


def test_dumpable_warning(monkeypatch, caplog) -> None:
    run_systemd_coredump(monkeypatch)
    assert 'No dumpability' in caplog.text

    caplog.clear()
    run_systemd_coredump(monkeypatch, '1')
    assert 'No dumpability' not in caplog.text


def test_pidfd(monkeypatch) -> None:
    fd = os.open(os.devnull, os.O_RDONLY)
    try:
        args, kwargs = run_systemd_coredump(monkeypatch, '1', str(fd))
    finally:
        os.close(fd)

    assert args == ['/usr/lib/systemd/systemd-coredump', 'P', 'u', 'g', 's', '1', 'c', 'h', '1', str(fd)]
    assert kwargs['pass_fds'] == (fd,)


def test_pidfd_empty(monkeypatch) -> None:
    # kernels older than 6.16 expand %F to an empty string
    args, kwargs = run_systemd_coredump(monkeypatch, '1', '')

    assert args == ['/usr/lib/systemd/systemd-coredump', 'P', 'u', 'g', 's', '1', 'c', 'h', '1']
    assert not kwargs['pass_fds']


def test_pidfd_closed(monkeypatch) -> None:
    fd = os.open(os.devnull, os.O_RDONLY)
    os.close(fd)

    args, kwargs = run_systemd_coredump(monkeypatch, '1', str(fd))

    assert args == ['/usr/lib/systemd/systemd-coredump', 'P', 'u', 'g', 's', '1', 'c', 'h', '1']
    assert not kwargs['pass_fds']
