# -*- encoding: utf-8 -*-
r"""
_______________________    _________________________________________
__  __ \__  /____  _/_ |  / /__    |__  __ \___  _/_  ____/__  ____/
_  / / /_  /  __  / __ | / /__  /| |_  / / /__  / _  /    __  __/
/ /_/ /_  /____/ /  __ |/ / _  ___ |  /_/ /__/ /  / /___  _  /___
\____/ /_____/___/  _____/  /_/  |_/_____/ /___/  \____/  /_____/

@File      :   dataWatch.py
@Author    :   lunzhiPenxil仑质
@Contact   :   lunzhipenxil@gmail.com
@License   :   AGPL
@Copyright :   (C) 2020-2026, OlivOS-Team
@Desc      :   None
"""

# 由宿主调度的变更合并器。Windows 只收目录事件，丢事件或无原生支持时分批校对。

import os
import threading
import time
from contextlib import contextmanager
from collections import OrderedDict

import OlivaDiceCore
from . import lazyDataStore as storage

try:
    import pywintypes
    import win32event
    import win32file
except ImportError:
    win32file = None


class _DirectoryChanges:
    def __init__(self, root):
        self.buffer = win32file.AllocateReadBuffer(65536)
        self.operation = pywintypes.OVERLAPPED()
        self.event = win32event.CreateEvent(None, True, False, None)
        self.operation.hEvent = self.event
        # FILE_LIST_DIRECTORY, 共享读写和删除，目录句柄、异步 I/O。
        self.handle = win32file.CreateFile(root, 1, 7, None, 3, 0x42000000, None)
        self.pending = False
        try:
            self.arm()
        except pywintypes.error:
            self.handle.Close()
            raise

    def arm(self):
        win32event.ResetEvent(self.event)
        # 文件名、目录名、大小、最后写入。
        win32file.ReadDirectoryChangesW(self.handle, self.buffer, True, 0x1b, self.operation, None)
        self.pending = True

    def changes(self):
        if win32event.WaitForSingleObject(self.event, 0) != win32event.WAIT_OBJECT_0:
            return ()
        self.pending = False
        size = win32file.GetOverlappedResult(self.handle, self.operation, False)
        result = win32file.FILE_NOTIFY_INFORMATION(self.buffer, size) if size else None
        self.arm()
        return result

    def close(self):
        # 关闭最后一个句柄取消待决读取，等待内核归还异步缓冲区。
        self.handle.Close()
        if self.pending:
            win32event.WaitForSingleObject(self.event, win32event.INFINITE)
            self.pending = False


_native = None
_scan = None
_rescan = False
_known = {}
_pending = OrderedDict()
_pollLock = threading.Lock()
_nextPoll = 0.0


def nativeActive():
    return _native is not None


def start():
    global _native, _scan, _nextPoll, _rescan
    close()
    _rescan = False
    _known.clear()
    _pending.clear()
    _scan = None
    _nextPoll = 0.0
    if win32file is not None:
        try:
            _native = _DirectoryChanges(OlivaDiceCore.data.dataDirRoot)
        except pywintypes.error as exc:
            storage.warn(f'目录通知不可用，改为分批核对：{exc.winerror}')


def close():
    global _native, _scan
    if _native is not None:
        _native.close()
        _native = None
    if _scan is not None:
        _scan.close()
        _scan = None


def track(path, stamp):
    if _native is not None:
        return
    folder, name = os.path.split(os.path.normpath(path))
    if stamp is None:
        if folder in _known:
            _known[folder].pop(name, None)
    else:
        _known.setdefault(folder, {})[name] = stamp


def _queue(parts):
    if len(parts) == 3 and parts[1] == 'user':
        key = parts[0], 'user', parts[2]
    elif len(parts) == 4 and parts[1] == 'pcCard' and parts[2] in OlivaDiceCore.pcCard.cardTypes:
        key = parts[0], parts[2], parts[3]
    else:
        return
    if not OlivaDiceCore.dataLoadCache.isTempFileName(key[2]):
        _pending[key] = None


