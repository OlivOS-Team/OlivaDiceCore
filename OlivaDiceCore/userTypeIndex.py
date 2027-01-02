# -*- encoding: utf-8 -*-
r"""
_______________________    _________________________________________
__  __ \__  /____  _/_ |  / /__    |__  __ \___  _/_  ____/__  ____/
_  / / /_  /  __  / __ | / /__  /| |_  / / /__  / _  /    __  __/
/ /_/ /_  /____/ /  __ |/ / _  ___ |  /_/ /__/ /  / /___  _  /___
\____/ /_____/___/  _____/  /_/  |_/_____/ /___/  \____/  /_____/

@File      :   userTypeIndex.py
@Author    :   lunzhiPenxil仑质
@Contact   :   lunzhipenxil@gmail.com
@License   :   AGPL
@Copyright :   (C) 2020-2026, OlivOS-Team
@Desc      :   None
"""

# 用户统计缓存。磁盘只记每个 hash 的生效副本、文件状态和账号类型，不保存配置正文。

import json
import os
import time
import zlib
from collections import Counter

from . import lazyDataStore

_MAX_LOG_BYTES = 1024 * 1024


def _encode(rows, seed=0):
    payload = b'[1,' + json.dumps(rows, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    checksum = zlib.crc32(payload, seed)
    return payload + b',%d]' % checksum, checksum


def _decode(raw, seed=0):
    version, rows, checksum = json.loads(raw)
    if version != 1 or not isinstance(rows, dict) or not isinstance(checksum, int):
        raise ValueError('版本或格式错误')
    if checksum != zlib.crc32(memoryview(raw)[:raw.rfind(b',')], seed):
        raise ValueError('校验错误')
    return rows, checksum


def _identity(path):
    stat = os.stat(path)
    return stat.st_ino, stat.st_mtime_ns, stat.st_size


class UserTypeIndex:
    def __init__(self, cacheDir):
        self.path = os.path.join(cacheDir, 'userTypeIndex.json')
        self.logPath = self.path + '.log'
        self.lastFlush = time.monotonic()
        self._retryAfter = 0
        self._base = None
        self._log = None
        self._pending = {}
        self.rows = self._read()

    @property
    def dirty(self):
        return self._base is None or bool(self._pending)

    def _bind(self, checksum):
        # 主文件仍是 v1。增量校验串联主文件身份、内容和前序批次，换代后遗留的日志不能回放。
        self._base = _identity(self.path)
        self._checksum = zlib.crc32(str(self._base).encode(), checksum)

    def _read(self):
        try:
            with open(self.path, 'rb') as stream:
                rows, checksum = _decode(stream.read())
            self._bind(checksum)
        except FileNotFoundError:
            return {}
        except (OSError, ValueError, TypeError, RecursionError) as exc:
            lazyDataStore.warn(f'用户统计索引不可用，将重新构建：{type(exc).__name__}')
            return {}

        try:
            self._log = _identity(self.logPath)
            if self._log[2] > _MAX_LOG_BYTES:
                raise ValueError('增量日志过大')
            with open(self.logPath, 'rb') as stream:
                for line in stream:
                    if not line.endswith(b'\n'):
                        raise ValueError('增量记录不完整')
                    changes, self._checksum = _decode(line, self._checksum)
                    for key, row in changes.items():
                        if row is None:
                            rows.pop(key, None)
                        else:
                            rows[key] = row
        except FileNotFoundError:
            self._log = None
        except (OSError, ValueError, TypeError, RecursionError) as exc:
            # 保留已校验的前缀。启动扫描会补读差异，再整体提交，不能继续往坏尾之后追加。
            self._base = None
            lazyDataStore.warn(f'用户统计增量不可用，将重新合并：{type(exc).__name__}')
        return rows

    def matches(self, key, bot, stamp):
        row = self.rows.get(key)
        return row is not None and row[0] == bot and row[1] == stamp[0] and row[2] == stamp[1] and row[3] == stamp[2]

    def update(self, key, bot, stamp, record):
        # 要保留无 userType 的账号成员，账号导入需区分「没有此账号」和「有账号、无类型」。
        types = {name: entry.get('userType') if type(entry) is dict else None for name, entry in record.items()}
        self.rows[key] = [bot, *stamp, types]
        if self._base is not None:
            self._pending[key] = self.rows[key]

    def forget(self, key):
        if self.rows.pop(key, None) is not None and self._base is not None:
            self._pending[key] = None

    def _compact(self):
        payload, checksum = _encode(self.rows)
        lazyDataStore.atomicBytes(self.path, payload)
        self._bind(checksum)
        self._log = None
        try:
            os.unlink(self.logPath)
        except FileNotFoundError:
            pass
        except OSError as exc:
            lazyDataStore.warn(f'用户统计旧增量清理失败：{type(exc).__name__}')

    def _append(self):
        try:
            if _identity(self.path) != self._base or (self._log is not None and _identity(self.logPath) != self._log):
                return False
        except FileNotFoundError:
            return False
        payload, checksum = _encode(self._pending, self._checksum)
        size = self._log[2] if self._log is not None else 0
        if size + len(payload) + 1 > _MAX_LOG_BYTES:
            return False
        with open(self.logPath, 'ab' if size else 'wb') as stream:
            stream.write(payload + b'\n')
        self._log = _identity(self.logPath)
        if self._log[2] != size + len(payload) + 1:
            raise OSError('增量写入不完整')
        self._checksum = checksum
        return True

    def flush(self, force=False):
        # 调用方持 ioLock。force 只跳过刷新间隔，保存和备份也只提交本批最终状态。
        if not self.dirty or (not force and time.monotonic() < max(self.lastFlush + 60, self._retryAfter)):
            return
        try:
            if self._base is None or not self._append():
                self._compact()
        except (OSError, ValueError, TypeError, RecursionError) as exc:
            # 失败后退避，不能在磁盘不可写时每两秒序列化整库。显式保存仍可立即重试。
            self._base = None
            self._pending.clear()
            self._retryAfter = time.monotonic() + 60
            lazyDataStore.warn(f'用户统计索引写入失败，将稍后重试：{type(exc).__name__}')
        else:
            self._pending.clear()
            self.lastFlush = time.monotonic()


def countRecords(records, userType, botHash):
    return sum(
        1 for record in records for bot, entry in record.items()
        if (botHash is None or botHash == bot) and type(entry) is dict and entry.get('userType') == userType
    )


class UserStore(lazyDataStore.LazyStore):
    """冷记录用索引计数；热记录允许插件原地增删内层账号，统计时直接读取其当前内容。"""

    def __init__(self, keys, load, lock, index):
        self.index = index
        self._counts = Counter()
        for key in keys:
            self._count(key, 1)

        def promote(key):
            value = load(key)
            self._count(key, -1)
            return value

        super().__init__(keys, promote, lock)

    def _count(self, key, delta):
        row = self.index.rows.get(key)
        if row is not None:
            for bot, kind in row[4].items():
                if isinstance(kind, str):
                    self._counts[kind, bot] += delta
                    self._counts[kind, None] += delta

    def count(self, userType, botHash):
        return self._counts[userType, botHash] + countRecords(self._cache.values(), userType, botHash)

    def members(self, key):
        if key in self._cache:
            return self._cache[key]
        row = self.index.rows.get(key)
        return row[4] if row is not None else ()

    def __setitem__(self, key, value):
        with self._lock:
            if key in self and not self.isLoaded(key):
                self._count(key, -1)
            super().__setitem__(key, value)

    def __delitem__(self, key):
        with self._lock:
            if key in self and not self.isLoaded(key):
                self._count(key, -1)
            super().__delitem__(key)

    def clear(self):
        with self._lock:
            self._counts.clear()
            super().clear()

    def invalidate(self, key):
        with self._lock:
            if key not in self or self.isLoaded(key):
                self._count(key, 1)
            super().invalidate(key)

    def refreshCold(self, key, bot, stamp, record):
        # 监控和导入只更新冷记录的统计，不把它们永久转入业务缓存。
        with self._lock:
            if key in self and not self.isLoaded(key):
                self._count(key, -1)
            self.index.update(key, bot, stamp, record)
            self._count(key, 1)
            super().invalidate(key)
