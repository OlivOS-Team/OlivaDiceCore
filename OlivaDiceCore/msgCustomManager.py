# -*- encoding: utf-8 -*-
r"""
_______________________    _________________________________________
__  __ \__  /____  _/_ |  / /__    |__  __ \___  _/_  ____/__  ____/
_  / / /_  /  __  / __ | / /__  /| |_  / / /__  / _  /    __  __/
/ /_/ /_  /____/ /  __ |/ / _  ___ |  /_/ /__/ /  / /___  _  /___
\____/ /_____/___/  _____/  /_/  |_/_____/ /___/  \____/  /_____/

@File      :   msgCustomManager.py
@Author    :   lunzhiPenxil仑质
@Contact   :   lunzhipenxil@gmail.com
@License   :   AGPL
@Copyright :   (C) 2020-2026, OlivOS-Team
@Desc      :   None
"""

import OlivOS
import OlivaDiceCore

import os
import sys
import random

from . import lazyDataStore, resourceCache

_REPLY = 'customReply.json'
_defaults = {}
_runtime = {}


def getDictStrCustomDefault():
    # 已加载模块的 dictStrCustom 即为默认回复；后加载模块覆盖同名键
    result = {}
    try:
        for key, value in OlivaDiceCore.msgCustom.dictStrCustom.items():
            if isinstance(key, str) and isinstance(value, str):
                result[key] = value
    except Exception:
        pass
    for module in list(sys.modules.values()):
        try:
            values = getattr(getattr(module, 'msgCustom', None), 'dictStrCustom', None)
            if type(values) is not dict:
                continue
            for key, value in values.items():
                if isinstance(key, str) and isinstance(value, str):
                    result[key] = value
        except Exception:
            continue
    return result


def captureDefaults(bots):
    # 插件 init 只补缺；优先记住实际注入的值。被文件覆盖遮住的键从插件自身恢复。
    global _defaults
    _defaults = getDictStrCustomDefault()
    _defaults.update(OlivaDiceCore.msgCustom.dictStrCustom)
    custom = OlivaDiceCore.msgCustom
    for bot in bots:
        updates = custom.dictStrCustomUpdateDict.get(bot, {})
        effective = custom.dictStrCustomDict.get(bot, {})
        _runtime[bot] = {
            key: value for key, value in effective.items()
            if value != updates.get(key, _defaults.get(key))
        }


def _base(bot, defaults=None):
    if defaults is None:
        defaults = _defaults or getDictStrCustomDefault()
    if bot in _runtime and _runtime[bot]:
        return {**defaults, **_runtime[bot]}
    return defaults


def _publish(bot, updates, defaults):
    custom = OlivaDiceCore.msgCustom
    effective = defaults.copy()
    effective.update(updates)
    custom.dictStrCustomUpdateDict[bot] = updates
    custom.dictStrCustomDict[bot] = effective


def _pruned(updates, defaults):
    return {key: value for key, value in updates.items() if value != defaults.get(key)}


def pruneMsgCustomByBotHash(botHash, defaults=None):
    with resourceCache.ioLock:
        updates = OlivaDiceCore.msgCustom.dictStrCustomUpdateDict.get(botHash, {})
        defaults = _base(botHash, defaults)
        pruned = _pruned(updates, defaults) if isinstance(updates, dict) else {}
        if pruned == updates:
            return False
        _publish(botHash, pruned, defaults)
        return True


def pruneAndSaveMsgCustom():
    with resourceCache.ioLock:
        # 其他插件已完成注入，还要保留不在模块默认表中的运行时词条。
        bots = OlivaDiceCore.msgCustom.dictStrCustomUpdateDict
        captureDefaults(bots)
        saveMsgCustom(bots)


def _commit(bot, updates, defaults):
    data = _pruned(resourceCache.checkStrings(updates), defaults)
    resourceCache.saveConfig(bot, _REPLY, data)
    _publish(bot, data.copy(), defaults)


def getMsgCustomDefaults(botHash):
    """管理页的恢复基线：包含插件及账号运行时默认值，不含自定义回复。"""
    with resourceCache.ioLock:
        return {**(_defaults or getDictStrCustomDefault()), **_runtime.get(botHash, {})}


