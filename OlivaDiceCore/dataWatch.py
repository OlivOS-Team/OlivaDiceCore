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

# Windows 等待目录事件；宿主调度负责低频核对和无原生通知时的分批回退。

import os
import threading
import time
from collections import OrderedDict
from contextlib import contextmanager, nullcontext

import OlivaDiceCore
from . import lazyDataStore as storage

try:
    import pywintypes
    import win32event
    import win32file
except ImportError:
    win32file = None


_QUIET = 0.12
_MAX_WAIT = 1.0
_CHECK_INTERVAL = 30
_RECONCILE_INTERVAL = 300
_BATCH = 512
_MAX_PENDING = 8192
# 每两秒给锁外枚举约 15 ms，避免大目录在下一次周期仍未走完；单次系统调用不能抢占。
_SCAN_SECONDS = 0.015
_DRAIN_SECONDS = 0.005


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


def _logicalKey(key):
    # 一次刷新会读取该用户的全部账号副本，不能让先到期的副本提前发布另一个副本的中间态。
    return (None, 'user', key[2]) if key[1] == 'user' else key


class _Listener:
    def __init__(self, source):
        self.source = source
        self.stop = win32event.CreateEvent(None, True, False, None)
        self.check = win32event.CreateEvent(None, False, False, None)
        self.thread = threading.Thread(target=self.run, name='OlivaDiceCore-dataWatch', daemon=True)
        self.files = OrderedDict()
        self.first = OrderedDict()
        self.copies = {}
        # 资源先于业务索引初始化，补查挂起目录通知之前的写入。
        self.due = time.monotonic() + _QUIET
        self.confirm = True

    def metadataChanged(self, now):
        # 合并成两次间隔明确的采样。后续事件不推迟首轮，避免持续写入饿死其他文件。
        if self.due is None:
            self.due = now + _QUIET
        self.confirm = True

    def changed(self, physical, now):
        global _rescan
        key = _logicalKey(physical)
        if key in self.files:
            self.files.move_to_end(key)
        elif len(self.files) >= _MAX_PENDING:
            _rescan = True
            return
        else:
            self.first[key] = now + _MAX_WAIT
        self.files[key] = now + _QUIET
        if key[1] == 'user':
            self.copies.setdefault(key, set()).add(physical[0])

    def earliest(self):
        # 分别按首次和末次事件保持次序，持续写入也不会无限延后，取最早到期项无需扫描队列。
        first = next(iter(self.first))
        last = next(iter(self.files))
        if self.first[first] < self.files[last]:
            return first, self.first[first]
        return last, self.files[last]

    def timeout(self):
        due = self.due
        if self.files:
            _, first = self.earliest()
            due = first if due is None else min(due, first)
        if due is None:
            return win32event.INFINITE
        return max(0, int((due - time.monotonic()) * 1000) + 1)

    def run(self):
        events = (self.stop, self.check, self.source.event)
        try:
            while True:
                result = win32event.WaitForMultipleObjects(events, False, self.timeout())
                if result == win32event.WAIT_OBJECT_0:
                    return
                with _pollLock:
                    if _closed:
                        return
                    if result == win32event.WAIT_OBJECT_0 + 1:
                        self.metadataChanged(time.monotonic())
                    # 等待超时后还可能被校对、导入或刷盘挡住。先收取其间到达的事件，再检查静默期。
                    changes = self.source.changes()
                    if changes is None or changes:
                        _notify(changes, self)
                    now = time.monotonic()
                    if self.due is not None and self.due <= now:
                        rerouted = _refreshMetadata()
                        self.due = time.monotonic() + _QUIET if self.confirm or rerouted else None
                        self.confirm = False
                    # 大批量更新时让出轮询锁，及时处理停止信号和下一批通知。
                    for _ in range(min(_BATCH, len(self.files))):
                        key, due = self.earliest()
                        if due > now or time.monotonic() - now >= 0.05:
                            break
                        with storage.ioLock:
                            # 业务锁等待期间也可能有同一条记录的新版本，交回下一轮先合并。
                            if self.first[key] > now and win32event.WaitForSingleObject(
                                self.source.event, 0
                            ) == win32event.WAIT_OBJECT_0:
                                break
                            del self.files[key], self.first[key]
                            _refreshFile(key, self.copies.pop(key, None))
        except Exception as exc:
            # 原生等待、解包或重新布防失败也不能让热更新静默停止。
            with _pollLock:
                _fallback(exc)