def _checkFolder(folder, parts, known):
    # 删除事件在完整枚举成功后才发布，避免将暂时无法读取的目录误认为已清空。
    remaining = set(known)
    cold = None
    if len(parts) == 3 and parts[-1] != 'data':
        store = OlivaDiceCore.pcCard.cardStore(parts[-1]).get(parts[0])
        if isinstance(store, storage.LazyStore):
            cold = store
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                name = entry.name
                if name.endswith('.tmp') or not entry.is_file():
                    continue
                remaining.discard(name)
                if cold is not None and name in cold and not cold.isLoaded(name):
                    yield
                    continue
                stamp = OlivaDiceCore.dataLoadCache.getEntryKey(entry)
                if stamp and (name not in known or known[name] not in (None, stamp)):
                    _queue((*parts, name))
                    track(entry.path, stamp)
                yield
    except FileNotFoundError:
        pass
    except OSError as exc:
        storage.warn(f'目录核对失败：{folder} ({exc.errno})')
        return
    for name in remaining:
        _queue((*parts, name))
        known.pop(name, None)
        yield


def _reconcile(force):
    root = OlivaDiceCore.data.dataDirRoot
    with os.scandir(root) as entries:
        hosts = {entry.name for entry in entries if entry.is_dir()}
    if force:
        # 只在通知溢出或整个目录被移动时生成对照表，不将十几万未变文件放进事件队列。
        users = OlivaDiceCore.userConfig.userFileStates()
        cards = OlivaDiceCore.pcCard.cardFileStates()
        hosts.update(users)
        hosts.update(host for host, _ in cards)
    hosts.update(OlivaDiceCore.pcCard.dictPcCardData)
    hosts.update(os.path.relpath(folder, root).split(os.sep)[0] for folder in _known)
    for host in hosts:
        for parts in [(host, 'user')] + [(host, 'pcCard', kind) for kind in OlivaDiceCore.pcCard.cardTypes]:
            directory = os.path.normpath(os.path.join(root, *parts))
            if force:
                known = users.pop(host, {}) if parts[1] == 'user' else cards.pop((host, parts[-1]), {})
                if not nativeActive():
                    _known[directory] = known
            else:
                known = _known.get(directory, {})
            yield from _checkFolder(directory, parts, known)


def _collect():
    global _scan, _rescan
    if _native is not None:
        try:
            changes = _native.changes()
        except pywintypes.error as exc:
            storage.warn(f'目录通知中断，改为分批核对：{exc.winerror}')
            close()
            changes = None
        if changes is None:
            _rescan = True
        else:
            for action, relative in changes:
                parts = relative.split(os.sep)
                if (len(parts) == 1 or (len(parts) == 2 and parts[1] in ('user', 'pcCard'))
                        or (len(parts) == 3 and parts[1] == 'pcCard')):
                    # 常规建目录时，后续逐文件写入另有通知；移入已有目录或整目录删除需校对。
                    if action in (2, 4, 5):
                        _rescan = True
                else:
                    _queue(parts)
    if _scan is None and (_rescan or _native is None):
        _scan = _reconcile(_rescan)
        _rescan = False
    if _scan is not None:
        for _ in range(4096):
            if next(_scan, False) is False:
                _scan = None
                break


@contextmanager
def accountImport(targetBotHash, incoming):
    """Master 负责替换/回滚目标目录。跨账号副本在其余准备完成后才提交。"""
    users = OlivaDiceCore.userConfig
    cards = OlivaDiceCore.pcCard
    with storage.ioLock, users.gUserConfigLock:
        cards.flushCardWrites()
        changes = users.prepareAccountImport(targetBotHash, incoming)
        yield
        with OlivaDiceCore.configCache.replaceAccount(targetBotHash), \
                OlivaDiceCore.resourceCache.replaceAccount(targetBotHash), cards.replaceHost(targetBotHash):
            users.commitAccountImport(changes)


def _pollFiles():
    with storage.ioLock:
        _collect()
    for _ in range(min(512, len(_pending))):
        (host, kind, name), _value = _pending.popitem(last=False)
        try:
            if kind == 'user':
                OlivaDiceCore.userConfig.refreshUserFile(host, name)
            else:
                OlivaDiceCore.pcCard.refreshCardFile(host, kind, name)
        except OSError as exc:
            _pending[host, kind, name] = None
            storage.warn(f'数据更新失败，稍后重试：{kind} ({exc.errno})')
            break
    OlivaDiceCore.userConfig.pollUserChanges()


def poll(scheduled=False):
    global _nextPoll
    if (not scheduled and time.monotonic() < _nextPoll) or not _pollLock.acquire(False):
        return
    try:
        _nextPoll = time.monotonic() + 2
        for refresh in (OlivaDiceCore.configCache.poll, OlivaDiceCore.resourceCache.poll, _pollFiles):
            try:
                refresh()
            except (OSError, ValueError) as exc:
                storage.warn(f'配置刷新失败：{refresh.__module__} ({type(exc).__name__})')
    finally:
        _pollLock.release()