def commitMsgCustomByBotHash(botHash, updates):
    """提交指定账号完整的覆盖层，返回生效后的回复快照。"""
    with resourceCache.ioLock:
        _commit(botHash, updates, _base(botHash))
        return OlivaDiceCore.msgCustom.dictStrCustomDict[botHash].copy()


def reloadMsgCustomByBotHash(botHash):
    """只读重载。读取失败或文件丢失时保留当前回复并通知调用方。"""
    with resourceCache.ioLock:
        updates = resourceCache.readConfig(botHash, _REPLY, force=True, strict=True)
        if updates is None:
            raise ValueError('自定义回复文件不存在')
        defaults = _base(botHash)
        _publish(botHash, _pruned(updates, defaults), defaults)
        return OlivaDiceCore.msgCustom.dictStrCustomDict[botHash].copy()


def setRuntimeDefaultByBotHash(botHash, key, value):
    """更新账号运行时默认值（如心跳同步的 strBotName），不覆盖用户的自定义回复配置。"""
    if not isinstance(key, str) or not isinstance(value, str):
        return
    with resourceCache.ioLock:
        _runtime.setdefault(botHash, {})[key] = value
        custom = OlivaDiceCore.msgCustom
        updates = custom.dictStrCustomUpdateDict.get(botHash, {})
        if botHash in custom.dictStrCustomDict and key not in updates:
            custom.dictStrCustomDict[botHash][key] = value


def setMsgCustomByBotHash(botHash, key, value):
    with resourceCache.ioLock:
        updates = OlivaDiceCore.msgCustom.dictStrCustomUpdateDict.get(botHash, {}).copy()
        updates[key] = value
        _commit(botHash, updates, _base(botHash))


def initMsgCustom(bot_info_dict):
    global _defaults
    with resourceCache.ioLock:
        _runtime.clear()
        _defaults = OlivaDiceCore.msgCustom.dictStrCustom
        for bot in bot_info_dict:
            resourceCache.readConfig(bot, _REPLY, force=True)
            saved = resourceCache.savedConfig(bot, _REPLY) or {}
            _publish(bot, _pruned(saved, _defaults), _defaults)


def refreshReplies(bots, force=False, replace=False):
    for bot in bots:
        updates = resourceCache.readConfig(bot, _REPLY, force=force, strict=replace)
        if replace or updates is not None:
            defaults = _base(bot)
            _publish(bot, _pruned(updates or {}, defaults), defaults)


def saveMsgCustom(bot_info_dict):
    # 启停时仅持久化有变更的覆盖层；单个坏文件不得阻断其他账号或用户记录的刷盘。
    with resourceCache.ioLock:
        for bot in bot_info_dict:
            updates = OlivaDiceCore.msgCustom.dictStrCustomUpdateDict.get(bot, {})
            defaults = _base(bot)
            data = _pruned(updates, defaults)
            if updates == data and data == resourceCache.savedConfig(bot, _REPLY):
                continue
            try:
                _commit(bot, data, defaults)
            except (OSError, ValueError) as error:
                lazyDataStore.warn('账号[%s]自定义回复未保存: %s' % (bot, error))


def saveMsgCustomByBotHash(botHash, defaults=None):
    with resourceCache.ioLock:
        updates = OlivaDiceCore.msgCustom.dictStrCustomUpdateDict.get(botHash, {})
        defaults = _base(botHash, defaults)
        try:
            _commit(botHash, updates, defaults)
        except (OSError, ValueError):
            saved = resourceCache.savedConfig(botHash, _REPLY) or {}
            _publish(botHash, _pruned(saved, defaults), defaults)
            raise


def releaseDir(dir_path):
    if not os.path.exists(dir_path):
        os.makedirs(dir_path)


def formatReplySTR(data: str, valDict: dict, flagCross: bool = True, flagSplit: bool = True):
    res: str = data
    if flagSplit:
        res = random.choice(list(res.split('|')))
        res = res.replace('{DEVIDE}', '|')
        res = res.replace('{OR}', '|')
    if flagCross:
        res = OlivaDiceCore.crossHook.dictHookFunc['msgFormatHook'](res, valDict)
    res = formatReplySTRReplace(res, valDict)
    return res


def formatReplySTRConst(data: str, valDict: dict):
    res = data
    res = res.format(**valDict)
    return res


