# -*- encoding: utf-8 -*-
r"""
_______________________    _________________________________________
__  __ \__  /____  _/_ |  / /__    |__  __ \___  _/_  ____/__  ____/
_  / / /_  /  __  / __ | / /__  /| |_  / / /__  / _  /    __  __/
/ /_/ /_  /____/ /  __ |/ / _  ___ |  /_/ /__/ /  / /___  _  /___
\____/ /_____/___/  _____/  /_/  |_/_____/ /___/  \____/  /_____/

@File      :   lazyDataStore.py
@Author    :   lunzhiPenxil仑质
@Contact   :   lunzhipenxil@gmail.com
@License   :   AGPL
@Copyright :   (C) 2020-2026, OlivOS-Team
@Desc      :   None
"""

# JSON 业务数据的按需读取和同目录原子提交。缓存不驱逐，允许调用方原地更新嵌套字典。

import json
import os
import shutil
import tempfile
import threading
import time
from collections.abc import MutableMapping
from functools import wraps

import OlivaDiceCore


# 导入、外部文件更新和内部写盘的顺序必须一致。只读缓存命中不需要此锁。
ioLock = threading.RLock()


def serialized(func):
    @wraps(func)
    def locked(*args, **kwargs):
        with ioLock:
            return func(*args, **kwargs)
    return locked


class LazyStore(MutableMapping):
    """键的顺序和可见性独立于值缓存。删除/清空仅作用于内存。"""

    def __init__(self, keys, load, lock=None):
        self._keys = dict.fromkeys(keys)
        self._cache = {}
        self._load = load
        self._lock = lock if lock is not None else threading.RLock()

    def __contains__(self, key):
        return key in self._keys

    def __len__(self):
        return len(self._keys)

    def __iter__(self):
        with self._lock:
            return iter(tuple(self._keys))

    def __getitem__(self, key):
        try:
            return self._cache[key]
        except KeyError:
            pass
        with self._lock:
            if key not in self._keys:
                raise KeyError(key)
            if key not in self._cache:
                self._cache[key] = self._load(key)
            return self._cache[key]

    def __setitem__(self, key, value):
        with self._lock:
            self._cache[key] = value
            self._keys[key] = None

    def __delitem__(self, key):
        with self._lock:
            del self._keys[key]
            self._cache.pop(key, None)

    def setdefault(self, key, default=None):
        with self._lock:
            if key not in self._keys:
                self[key] = default
            return self[key]

    def clear(self):
        with self._lock:
            self._keys.clear()
            self._cache.clear()

    def isLoaded(self, key):
        return key in self._cache

    def loadedCount(self):
        return len(self._cache)

    def invalidate(self, key):
        with self._lock:
            self._keys[key] = None
            self._cache.pop(key, None)


def warn(text):
    OlivaDiceCore.msgReply.globalLog(3, text, [('OlivaDice', 'default'), ('Data', 'default')])


def fileStamp(path):
    try:
        st = os.stat(path)
    except FileNotFoundError:
        return None
    return st.st_mtime_ns, st.st_size, st.st_ctime_ns


def readRecord(path, dataType, dataName):
    raw = OlivaDiceCore.dataLoadCache.readFileBytes(path)
    if raw is None:
        return None
    try:
        data = json.loads(raw.decode('utf-8-sig'))
        if not isinstance(data, dict):
            raise ValueError('根节点必须为对象')
    except (ValueError, UnicodeDecodeError, RecursionError) as exc:
        warn(f'[{dataType}]读取失败：{dataName} ({type(exc).__name__})')
        raise ValueError(f'{dataType}格式错误：{dataName}') from exc
    return data


def atomicBytes(path, payload):
    directory = os.path.dirname(path) or '.'
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=directory, prefix=os.path.basename(path) + '.', suffix='.tmp')
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(payload)
        for attempt in range(5):
            try:
                os.replace(tmp, path)
                tmp = None
                return
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(0.02)
    finally:
        if tmp is not None:
            try:
                os.unlink(tmp)
            except FileNotFoundError:
                pass


def atomicWrite(path, data):
    atomicBytes(path, json.dumps(data, ensure_ascii=False, indent=4).encode('utf-8'))


def preserveConflict(path):
    """只有磁盘版本与未保存数据冲突时才保留副本；复制失败不得继续覆盖原件。"""
    root = OlivaDiceCore.data.dataDirRoot
    relative = os.path.relpath(path, root)
    if not os.path.exists(path):
        warn(f'检测到外部删除，保留未保存的内存修改：{relative}')
        return
    backup = os.path.join(OlivaDiceCore.data.backupDirRoot, 'conflicts', str(time.time_ns()), relative)
    os.makedirs(os.path.dirname(backup), exist_ok=True)
    shutil.copyfile(path, backup)
    warn(f'内存与磁盘均有修改，保留内存修改，磁盘版本已备份至 {backup}')
