# SPDX-License-Identifier: LGPL-2.1-or-later
# vim:ts=4:sw=4:et
#
# Copyright (c) 2026 Valve Software
# Maintainer: Vicki Pfau <vi@endrift.com>
import steamos_log_submitter as sls


def test_empty_cgroup():
    user, service = sls.util.get_unit_for_cgroup('0::/')
    assert user is None
    assert service is None


def test_null_cgroup():
    user, service = sls.util.get_unit_for_cgroup('')
    assert user is None
    assert service is None


def test_invalid_cgroup():
    user, service = sls.util.get_unit_for_cgroup('system.slice/combine.service')
    assert user is None
    assert service is None


def test_no_service():
    user, service = sls.util.get_unit_for_cgroup('0::/system.slice')
    assert user is None
    assert service is None


def test_system_service():
    user, service = sls.util.get_unit_for_cgroup('0::/system.slice/hev.service')
    assert user is None
    assert service == 'hev.service'


def test_unscoped_user_service():
    user, service = sls.util.get_unit_for_cgroup('0::/user.slice/hev.service')
    assert user is not None
    assert user == 0
    assert service == 'hev.service'


def test_scoped_user_service():
    user, service = sls.util.get_unit_for_cgroup('0::/user.slice/user-1000.slice/hev.service')
    assert user == 1000
    assert service == 'hev.service'


def test_user_app():
    user, service = sls.util.get_unit_for_cgroup('0::/user.slice/user-1000.slice/app-hev-7.scope')
    assert user == 1000
    assert service == 'app-hev-7.scope'
