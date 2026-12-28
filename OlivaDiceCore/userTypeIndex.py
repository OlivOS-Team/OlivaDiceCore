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


class UserTypeIndex:
    def __init__(self, cacheDir):
        self.path = os.path.join(cacheDir, 'userTypeIndex.json')
        self.dirty = False
        self.lastFlush = time.monotonic()
        self.rows = self._read()

    def _read(self):
        try:
            with open(self.path, 'rb') as stream:
                raw = stream.read()
            # 对紧凑 JSON 前缀做校验，避免内容受损后仍是合法 JSON，造成无声的计数偏差。
            version, rows, checksum = json.loads(raw)
            if version != 1 or not isinstance(rows, dict) or checksum != zlib.crc32(memoryview(raw)[:raw.rfind(b',')]):
                raise ValueError('版本或校验错误')
            return rows
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError, RecursionError) as exc:
            lazyDataStore.warn(f'用户统计索引不可用，将重新构建：{type(exc).__name__}')
        self.dirty = True
        return {}

    def matches(self, key, bot, stamp):
        row = self.rows.get(key)
        return row is not None and row[0] == bot and row[1] == stamp[0] and row[2] == stamp[1] and row[3] == stamp[2]

    def update(self, key, bot, stamp, record):
        # 要保留无 userType 的账号成员，账号导入需区分「没有此账号」和「有账号、无类型」。
        types = {name: entry.get('userType') if type(entry) is dict else None for name, entry in record.items()}
        self.rows[key] = [bot, *stamp, types]
        self.dirty = True

    def forget(self, key):
        if self.rows.pop(key, None) is not None:
            self.dirty = True

    def flush(self, force=False):
        # 只有已提交的文件进入索引。批量合并刷新；万一退出前未写，启动时按文件状态补读差异。
        if not self.dirty or (not force and time.monotonic() - self.lastFlush < 60):
            return
        self.lastFlush = time.monotonic()
        try:
            payload = b'[1,' + json.dumps(self.rows, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
            lazyDataStore.atomicBytes(self.path, payload + b',%d]' % zlib.crc32(payload))
        except (OSError, ValueError) as exc:
            lazyDataStore.warn(f'用户统计索引写入失败，将稍后重试：{type(exc).__name__}')
        else:
            self.dirty = False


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
        if key in self:
            self._count(key, -1)
        self.index.update(key, bot, stamp, record)
        self._count(key, 1)
        super().invalidate(key)
