# -*- encoding: utf-8 -*-
r"""
_______________________    _________________________________________
__  __ \__  /____  _/_ |  / /__    |__  __ \___  _/_  ____/__  ____/
_  / / /_  /  __  / __ | / /__  /| |_  / / /__  / _  /    __  __/
/ /_/ /_  /____/ /  __ |/ / _  ___ |  /_/ /__/ /  / /___  _  /___
\____/ /_____/___/  _____/  /_/  |_/_____/ /___/  \____/  /_____/

@File      :   resourceCache.py
@Author    :   lunzhiPenxil仑质
@Contact   :   lunzhipenxil@gmail.com
@License   :   AGPL
@Copyright :   (C) 2020-2026, OlivOS-Team
@Desc      :   None
"""

# Core 资源缓存。初始化和热更新共享来源；磁盘操作使用统一的写锁，消息只读已发布的字典。

import copy
import json
import os
from contextlib import contextmanager

import OlivaDiceCore

from . import lazyDataStore

ioLock = lazyDataStore.ioLock
_bots = {}
_folders = {}
_configs = {}
_errors = {}
_pending = {}
_MISSING = object()
_DELETED_WARNING = '文件已移除，保留上次有效配置'


def _warn(path, error):
    text = str(error)
    if _errors.get(path) != text:
        lazyDataStore.warn('资源[%s]未更新: %s' % (path, text))
        _errors[path] = text


def readJson(path):
    raw = OlivaDiceCore.dataLoadCache.readFileBytes(path)
    if raw is None:
        raise FileNotFoundError(path)
    data = json.loads(raw.decode('utf-8-sig'))
    if not isinstance(data, dict):
        raise ValueError('需要 JSON 对象')
    return data


def checkStrings(data):
    if not isinstance(data, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in data.items()):
        raise ValueError('词条名称和内容必须是字符串')
    return data


class _Source:
    # stamp 是最近一次检查的版本；坏版本记下来避免每轮反复解析，data 仍指向上次有效内容。
    def __init__(self):
        self.stamp = None
        self.data = None

    def load(self, path, stamp, parse, force):
        if not force and stamp == self.stamp:
            return False
        try:
            candidate = parse(path)
            if lazyDataStore.fileStamp(path) != stamp:
                _warn(path, '读取期间文件发生变化')
                return False
        except OSError as error:
            _warn(path, error)
            return False
        except (ValueError, RecursionError) as error:
            _warn(path, error)
            self.stamp = stamp
            return False
        self.stamp = stamp
        self.data = candidate
        _errors.pop(path, None)
        return True


def _config(bot, name):
    path = os.path.join(OlivaDiceCore.data.dataDirRoot, bot, 'console', name)
    if path not in _configs:
        _configs[path] = _Source()
    return path, _configs[path]


def readConfig(bot, name, validate=checkStrings, force=False, strict=False, hasLocalChanges=None):
    """只返回有变更的合法覆盖层；整个配置消失时不撤销已生效的内容。"""
    path, source = _config(bot, name)
    try:
        stamp = lazyDataStore.fileStamp(path)
        if not force and source.stamp == stamp:
            _pending.pop(path, None)
            return None
        if not force and stamp != source.stamp and _pending.get(path, _MISSING) != stamp:
            _pending[path] = stamp
            return None
        # 旧接口允许先修改内存再单独保存。只有磁盘版本变化或强制刷新时才核对内容。
        if hasLocalChanges is not None and hasLocalChanges(bot):
            if stamp != source.stamp:
                _warn(path, '存在未保存的内存修改，拒绝覆盖，请确认后手动重新加载')
            return None
        _pending.pop(path, None)
        if stamp is None:
            if source.stamp is not None:
                _warn(path, _DELETED_WARNING)
                source.stamp = None
        elif source.load(path, stamp, lambda filename: validate(readJson(filename)), force):
            return source.data
    except OSError as error:
        _warn(path, error)
    if strict and path in _errors:
        raise ValueError('读取 %s 失败: %s' % (name, _errors[path]))
    return None


def savedConfig(bot, name):
    return _config(bot, name)[1].data