_native = None
_listener = None
_closed = True
_saved = False
_scan = None
_rescan = False
_known = {}
_pending = OrderedDict()
_retry = OrderedDict()
_pollLock = threading.Lock()
_nextPoll = 0.0
_nextCheck = 0.0
_nextScan = 0.0


def nativeActive():
    return _native is not None


def start():
    global _nextPoll, _rescan
    close()
    _rescan = False
    _known.clear()
    _pending.clear()
    _retry.clear()
    _nextPoll = 0.0
    _open()


def _open():
    global _native, _closed
    _closed = False
    if win32file is not None:
        try:
            _native = _DirectoryChanges(OlivaDiceCore.data.dataDirRoot)
        except pywintypes.error as exc:
            storage.warn(f'目录通知不可用，改为分批核对：{exc.winerror}')


def activate():
    """init 只挂起通知。等账号、索引和资源默认值都已发布，才允许处理变更。"""
    with _pollLock:
        _activate()


def _activate():
    global _listener, _nextCheck, _nextScan
    if _native is None or _listener is not None or _closed:
        return
    now = time.monotonic()
    _nextCheck = now + _CHECK_INTERVAL
    _nextScan = now + _RECONCILE_INTERVAL
    try:
        listener = _Listener(_native)
        listener.thread.start()
        _listener = listener
    except (pywintypes.error, RuntimeError) as exc:
        _fallback(exc)


def _release():
    global _native, _scan, _listener
    _listener = None
    if _native is not None:
        _native.close()
        _native = None
    if _scan is not None:
        _scan.close()
        _scan = None


def _fallback(error):
    global _rescan
    _release()
    _rescan = True
    storage.warn(f'目录通知中断，改为分批核对：{getattr(error, "winerror", type(error).__name__)}')


@contextmanager
def initializing():
    # 宿主在 init 失败后仍会回调 init_after；半成品索引不能开始接收更新。
    try:
        yield
    except Exception:
        close()
        raise


@contextmanager
def saving():
    """刷盘期间暂停刷新。失败仍由原监听器处理积压事件，成功才退出。"""
    global _closed, _saved
    with _pollLock:
        yield
        active = not _closed
        _closed = True
    close()
    _saved = active


def close():
    global _closed, _saved
    with _pollLock:
        _closed = True
        _saved = False
        listener = _listener
        if listener is not None:
            win32event.SetEvent(listener.stop)
    # 不能持有轮询锁或业务写锁等待线程退出。
    if listener is not None:
        listener.thread.join()
    with _pollLock:
        _release()


def track(path, stamp):
    if _native is not None:
        return
    folder, name = os.path.split(os.path.normpath(path))
    if stamp is None:
        if folder in _known:
            _known[folder].pop(name, None)
    else:
        _known.setdefault(folder, {})[name] = stamp


def _queue(parts, listener=None, now=None):
    if len(parts) == 3 and parts[1] == 'user':
        key = parts[0], 'user', parts[2]
    elif len(parts) == 4 and parts[1] == 'pcCard' and parts[2] in OlivaDiceCore.pcCard.cardTypes:
        key = parts[0], parts[2], parts[3]
    else:
        return
    if OlivaDiceCore.dataLoadCache.isTempFileName(key[2]):
        return
    if listener is not None:
        listener.changed(key, now)
    elif key[1] == 'user':
        _pending.setdefault(_logicalKey(key), set()).add(key[0])
    else:
        _pending[key] = None


