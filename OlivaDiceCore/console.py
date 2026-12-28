# -*- encoding: utf-8 -*-
r"""
_______________________    _________________________________________
__  __ \__  /____  _/_ |  / /__    |__  __ \___  _/_  ____/__  ____/
_  / / /_  /  __  / __ | / /__  /| |_  / / /__  / _  /    __  __/
/ /_/ /_  /____/ /  __ |/ / _  ___ |  /_/ /__/ /  / /___  _  /___
\____/ /_____/___/  _____/  /_/  |_/_____/ /___/  \____/  /_____/

@File      :   console.py
@Author    :   lunzhiPenxil仑质
@Contact   :   lunzhipenxil@gmail.com
@License   :   AGPL
@Copyright :   (C) 2020-2026, OlivOS-Team
@Desc      :   None
"""

import datetime
import os
import re
import uuid
from copy import deepcopy

import OlivaDiceCore

from . import configCache, lazyDataStore

dictConsoleSwitchTemplate = {
    'default': {
        'globalEnable': 1,
        'userConfigCount': 100,
        'pulseInterval': 300,
        'autoAcceptGroupAdd': 1,
        'autoAcceptFriendAdd': 1,
        'recordBotJoinGroup': 1,
        'disableReplyPrivate': 0,
        'disablePrivate': 0,
        'messageFliterMode': 0,
        'messageSplitGate': 650,
        'messageSplitPageLimit': 10,
        'messageSplitDelay': 1000,
        'messageSplitAutoShowPage': 1,
        'messageSplitManualShowPage': 0,
        'largeRollLimit': 300,
        'multiRollDetail': 1,
        'checkTargetDetail': 1,
        'forceMarkdownReply': 0,
        'randomMode': 0,
        'drawRecommendMode': 1,
        'drawListMode': 2,
        'helpRecommendGate': 25,
        'censorMode': 1,
        'censorMatchMode': 1,
        'defaultShowDefault': 0,
        'defaultAutoSn': 0,
        'portEnable': 1,
        'portCodeTTL': 86400,
        'portSplitGate': 550,
        'portExportFileLimit': 10,
        'masterList': [],
        'noticeGroupList': [],
        'pulseUrlList': [],
    }
}

# 只给 unity 注册，单账号配置及命令不提供此启动项。
_globalSwitches = {'initLazyLoad': 1}
_integerSwitches = {key for key, value in dictConsoleSwitchTemplate['default'].items() if type(value) is int}
_integerSwitches.update(_globalSwitches)
_binarySwitches = {
    'globalEnable', 'autoAcceptGroupAdd', 'autoAcceptFriendAdd', 'recordBotJoinGroup',
    'disableReplyPrivate', 'disablePrivate', 'messageSplitAutoShowPage', 'messageSplitManualShowPage',
    'multiRollDetail', 'checkTargetDetail', 'forceMarkdownReply', 'randomMode', 'drawRecommendMode',
    'censorMode', 'censorMatchMode', 'defaultShowDefault', 'defaultAutoSn', 'portEnable', 'initLazyLoad',
}
# 旧版命令允许 0，例如每条消息刷盘。自动分页门限和引继码时效还允许负数表示关闭。
_nonnegativeSwitches = {
    'userConfigCount', 'pulseInterval', 'messageSplitPageLimit', 'portSplitGate', 'messageSplitDelay',
    'helpRecommendGate', 'largeRollLimit',
}

dictConsoleSwitch = {}

# 备份配置相关
dictBackupConfigTemplate = {
    'default': {
        'isBackup': 0,
        'startDate': '',  # 将在初始化时设置为当前日期
        'passDay': 1,
        'backupTime': '04:00:00',
        'maxBackupCount': 1,
    }
}

dictBackupConfig = {}

# 主从关系配置相关
dictAccountRelationConfigTemplate = {'default': {'relations': {}}}

dictAccountRelationConfig = {}


def _validateSwitch(values, bot):
    if bot != 'unity':
        values.pop('initLazyLoad', None)
    for key, value in values.items():
        if key in _integerSwitches and type(value) is not int:
            raise ValueError(f'{key} 必须为整数')
        if key in _binarySwitches and value not in (0, 1):
            raise ValueError(f'{key} 只能为 0 或 1')
        if key in ('messageFliterMode', 'drawListMode') and not 0 <= value <= 3:
            raise ValueError(f'{key} 超出模式范围')
        if key in _nonnegativeSwitches and value < 0:
            raise ValueError(f'{key} 不能为负数')
        if key in ('masterList', 'noticeGroupList', 'pulseUrlList'):
            if not isinstance(value, list):
                raise ValueError(f'{key} 必须为列表')
            for pair in value:
                if (
                    not isinstance(pair, list) or len(pair) != 2
                    or not isinstance(pair[1], str) or not pair[1].strip()
                    or not (isinstance(pair[0], str) and pair[0].strip()
                            or key != 'pulseUrlList' and type(pair[0]) is int)
                ):
                    raise ValueError(f'{key} 条目格式错误')
    return values