def saveConfig(bot, name, data, validate=checkStrings):
    # 管理面板可能已直接写入相同内容，此时只前移基线。其他过期写入一律拒绝。
    path, source = _config(bot, name)
    stamp = lazyDataStore.fileStamp(path)
    deleted_only = stamp is None and source.stamp is None and _errors.get(path) == _DELETED_WARNING
    if stamp != source.stamp or (path in _errors and not deleted_only):
        if stamp is None or validate(readJson(path)) != data or lazyDataStore.fileStamp(path) != stamp:
            raise ValueError('%s 已被外部修改，请刷新后重试' % name)
    elif not deleted_only and data == source.data:
        return
    else:
        if stamp is not None and validate(readJson(path)) != source.data:
            raise ValueError('%s 已被外部修改，请刷新后重试' % name)
        lazyDataStore.atomicWrite(path, data)
        try:
            stamp = lazyDataStore.fileStamp(path)
        except OSError:
            # 替换已成功，下轮重新核对基线。
            stamp = _MISSING
    _pending.pop(path, None)
    source.stamp = stamp
    source.data = copy.deepcopy(data)
    _errors.pop(path, None)


def _directory(bot, kind):
    base = os.path.join(OlivaDiceCore.data.dataDirRoot, bot)
    return os.path.join(base, kind) if kind == 'censor' else os.path.join(base, 'extend', kind)


def scan(bot, kind, parse, force=False, create=False, strict=False):
    """逐文件复用解析结果，遵循原目录枚举顺序。目录不可读不等同于资源全部删除。"""
    directory = _directory(bot, kind)
    old = _folders.get(directory, {})
    entries = {}
    try:
        if create:
            os.makedirs(directory, exist_ok=True)
        with os.scandir(directory) as iterator:
            for entry in iterator:
                if entry.name.endswith('.tmp') or entry.name.startswith('~$') or not entry.is_file():
                    continue
                stat = entry.stat()
                entries[entry.name] = (stat.st_mtime_ns, stat.st_size, stat.st_ctime_ns)
    except FileNotFoundError as error:
        if error.filename != directory:
            if strict:
                raise ValueError('读取资源目录时文件发生变化') from error
            return False
    except OSError as error:
        _warn(directory, error)
        if strict:
            raise ValueError('读取资源目录失败: %s' % error) from error
        return False
    _errors.pop(directory, None)
    # 一次目录写入可能涉及多份文件，新增、删除、顺序及版本一起稳定后才重组。
    if not force:
        if len(entries) == len(old) and all(
            name == previous and stamp == old[previous].stamp
            for (name, stamp), previous in zip(entries.items(), old)
        ):
            _pending.pop(directory, None)
            return False
        if _pending.get(directory) != entries:
            _pending[directory] = entries
            return False
    _pending.pop(directory, None)
    changed = False
    current = {}
    for name, stamp in entries.items():
        source = old.get(name)
        if source is None or force or source.stamp != stamp:
            path = os.path.join(directory, name)
            # 显式重读如果中途失败，不可让前面几个文件的新版本号泄漏到旧快照。
            if source is None or strict:
                source = _Source()
            if source.load(path, stamp, parse, force):
                changed = True
            elif strict:
                raise ValueError('读取资源失败: %s' % _errors[path])
        current[name] = source
    for name in old.keys() - current.keys():
        _errors.pop(os.path.join(directory, name), None)
        if old[name].data is not None:
            changed = True
    if not changed and len(old) == len(current) and any(a != b for a, b in zip(old, current)):
        changed = True
    _folders[directory] = current
    return changed


def checkLoaded(bot, kind, filename):
    """管理页校验刚上传的来源，不能把保留的上一个可用版本误判为导入成功。"""
    with ioLock:
        directory = _directory(bot, kind)
        source = _folders.get(directory, {}).get(filename)
        path = os.path.join(directory, filename)
        if source is None or source.data is None or directory in _errors or path in _errors:
            raise ValueError('资源[%s]未加载成功' % filename)
        try:
            stamp = lazyDataStore.fileStamp(path)
        except OSError as error:
            raise ValueError('无法确认资源[%s]状态' % filename) from error
        if stamp != source.stamp:
            raise ValueError('资源[%s]已变更，请刷新后重试' % filename)


def contents(bot, kind):
    for name, source in _folders.get(_directory(bot, kind), {}).items():
        if source.data is not None:
            yield name, source.data


def targets(bots):
    # 离线主账号也可能是在线从账号实际读取的来源。
    result = dict.fromkeys(bots)
    for bot in bots:
        result[OlivaDiceCore.userConfig.getRedirectedBotHash(bot)] = None
    return result


