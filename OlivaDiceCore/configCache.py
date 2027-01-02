# -*- encoding: utf-8 -*-
r"""
_______________________    _________________________________________
__  __ \__  /____  _/_ |  / /__    |__  __ \___  _/_  ____/__  ____/
_  / / /_  /  __  / __ | / /__  /| |_  / / /__  / _  /    __  __/
/ /_/ /_  /____/ /  __ |/ / _  ___ |  /_/ /__/ /  / /___  _  /___
\____/ /_____/___/  _____/  /_/  |_/_____/ /___/  \____/  /_____/

@File      :   configCache.py
@Author    :   lunzhiPenxil仑质
@Contact   :   lunzhipenxil@gmail.com
@License   :   AGPL
@Copyright :   (C) 2020-2026, OlivOS-Team
@Desc      :   None
"""

# 控制配置以账号为单位发布；消息只读 console 的现有字典，轮询和提交共用 IO 锁。

import json
import math
import os
import time
from contextlib import contextmanager
from copy import deepcopy

import OlivaDiceCore

from . import lazyDataStore

_files = {}
_bots = None
_UNSEEN = object()
_RETRY = object()
_VERIFY_INTERVAL = 300


def _uniqueObject(pairs):
    # JSON 默认以最后一个同名键为准，权限或主从关系中不能接受这种歧义。
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError('存在重复的配置键')
    return obj


def _finiteNumber(value):
    number = float(value)
    if not math.isfinite(number):
        raise ValueError('配置值不是有限数')
    return number


class _ConfigFile:
    def __init__(self, name, bot, path, store, defaults, validate):
        self.name = name
        self.bot = bot
        self.path = path
        self.store = store
        self.validate = validate
        self.defaults = defaults
        # 旧插件可能直接修改嵌套列表，保存基线不能和公开字典共享可变对象。
        self.saved = deepcopy(defaults)
        self.raw = None
        self.stamp = _UNSEEN
        self.pending = _UNSEEN
        self.blocked = False
        self.bootstrap = False
        self.extended = False
        self.warning = None
        self.verifyAt = time.monotonic() + _VERIFY_INTERVAL
        if bot in store:
            store[bot] = {**deepcopy(defaults), **store[bot]}
        else:
            store[bot] = deepcopy(defaults)

    def extend(self, defaults):
        # 扩展插件沿用 init → read → save；补入模板不等于用户改动。
        self.defaults.update(defaults)
        current = self.store[self.bot]
        additions = {key: value for key, value in defaults.items() if key not in current}
        if additions:
            self.store[self.bot] = {**current, **deepcopy(additions)}
            if self.raw is not None and not self.blocked:
                self.extended = True
            for key, value in additions.items():
                self.saved.setdefault(key, deepcopy(value))

    def _warn(self, reason):
        if reason != self.warning:
            lazyDataStore.warn(f'配置 {self.path}：{reason}，保留当前值')
            self.warning = reason

    def _publish(self, values, raw, stamp):
        previous = self.saved
        self.saved = deepcopy(values)
        self.store[self.bot] = values
        self.raw = raw
        self.extended = False
        self.stamp = stamp
        self.pending = _UNSEEN
        self.warning = None
        self.blocked = False
        if (
            self.name == 'switch' and _bots is not None and self.bot in _bots
            and self.store is OlivaDiceCore.console.dictConsoleSwitch
            and previous.get('randomMode') != values.get('randomMode')
        ):
            OlivaDiceCore.onediceOverride.initOnedice(_bots)

    def refresh(self, *, immediate=False, force=False, now=None):
        first = self.stamp is _UNSEEN
        try:
            stamp = lazyDataStore.fileStamp(self.path)
            if not force and stamp == self.stamp:
                # 某些同步工具保留时间戳；低频核对小文件原文，同内容不解析。
                if now is None or now < self.verifyAt:
                    self.pending = _UNSEEN
                    return
                self.verifyAt = now + _VERIFY_INTERVAL
                immediate = True
            if not first and not immediate and self.pending != stamp:
                self.pending = stamp
                return
            if self.store[self.bot] != self.saved:
                self._warn('存在未保存修改，拒绝覆盖')
                return
            self.bootstrap = False
            if stamp is None:
                if not first and (self.raw is not None or self.blocked):
                    raise ValueError('文件已被删除')
                self.stamp = None
                self.bootstrap = first
                return
            raw = OlivaDiceCore.dataLoadCache.readFileBytes(self.path)
            if raw is None or lazyDataStore.fileStamp(self.path) != stamp:
                self._warn('读取时文件发生变化')
                self.pending = _UNSEEN
                self.stamp = _RETRY
                return
            if raw == self.raw:
                self.stamp = stamp
                self.pending = _UNSEEN
                self.blocked = False
                self.warning = None
                return
            record = json.loads(
                raw.decode('utf-8-sig'),
                object_pairs_hook=_uniqueObject,
                parse_float=_finiteNumber,
                parse_constant=_finiteNumber,
            )
            if not isinstance(record, dict):
                raise ValueError('根节点必须为对象')
            values = self.validate({**deepcopy(self.defaults), **record}, self.bot)
            # 仅首次初始化允许补全旧版缺项。运行中删键只恢复默认，不触发写盘。
            self.bootstrap = first and values != record
            self._publish(values, raw, stamp)
        except OSError as exc:
            # 临时占用等 IO 错误下一轮重试，不把读失败当成文件不存在。
            self.stamp = _RETRY
            self.bootstrap = False
            self._warn(f'读取失败 ({type(exc).__name__})')
        except (ValueError, RecursionError) as exc:
            self.stamp = stamp
            self.pending = _UNSEEN
            self.bootstrap = False
            self.blocked = True
            self._warn(f'配置无效 ({exc})')

    def save(self, candidate=None):
        """调用方持有 ioLock。兼容先改公开字典再保存的插件，失败时恢复上次发布的值。"""
        current = self.store[self.bot]
        legacy = candidate is None
        if legacy:
            candidate = current
        elif current != self.saved:
            raise ValueError('配置还有未保存的修改，请刷新后重试')
        automatic = legacy and current == self.saved
        try:
            # 旧接口允许 init 后直接 save，但未经读取的现有文件不能覆盖。
            if self.stamp is _UNSEEN and lazyDataStore.fileStamp(self.path) is None:
                self.stamp = None
                self.bootstrap = True
            if self.extended and _bots is not None and not self.blocked:
                self.bootstrap = True
            if automatic and not self.bootstrap:
                # True 和 1 在 Python 中相等；旧插件的原地赋值仍须经过类型校验。
                self.validate(current, self.bot)
                return
            values = self.validate(deepcopy({**self.defaults, **candidate}), self.bot)
            # 除了状态戳，提交前还核对原文，防止同大小且时间戳未改变的编辑被覆盖。
            if (
                self.blocked or lazyDataStore.fileStamp(self.path) != self.stamp
                or OlivaDiceCore.dataLoadCache.readFileBytes(self.path) != self.raw
            ):
                self.bootstrap = False
                if not self.blocked:
                    self.stamp = _RETRY
                if automatic:
                    self._warn('初始化期间文件已变更，跳过补全')
                    return
                raise ValueError(f'{self.path} 已变更或无效，请刷新后重试')
            if not self.bootstrap and values == self.saved:
                if legacy:
                    self.store[self.bot] = deepcopy(self.saved)
                return
            raw = json.dumps(values, ensure_ascii=False, indent=4, allow_nan=False).encode('utf-8')
            lazyDataStore.atomicBytes(self.path, raw)
        except (OSError, ValueError, TypeError, RecursionError) as exc:
            if automatic and isinstance(exc, OSError):
                self.bootstrap = self.extended = False
                self._warn(f'初始化补全失败 ({type(exc).__name__})')
                return
            if legacy:
                self.store[self.bot] = deepcopy(self.saved)
            raise
        self.bootstrap = False
        try:
            stamp = lazyDataStore.fileStamp(self.path)
        except OSError:
            # 原子替换已经成功；下一轮重新建立基线，不能回滚成旧内存值。
            stamp = _RETRY
        self._publish(values, raw, stamp)