def getConsoleSwitchByHash(switchKey, botHash='unity'):
    values = dictConsoleSwitch.get(botHash)
    return values.get(switchKey) if values is not None else None


def setConsoleSwitchByHash(switchKey, switchValue, botHash='unity'):
    with lazyDataStore.ioLock:
        current = dictConsoleSwitch.get(botHash)
        if current is not None and switchKey in current:
            dictConsoleSwitch[botHash] = _validateSwitch({**current, switchKey: switchValue}, botHash)


def commitConsoleSwitch(botHash, switchKey, switchValue, expected=None):
    """一次提交一个账号。按旧值生成列表时传入读取的账号字典，避免并发覆盖。"""
    with lazyDataStore.ioLock:
        current = dictConsoleSwitch.get(botHash)
        if current is None or switchKey not in current:
            raise ValueError('配置项不存在')
        if expected is not None and current is not expected:
            raise ValueError('配置已变更，请刷新后重试')
        configCache.get('switch', botHash).save({**current, switchKey: switchValue})


def commitMaster(botHash, dataList, masterKey=None):
    with lazyDataStore.ioLock:
        # 消息入口的初筛和本次提交之间，其他账号也可能已经使用同一个认主码。
        if masterKey is not None and masterKey != OlivaDiceCore.data.bot_content['masterKey']:
            raise ValueError('认主码已失效')
        masters = getConsoleSwitchByHash('masterList', botHash)
        if masters is None:
            raise ValueError('未初始化骰主列表')
        commitConsoleSwitch(botHash, 'masterList', [*masters, dataList])
        if masterKey is not None:
            OlivaDiceCore.data.bot_content['masterKey'] = str(uuid.uuid4())


def initConsoleSwitch(botHash, templateName='default'):
    with lazyDataStore.ioLock:
        if templateName in dictConsoleSwitchTemplate:
            defaults = dictConsoleSwitchTemplate[templateName].copy()
            if botHash == 'unity':
                defaults.update(_globalSwitches)
            else:
                defaults.pop('initLazyLoad', None)
            configCache.register('switch', botHash, dictConsoleSwitch, defaults, _validateSwitch)


def initConsoleSwitchByBotDict(botDict):
    for botHash in botDict:
        initConsoleSwitch(botHash)
    initConsoleSwitch('unity')


def saveConsoleSwitch():
    with lazyDataStore.ioLock:
        for botHash in dictConsoleSwitch:
            configCache.get('switch', botHash).save()


def readConsoleSwitch():
    with lazyDataStore.ioLock:
        for botHash in dictConsoleSwitch:
            configCache.get('switch', botHash).refresh(immediate=True)


def setMasterListAppend(botHash, dataList):
    with lazyDataStore.ioLock:
        if botHash in dictConsoleSwitch:
            masters = dictConsoleSwitch[botHash].get('masterList', [])
            setConsoleSwitchByHash('masterList', [*masters, dataList], botHash)


def releaseDir(dir_path):
    os.makedirs(dir_path, exist_ok=True)


def _validateBackup(values, bot):
    if type(values['isBackup']) is not int or values['isBackup'] not in (0, 1):
        raise ValueError('isBackup 必须为 0 或 1')
    for key in ('passDay', 'maxBackupCount'):
        if type(values[key]) is not int or values[key] <= 0:
            raise ValueError(f'{key} 必须为正整数')
    for key, fmt in (('startDate', '%Y-%m-%d'), ('backupTime', '%H:%M:%S')):
        value = values[key]
        if not isinstance(value, str) or datetime.datetime.strptime(value, fmt).strftime(fmt) != value:
            raise ValueError(f'{key} 格式错误')
    return values


def getBackupConfigByKey(configKey):
    values = dictBackupConfig.get('unity')
    return values.get(configKey) if values is not None else None


def setBackupConfigByKey(configKey, configValue):
    with lazyDataStore.ioLock:
        current = dictBackupConfig.get('unity')
        if current is not None and configKey in current:
            dictBackupConfig['unity'] = _validateBackup({**current, configKey: configValue}, 'unity')