def _checkFolder(folder, parts, remaining):
    # remaining 是本轮独占的浅快照，边走边删，避免再复制整目录的键集合。
    cold = None
    if len(parts) == 3 and parts[-1] != 'data':
        store = OlivaDiceCore.pcCard.cardStore(parts[-1]).get(parts[0])
        if isinstance(store, storage.LazyStore):
            cold = store
    try:
        try:
            listing = os.scandir(folder)
        except FileNotFoundError:
            listing = nullcontext(())
        with listing as entries:
            for entry in entries:
                name = entry.name
                if not name.endswith('.tmp') and entry.is_file():
                    before = remaining.pop(name, False)
                    if cold is None or name not in cold or cold.isLoaded(name):
                        stamp = OlivaDiceCore.dataLoadCache.getEntryKey(entry)
                        if stamp and before not in (None, stamp):
                            _queue((*parts, name))
                            if not nativeActive():
                                with storage.ioLock:
                                    track(entry.path, stamp)
                yield
    except OSError as exc:
        storage.warn(f'目录核对失败：{folder} ({exc.errno})')
        return
    # 正常走完或目录消失才检查删除。刷新时重新读取当前文件状态，不按快照直接删记录。
    for name in remaining:
        _queue((*parts, name))
        if not nativeActive():
            with storage.ioLock:
                _known.get(folder, {}).pop(name, None)
        yield


def _reconcile(force):
    root = OlivaDiceCore.data.dataDirRoot
    hosts = set()
    with os.scandir(root) as entries:
        for entry in entries:
            if entry.is_dir():
                hosts.add(entry.name)
            yield
    if force:
        users = yield from OlivaDiceCore.userConfig.collectUserFileStates()
        cards = yield from OlivaDiceCore.pcCard.collectCardFileStates()
        hosts.update(users)
        hosts.update(host for host, _ in cards)
    with storage.ioLock:
        hosts.update(OlivaDiceCore.pcCard.dictPcCardData)
        tracked = tuple(_known)
    hosts.update(os.path.relpath(folder, root).split(os.sep)[0] for folder in tracked)
    for host in hosts:
        for parts in [(host, 'user')] + [(host, 'pcCard', kind) for kind in OlivaDiceCore.pcCard.cardTypes]:
            directory = os.path.normpath(os.path.join(root, *parts))
            if force:
                known = users.pop(host, {}) if parts[1] == 'user' else cards.pop((host, parts[-1]), {})
                if not nativeActive():
                    with storage.ioLock:
                        _known[directory] = known.copy()
            else:
                with storage.ioLock:
                    known = _known.get(directory, {}).copy()
            yield from _checkFolder(directory, parts, known)
            yield


def _notify(changes, listener=None):
    global _rescan
    now = time.monotonic()
    metadata = changes is None
    if changes is None:
        _rescan = True
    else:
        for action, relative in changes:
            parts = relative.split(os.sep)
            if len(parts) == 1:
                if action != 3:
                    metadata = _rescan = True
            elif parts[1] in ('console', 'extend', 'censor'):
                if not parts[-1].endswith('.tmp') and not parts[-1].startswith('~$'):
                    metadata = True
            elif (len(parts) == 2 and parts[1] in ('user', 'pcCard')) or (len(parts) == 3 and parts[1] == 'pcCard'):
                if action != 3:  # 整目录移入、移走可能没有子文件事件。
                    _rescan = True
            else:
                _queue(parts, listener, now)
    if metadata and listener is not None:
        listener.metadataChanged(now)


def _collect():
    global _scan, _rescan
    # init 和 init_after 之间尚未启动事件线程；同一个 OVERLAPPED 只允许一个消费者。
    if _native is not None and _listener is None:
        try:
            _notify(_native.changes())
        except pywintypes.error as exc:
            _fallback(exc)
    if _scan is None and (_rescan or _native is None):
        _scan = _reconcile(_rescan)
        _rescan = False
    if _scan is not None and len(_pending) < _BATCH:
        try:
            deadline = time.perf_counter() + _SCAN_SECONDS
            for _ in range(4096):
                if next(_scan, False) is False:
                    _scan = None
                    break
                if time.perf_counter() >= deadline or len(_pending) >= _BATCH:
                    break
        except OSError:
            _scan = None
            _rescan = True
            raise