def register(name, bot, store, defaults, validate):
    key = name, bot
    path = os.path.join(OlivaDiceCore.data.dataDirRoot, bot, 'console', name + '.json')
    entry = _files.get(key)
    if entry is None or entry.path != path or entry.store is not store or bot not in store:
        entry = _files[key] = _ConfigFile(name, bot, path, store, defaults, validate)
    else:
        entry.extend(defaults)
    return entry


def get(name, bot):
    entry = _files.get((name, bot))
    if entry is None:
        # 部分旧插件会直接添加离线账号，再调用公开的读写接口。
        console = OlivaDiceCore.console
        if name == 'switch':
            console.initConsoleSwitch(bot)
        elif name == 'backup':
            console.initBackupConfig()
        else:
            console.initAccountRelationConfig()
        entry = _files[name, bot]
    return entry


@contextmanager
def replaceAccount(bot):
    """Master 已替换账号目录。新目录没有 switch 时必须撤销旧权限，不能按日常误删处理。"""
    with lazyDataStore.ioLock:
        key = 'switch', bot
        store = OlivaDiceCore.console.dictConsoleSwitch
        oldEntry = _files.get(key)
        oldValues = store.get(bot)
        committed = False
        try:
            entry = get(*key)
            if store[bot] != entry.saved:
                raise ValueError('目标账号开关存在未保存的修改')
            # 独立构建候选，验证前不让读取线程看到默认值或部分新配置。
            candidate = _ConfigFile('switch', bot, entry.path, {}, entry.defaults.copy(), entry.validate)
            candidate.refresh(immediate=True)
            if candidate.blocked or candidate.stamp is _RETRY:
                raise ValueError('导入账号的 switch.json 无效或不可读')
            # 事务内重入轮询也只读写私有候选。权限检查不拿 IO 锁，必须等资源、卡和用户均提交后才发布。
            _files[key] = candidate
            yield
            values = candidate.store[bot]
            candidate.bootstrap = False
            candidate.store = store
            store[bot] = values
            if _bots is not None and bot in _bots and entry.saved.get('randomMode') != values.get('randomMode'):
                OlivaDiceCore.onediceOverride.initOnedice(_bots)
            committed = True
        finally:
            if not committed:
                if oldEntry is None:
                    _files.pop(key, None)
                else:
                    _files[key] = oldEntry
                if oldValues is None:
                    store.pop(bot, None)
                else:
                    store[bot] = oldValues


def start(bot_info_dict):
    global _bots
    with lazyDataStore.ioLock:
        _bots = bot_info_dict
        console = OlivaDiceCore.console
        console.initConsoleSwitchByBotDict(bot_info_dict)
        console.initBackupConfig()
        console.initAccountRelationConfig()
        for entry in _files.values():
            entry.refresh(immediate=True)
            # 所有插件 init 完成后才统一补写新增模板项，不随插件数重复写同一个文件。
            if entry.extended and entry.store[entry.bot] == entry.saved:
                entry.save()
        OlivaDiceCore.onediceOverride.initOnedice(_bots)


def poll(force=False):
    with lazyDataStore.ioLock:
        now = time.monotonic()
        for entry in _files.values():
            entry.refresh(immediate=force, force=force, now=now)