def initBackupConfig():
    with lazyDataStore.ioLock:
        defaults = dictBackupConfigTemplate['default'].copy()
        defaults['startDate'] = datetime.date.today().isoformat()
        configCache.register('backup', 'unity', dictBackupConfig, defaults, _validateBackup)


def saveBackupConfig():
    with lazyDataStore.ioLock:
        if 'unity' in dictBackupConfig:
            configCache.get('backup', 'unity').save()


def readBackupConfig():
    with lazyDataStore.ioLock:
        releaseDir(OlivaDiceCore.data.backupDirRoot)
        initBackupConfig()
        configCache.get('backup', 'unity').refresh(immediate=True)


def _validAccount(bot):
    # 主账号可能离线；允许不在当前进程的账号，但不能作为路径跳出数据目录。
    return isinstance(bot, str) and bot.lower() != 'unity' and re.fullmatch(r'[a-zA-Z0-9_-]+', bot)


def _validateRelations(values, bot):
    relations = values['relations']
    if not isinstance(relations, dict):
        raise ValueError('relations 必须为对象')
    if relations and all(isinstance(master, str) for master in relations.values()):
        # 旧格式为 从账号 -> 主账号；不混用两种表示，避免迁移时丢掉部分关系。
        converted = {}
        for slave, master in relations.items():
            converted.setdefault(master, []).append(slave)
        values['relations'] = relations = converted
    # 账号也用作目录名；不能用大小写变体绕过 Windows 上的同目录检查。
    accounts = set()
    for master in relations:
        if not _validAccount(master) or master.lower() in accounts:
            raise ValueError('主账号无效或重复')
        accounts.add(master.lower())
    for members in relations.values():
        if not isinstance(members, list):
            raise ValueError('从账号列表无效')
        for slave in members:
            if not _validAccount(slave) or slave.lower() in accounts:
                raise ValueError('存在非法从账号、重复归属或主从嵌套')
            accounts.add(slave.lower())
    return values


def initAccountRelationConfig():
    with lazyDataStore.ioLock:
        configCache.register(
            'accountRelation', 'unity', dictAccountRelationConfig,
            dictAccountRelationConfigTemplate['default'].copy(), _validateRelations,
        )


def saveAccountRelationConfig():
    with lazyDataStore.ioLock:
        if 'unity' in dictAccountRelationConfig:
            configCache.get('accountRelation', 'unity').save()


def readAccountRelationConfig():
    with lazyDataStore.ioLock:
        initAccountRelationConfig()
        configCache.get('accountRelation', 'unity').refresh(immediate=True)


def getMasterBotHash(slaveBotHash):
    """获取从账号对应的主账号Hash"""
    config = dictAccountRelationConfig.get('unity')
    if config:
        for masterHash, slaveList in config['relations'].items():
            if slaveBotHash in slaveList:
                return masterHash
    return None


def getMasterBotHashList(slaveBotHash):
    """获取从账号对应的主账号Hash列表"""
    result = getMasterBotHash(slaveBotHash)
    return [result] if result else []


def setAccountRelation(slaveBotHash, masterBotHash):
    """设置主从关系（将从账号添加到主账号的从账号列表）"""
    with lazyDataStore.ioLock:
        if 'unity' not in dictAccountRelationConfig:
            initAccountRelationConfig()
        current = dictAccountRelationConfig['unity']
        relations = current['relations'].copy()
        members = relations.get(masterBotHash, [])
        if slaveBotHash not in members:
            relations[masterBotHash] = [*members, slaveBotHash]
            dictAccountRelationConfig['unity'] = _validateRelations({**current, 'relations': relations}, 'unity')


def removeAccountRelation(slaveBotHash, masterBotHash=None):
    """删除主从关系"""
    with lazyDataStore.ioLock:
        if masterBotHash is None:
            masterBotHash = getMasterBotHash(slaveBotHash)
        current = dictAccountRelationConfig.get('unity')
        if current and masterBotHash in current['relations']:
            relations = current['relations'].copy()
            members = [member for member in relations[masterBotHash] if member != slaveBotHash]
            if members:
                relations[masterBotHash] = members
            else:
                del relations[masterBotHash]
            dictAccountRelationConfig['unity'] = {**current, 'relations': relations}


def getAllAccountRelations():
    """获取所有主从关系"""
    config = dictAccountRelationConfig.get('unity')
    return deepcopy(config['relations']) if config else {}
