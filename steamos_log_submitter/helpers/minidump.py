# SPDX-License-Identifier: LGPL-2.1-or-later
# vim:ts=4:sw=4:et
#
# Copyright (c) 2022-2024 Valve Software
# Maintainer: Vicki Pfau <vi@endrift.com>
import os
import minidump.aminidumpfile  # type: ignore[import-untyped]
import minidump.common_structs  # type: ignore[import-untyped]
from minidump.exceptions import (  # type: ignore[import-untyped]
    MinidumpException, MinidumpHeaderSignatureMismatchException, MinidumpHeaderFlagsException)
from typing import Final
from . import Helper, HelperResult

from steamos_log_submitter.aggregators.sentry import MinidumpEvent
import steamos_log_submitter as sls

# Extra stream types
# Breakpad extensions (Gg)
MD_RAW_BREAKPAD_INFO: Final[int] = 0x47670001
MD_RAW_ASSERTION_INFO: Final[int] = 0x47670002
MD_LINUX_CPU_INFO: Final[int] = 0x47670003
MD_LINUX_PROC_STATUS: Final[int] = 0x47670004
MD_LINUX_LSB_RELEASE: Final[int] = 0x47670005
MD_LINUX_CMD_LINE: Final[int] = 0x47670006
MD_LINUX_ENVIRON: Final[int] = 0x47670007
MD_LINUX_AUXV: Final[int] = 0x47670008
MD_LINUX_MAPS: Final[int] = 0x47670009
MD_LINUX_DSO_DEBUG: Final[int] = 0x4767000a
# Crashpad extensions (CP)
MD_CRASHPAD_INFO_STREAM: Final[int] = 0x43500001


class MinidumpHelper(Helper):
    valid_extensions = frozenset({'.md', '.dmp'})
    journal_seconds = 30

    @staticmethod
    def sanitize_environ(env: dict[str, str]) -> None:
        if 'SteamAppUser' in env:
            del env['SteamAppUser']
        home = env.get('HOME')
        user = env.get('USER')
        if home:
            del env['HOME']
            for key, value in env.items():
                env[key] = value.replace(home, '${HOME}')
        if user:
            del env['USER']
            for key, value in env.items():
                env[key] = value.replace(user, '${USER}')

    @classmethod
    async def submit(cls, fname: str) -> HelperResult:
        name, _ = os.path.splitext(os.path.basename(fname))
        name_parts = name.split('-')

        event = MinidumpEvent(cls.config['dsn'])
        try:
            event.appid = int(name_parts[-1])
        except ValueError:
            # Invalid appid
            pass

        for attr in ('executable', 'comm', 'path', 'build_id', 'pkgname', 'pkgver'):
            try:
                event.tags[attr] = os.getxattr(fname, f'user.{attr}').decode(errors='replace')
            except OSError:
                cls.logger.warning(f'Failed to get {attr} xattr on minidump.')

        try:
            cgroup = os.getxattr(fname, 'user.cgroup').decode(errors='replace')
            if cgroup:
                uid, unit = sls.util.get_unit_for_cgroup(cgroup)
                if unit is not None:
                    mtime = os.stat(fname).st_mtime
                    journal, cursor = await sls.util.read_journal(unit, uid=uid,
                                                                  allow_user=uid is not None,
                                                                  allow_system=uid is None,
                                                                  start_time=mtime - cls.journal_seconds,
                                                                  end_time=mtime)
                    if journal:
                        event.extra['journal'] = journal
        except OSError as e:
            cls.logger.warning(f'Failed to get journal on minidump: {e}')

        try:
            mf = await minidump.aminidumpfile.AMinidumpFile.parse(fname)

            for i in range(mf.header.NumberOfStreams):
                await mf.file_handle.seek(mf.header.StreamDirectoryRva + i * 12, os.SEEK_SET)
                type = await mf.file_handle.read(4)
                type_value = int.from_bytes(type, byteorder='little', signed=False)
                if type_value == MD_LINUX_CMD_LINE:
                    loc = await minidump.common_structs.MINIDUMP_LOCATION_DESCRIPTOR.aparse(mf.file_handle)
                    await mf.file_handle.seek(loc.Rva)
                    cmdline = await mf.file_handle.read(loc.DataSize)
                    event.extra['cmdline'] = [arg.decode(errors='replace') for arg in cmdline.split(b'\0')]
                elif type_value == MD_LINUX_ENVIRON:
                    loc = await minidump.common_structs.MINIDUMP_LOCATION_DESCRIPTOR.aparse(mf.file_handle)
                    await mf.file_handle.seek(loc.Rva)
                    environ = await mf.file_handle.read(loc.DataSize)
                    if environ:
                        env = {}
                        for envvar in environ.split(b'\0'):
                            if not envvar:
                                continue
                            try:
                                key, value = envvar.split(b'=', 1)
                            except ValueError:
                                cls.logger.warning(f'Got invalid environment variable: {envvar}')
                                continue
                            env[key.decode(errors='replace')] = value.decode(errors='replace')
                        cls.sanitize_environ(env)
                        event.extra['environ'] = env
                elif type_value == MD_LINUX_MAPS:
                    loc = await minidump.common_structs.MINIDUMP_LOCATION_DESCRIPTOR.aparse(mf.file_handle)
                    await mf.file_handle.seek(loc.Rva)
                    maps = await mf.file_handle.read(loc.DataSize)
                    packages = {}
                    mapped_files = []
                    for line in maps.decode(errors='replace').split('\n'):
                        mapped = line.split(maxsplit=5)
                        if len(mapped) < 6:
                            continue
                        mapped_files.append(mapped[5])
                    packages = sls.util.get_paths_packages(mapped_files)
                    if packages:
                        event.extra['packages'] = packages
        except (MinidumpException, MinidumpHeaderSignatureMismatchException, MinidumpHeaderFlagsException) as e:
            cls.logger.warning(f"Couldn't parse minidump, skipping extra data: {e}")

        cls.logger.debug(f'Uploading minidump {fname}')
        try:
            with open(fname, 'rb') as f:
                return HelperResult.check(await event.send_minidump(f))
        except ValueError:
            return HelperResult.PERMANENT_ERROR