# 用状态机实现高宽容度的变量引用
# 替代Python内置Format
def formatReplySTRReplace(data: str, valDict: dict, flagPure: bool = False):
    raw = data
    res = ''
    reg_res = ''
    reg_key = ''
    flagType = 'str'
    for i in raw:
        if flagType == 'str':
            if i == '{':
                flagType = 'left'
            else:
                reg_res += i
                flagType = 'str'
        elif flagType == 'left':
            if i == '}':
                reg_key = ''
                flagType = 'right'
            else:
                reg_key = i
                flagType = 'key'
        elif flagType == 'key':
            if i == '}':
                flag_hit = False
                # 变量表替换（拒绝内部 v* 键及容器/对象，避免泄漏 vValDict / vPluginEvent）
                if (
                    not flag_hit
                    and reg_key in valDict
                    and not reg_key.startswith('v')
                    and isinstance(valDict[reg_key], (str, int, float))
                    and not isinstance(valDict[reg_key], bool)
                ):
                    reg_res += str(valDict[reg_key])
                    flag_hit = True
                # 牌堆抽取
                if not flag_hit and not flagPure:
                    tmp_bot_hash = 'unity'
                    plugin_event = None
                    if 'tBotHash' in valDict:
                        tmp_bot_hash = valDict['tBotHash']
                    if 'vValDict' in valDict and 'vPluginEvent' in valDict['vValDict']:
                        plugin_event = valDict['vValDict']['vPluginEvent']
                    reg_res_this = OlivaDiceCore.drawCard.draw(
                        key_str=reg_key, bot_hash=tmp_bot_hash, flag_need_give_back=True, plugin_event=plugin_event
                    )
                    if reg_res_this is not None:
                        reg_res += reg_res_this
                        flag_hit = True
                # 转义字符处理（如 {\f} -> 分页符）
                if not flag_hit:
                    reg_key_unescaped = processEscapeSequences(reg_key)
                    if reg_key_unescaped != reg_key:
                        # 如果发生了转义转换，直接输出转义后的字符
                        reg_res += reg_key_unescaped
                        flag_hit = True
                # 缺省确保原样返回
                if not flag_hit:
                    reg_res += '{%s}' % reg_key
                flagType = 'right'
            else:
                reg_key += i
                flagType = 'key'
        elif flagType == 'right':
            reg_key = ''
            if i == '{':
                flagType = 'left'
            else:
                reg_res += i
                flagType = 'str'
    if flagType == 'key':
        reg_res += '{%s' % reg_key
    res = reg_res
    return res


def processEscapeSequences(data: str):
    """
    处理字符串中的转义序列
    """
    res = data
    escape_map = {
        '\\n': '\n',
        '\\r': '\r',
        '\\t': '\t',
        '\\f': '\f',
        '\\b': '\b',
        '\\a': '\a',
        '\\v': '\v',
    }
    for escape_seq, actual_char in escape_map.items():
        res = res.replace(escape_seq, actual_char)
    return res


def dictTValueInit(plugin_event, dictTValue):
    res = dictTValue
    res['tBotHash'] = plugin_event.bot_info.hash
    if 'vValDict' not in dictTValue:
        dictTValue['vValDict'] = {}
    res['vValDict']['vPluginEvent'] = plugin_event
    return res


def loadAdapterType(botInfo: OlivOS.API.bot_info_T):
    res = 'Native'
    if type(botInfo) is OlivOS.API.bot_info_T:
        if 'platform' in botInfo.platform and 'sdk' in botInfo.platform and 'model' in botInfo.platform:
            if (
                botInfo.platform['platform'] in OlivaDiceCore.msgCustom.dictAdapterMapper
                and botInfo.platform['sdk'] in OlivaDiceCore.msgCustom.dictAdapterMapper[botInfo.platform['platform']]
                and botInfo.platform['model']
                in OlivaDiceCore.msgCustom.dictAdapterMapper[botInfo.platform['platform']][botInfo.platform['sdk']]
            ):
                res = OlivaDiceCore.msgCustom.dictAdapterMapper[botInfo.platform['platform']][botInfo.platform['sdk']][
                    botInfo.platform['model']
                ]
            else:
                res = botInfo.platform['platform'].upper()
    return res