@contextmanager
def accountImport(targetBotHash, incoming):
    """Master 负责替换/回滚目标目录。跨账号副本在其余准备完成后才提交。"""
    global _scan, _rescan
    users = OlivaDiceCore.userConfig
    cards = OlivaDiceCore.pcCard
    # 按全局锁序先持 _pollLock，并关闭残留 _scan 释放 Windows 上的 scandir 目录句柄。
    with _pollLock, storage.ioLock, users.gUserConfigLock:
        try:
            if _scan is not None:
                _scan.close()
                _scan = None
            cards.flushCardWrites()
            changes = users.prepareAccountImport(targetBotHash, incoming)
            yield
            with OlivaDiceCore.configCache.replaceAccount(targetBotHash), \
                    OlivaDiceCore.resourceCache.replaceAccount(targetBotHash), cards.replaceHost(targetBotHash):
                users.commitAccountImport(changes)
        finally:
            _rescan = True


def _refreshFile(key, copies):
    global _rescan
    host, kind, name = key
    retry = key in _retry
    previous = _retry.pop(key, None)
    if previous and previous is not copies:
        copies.update(previous)
    try:
        if kind == 'user':
            OlivaDiceCore.userConfig.refreshUserFiles(copies, name)
        else:
            OlivaDiceCore.pcCard.refreshCardFile(host, kind, name)
    except (OSError, ValueError) as exc:
        if len(_retry) < _MAX_PENDING:
            _retry[key] = copies
        else:
            _rescan = True
        if not retry:
            storage.warn(f'数据更新失败，稍后重试：{kind} ({type(exc).__name__})')


def _drain(queue, limit):
    if not queue:
        return
    deadline = time.perf_counter() + _DRAIN_SECONDS
    for _ in range(min(limit, len(queue))):
        key = next(iter(queue))
        copies = queue[key]
        if queue is _pending:
            del queue[key]
        if _listener is not None and key in _listener.files:
            if copies:
                _listener.copies[key].update(copies)
            if queue is _retry:
                del queue[key]
        else:
            _refreshFile(key, copies)
        if time.perf_counter() >= deadline:
            break


def _pollFiles():
    # _pollLock 串行推进核对，目录 I/O 不占业务写锁。只有做快照和应用实际变更时短暂加锁。
    _collect()
    # 重试不能占用新变化的名额，也不能因一批长期被占用的文件卡住目录枚举。
    _drain(_retry, 32)
    _drain(_pending, _BATCH)
    OlivaDiceCore.userConfig.pollUserChanges()


def _refreshMetadata():
    relations = OlivaDiceCore.console.dictAccountRelationConfig.get('unity')
    for refresh in (OlivaDiceCore.configCache.poll, OlivaDiceCore.resourceCache.poll):
        try:
            refresh()
        except (OSError, ValueError) as exc:
            storage.warn(f'配置刷新失败：{refresh.__module__} ({type(exc).__name__})')
    # 新绑定的离线主账号在关系发布后才开始首次观测，还需一次稳定性确认。
    return relations is not OlivaDiceCore.console.dictAccountRelationConfig.get('unity')


def poll(scheduled=False):
    global _nextPoll, _nextCheck, _nextScan, _rescan, _saved
    now = time.monotonic()
    if (not scheduled and now < _nextPoll) or not _pollLock.acquire(False):
        return
    try:
        if _saved:
            # 实例停机时若别的插件保存失败，宿主会取消停机并恢复本代调度或消息回调。
            _saved = False
            _rescan = True
            _open()
            _activate()
        if _closed:
            return
        _nextPoll = now + 2
        if _listener is None:
            _refreshMetadata()
        else:
            if now >= _nextCheck:
                win32event.SetEvent(_listener.check)
                _nextCheck = now + _CHECK_INTERVAL
            if now >= _nextScan:
                _rescan = True
                _nextScan = now + _RECONCILE_INTERVAL
        try:
            _pollFiles()
        except (OSError, ValueError) as exc:
            storage.warn(f'数据核对失败：{type(exc).__name__}')
    finally:
        _pollLock.release()