def _readTemplate(path):
    data = readJson(path)
    model = OlivaDiceCore.pcCardData.dictPcCardTemplateModel
    for name, patch in data.items():
        if not isinstance(patch, dict):
            raise ValueError('模板 %s 应为对象' % name)
        for key, value in patch.items():
            if key in model and not isinstance(value, type(model[key])):
                raise ValueError('模板 %s 的 %s 格式不正确' % (name, key))
        for field in ('synonyms', 'skill'):
            for names in patch.get(field, {}).values():
                if not isinstance(names, list) or not all(isinstance(item, str) for item in names):
                    raise ValueError('模板 %s 的 %s 条目应为字符串列表' % (name, field))
        for rule in patch.get('checkRules', {}).values():
            if not isinstance(rule, dict) or not isinstance(rule.get('checkList', []), list):
                raise ValueError('模板 %s 的检定规则格式不正确' % name)
    return data


def normalizeTemplates(templates):
    for template in templates.values():
        if 'synonyms' in template:
            template['synonyms'] = {
                key.upper(): list(dict.fromkeys([key.upper()] + [alias.upper() for alias in aliases]))
                for key, aliases in template['synonyms'].items()
            }


def _templates(force=False, init=False):
    if not scan('unity', 'template', _readTemplate, force, create=init) and not init:
        return
    data = OlivaDiceCore.pcCardData
    templates = copy.deepcopy(data.dictPcCardTemplateDefaultTemp)
    for _, patches in contents('unity', 'template'):
        for name, patch in patches.items():
            if name not in templates:
                templates[name] = copy.deepcopy(data.dictPcCardTemplateModel)
            templates[name].update(copy.deepcopy(patch))
    if not init:
        normalizeTemplates(templates)
    data.dictPcCardTemplateDefault = templates
    if not init:
        OlivaDiceCore.pcCard.dictPcCardTemplateDefault['unity'] = templates.copy()


def initTemplates():
    # 旧入口分成加载、规范化两步。
    with ioLock:
        _templates(force=True, init=True)


@contextmanager
def replaceAccount(bot):
    """账号导入是整组替换，不沿用已删除的配置；事务失败恢复旧引用和所有来源基线。"""
    with ioLock:
        core = OlivaDiceCore
        affected = {bot}
        affected.update(key for key in _bots if core.userConfig.getRedirectedBotHash(key) == bot)
        values = []
        for table in (
            core.msgCustom.dictStrCustomDict, core.msgCustom.dictStrCustomUpdateDict,
            core.drawCardData.dictDeck, core.drawCardData.dictDeckIndex,
            core.helpDocData.dictHelpDocDefault, core.censorAPI.gCensorConfigList,
            core.censorAPI.gCensorList, core.censorAPI.gCensorDFA,
        ):
            values.append((table, bot, table.get(bot, _MISSING)))
        for table in (core.helpDocData.dictHelpDoc, core.helpDoc._routes, core.helpDoc._linked):
            for key in affected:
                values.append((table, key, table.get(key, _MISSING)))
        prefix = os.path.join(core.data.dataDirRoot, bot, '')
        sources = []
        for cache in (_configs, _folders, _pending, _errors):
            saved = {path: value for path, value in cache.items() if path.startswith(prefix)}
            for path in saved:
                del cache[path]
            sources.append((cache, saved))
        try:
            core.msgCustomManager.refreshReplies((bot,), force=True, replace=True)
            core.drawCard.refreshDecks((bot,), force=True, replace=True)
            core.helpDoc.refreshHelp((bot,), (), force=True, replace=True)
            core.helpDoc.rebuildHelp(affected - {bot})
            core.censorAPI.refreshCensor((bot,), force=True, replace=True)
            yield
        except BaseException:
            for table, key, value in values:
                if value is _MISSING:
                    table.pop(key, None)
                else:
                    table[key] = value
            for cache, saved in sources:
                for path in tuple(cache):
                    if path.startswith(prefix):
                        del cache[path]
                cache.update(saved)
            raise


def start(bot_info_dict):
    global _bots
    with ioLock:
        _bots = bot_info_dict
        OlivaDiceCore.msgCustomManager.captureDefaults(_bots)
        OlivaDiceCore.helpDoc.captureDefaults(_bots)


def poll(force=False):
    with ioLock:
        accounts = targets(_bots)
        OlivaDiceCore.msgCustomManager.refreshReplies(_bots, force)
        decks = OlivaDiceCore.drawCard.refreshDecks(accounts, force)
        OlivaDiceCore.helpDoc.refreshHelp(accounts, decks, force)
        OlivaDiceCore.censorAPI.refreshCensor(_bots, force)
        _templates(force)
