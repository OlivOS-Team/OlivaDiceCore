# -*- encoding: utf-8 -*-
r"""
_______________________    _________________________________________
__  __ \__  /____  _/_ |  / /__    |__  __ \___  _/_  ____/__  ____/
_  / / /_  /  __  / __ | / /__  /| |_  / / /__  / _  /    __  __/
/ /_/ /_  /____/ /  __ |/ / _  ___ |  /_/ /__/ /  / /___  _  /___
\____/ /_____/___/  _____/  /_/  |_/_____/ /___/  \____/  /_____/

@File      :   userConfig.py
@Author    :   lunzhiPenxil仑质
@Contact   :   lunzhipenxil@gmail.com
@License   :   AGPL
@Copyright :   (C) 2020-2021, OlivOS-Team
@Desc      :   None
"""

import copy
import hashlib
import json
import os
import threading
import time
import zlib

import OlivaDiceCore
from . import dataWatch, userTypeIndex
from . import lazyDataStore as storage

dictUserConfigData = {}
listUserConfigDataUpdate = []

gMsgCount = 0

gMsgCountLock = threading.Lock()
gUserConfigLock = threading.RLock()

dictUserConfigDefault = {'userId': None, 'lastHit': None}

dictUserConfigNoteDefault = {
    'groupEnable': True,
    'hostEnable': True,
    'hostLocalEnable': True,
    'groupWithHostEnable': False,
    'groupTemplate': None,
    'groupTemplateRule': None,
    'groupRavRule': None,
    'groupMainDice': None,
    'groupMainDiceDRight': None,
    'groupMainDiceDLeft': None,
    'groupObList': None,
    'groupInitList': None,
    'groupInitParaList': None,
    'groupInitUserList': None,
    'groupInitCurrentPlayer': None,
    'groupInitRound': 1,
    'userObList': None,
    'welcomeMsg': None,
    'RDRecord': None,
    'RDRecordInt': 0,
    'RDRecordRaw': '',
    'RDRecordSkillInt': None,
    'userName': '用户',
    'trustLevel': 0,
    'trustRank': 1000,
    'autoSnEnabled': False,
    'showDefault': False,
    'teamConfig': {},
    'activeTeam': None,
    'mythicHardeningEnable': False,
}

dictUserConfigNoteMapping = {
    'groupEnable': [None, '群禁用'],
    'hostEnable': [None, '子频道默认禁用'],
    'hostLocalEnable': [None, '频道禁用'],
    'groupWithHostEnable': ['子频道特例启用', None],
}

dictUserConfigNoteType = {
    'user': [],
    'group': ['groupEnable', 'groupWithHostEnable'],
    'host': ['hostEnable', 'hostLocalEnable'],
}

# 重定向黑名单：这些数据必须保持独立性，不应被重定向
dictRedirectBlacklist = {
    'groupEnable',  # 这个是控制群开关
    'hostEnable',
    'hostLocalEnable',
    'groupWithHostEnable',
    'lastHit',  # 这个主要是控制群hit，用于group_clear
    # 这个注释掉是因为已经在log on里面处理了，这里就不处理，否则会在og on之后无法log off
    # 'logEnable' # 这里是让log on的时候不走从账号，从而使得不会重复记录
}


def getRedirectedBotHash(botHash, dataKey=None, forceNoRedirect=False):
    """
    获取重定向后的botHash
    如果当前botHash是从账号，且dataKey不在黑名单中，返回主账号的botHash
    否则返回原botHash
    """
    # 强制不重定向
    if forceNoRedirect:
        return botHash
    if dataKey and dataKey in dictRedirectBlacklist:
        return botHash
    masterBotHashList = OlivaDiceCore.console.getMasterBotHashList(botHash)
    if masterBotHashList and len(masterBotHashList) > 0:
        return masterBotHashList[0]
    return botHash


def _markDirty(key):
    if key not in listUserConfigDataUpdate:
        listUserConfigDataUpdate.append(key)


def _editEntry(userId, userType, platform, botHash):
    key = getUserHash(userId, userType, platform)
    if key not in dictUserConfigData:
        dictUserConfigData[key] = {}
    record = dictUserConfigData[key]
    if botHash not in record:
        record[botHash] = {}
    entry = record[botHash]
    if not isinstance(entry, dict) or ('configNote' in entry and not isinstance(entry['configNote'], dict)):
        raise ValueError(f'用户记录格式错误：{botHash}/{key}')
    entry.update(userId=userId, userType=userType, platform=platform)
    _markDirty(key)
    return entry


def setUserConfigByKey(userId, userType, platform, userConfigKey, userConfigValue, botHash, forceNoRedirect=False):
    if userConfigKey not in dictUserConfigNoteDefault:
        return
    redirected = getRedirectedBotHash(botHash, userConfigKey, forceNoRedirect)
    with gUserConfigLock:
        entry = _editEntry(userId, userType, platform, redirected)
        entry.setdefault('lastHit', dictUserConfigDefault['lastHit'])
        if 'configNote' not in entry:
            entry['configNote'] = {}
        entry['configNote'][userConfigKey] = userConfigValue


dictConfigKeyToConsoleSwitchMapping = {'showDefault': 'defaultShowDefault', 'autoSnEnabled': 'defaultAutoSn'}


def getDefaultValueByConfigKey(userConfigKey):
    """
    获取配置项的默认值，优先从全局开关中读取
    """
    if userConfigKey in dictConfigKeyToConsoleSwitchMapping:
        consoleSwitchKey = dictConfigKeyToConsoleSwitchMapping[userConfigKey]
        consoleSwitchValue = OlivaDiceCore.console.getConsoleSwitchByHash(consoleSwitchKey, 'unity')
        if consoleSwitchValue is not None:
            return consoleSwitchValue == 1
    value = dictUserConfigNoteDefault.get(userConfigKey, False)
    return copy.deepcopy(value) if isinstance(value, (list, dict)) else value


def getUserConfigByKey(userId, userType, platform, userConfigKey, botHash, default=None, forceNoRedirect=False):
    key = getUserHash(userId, userType, platform)
    return _getNote(key, userConfigKey, botHash, forceNoRedirect, default)


def getUserConfigByKeyWithHash(userHash, userConfigKey, botHash, forceNoRedirect=False):
    return _getNote(userHash, userConfigKey, botHash, forceNoRedirect, None)


def _getNote(userHash, userConfigKey, botHash, forceNoRedirect, default):
    redirected = getRedirectedBotHash(botHash, userConfigKey, forceNoRedirect)
    with gUserConfigLock:
        record = dictUserConfigData.get(userHash)
        entry = record.get(redirected) if record else None
        note = entry.get('configNote') if isinstance(entry, dict) else None
        if isinstance(note, dict) and userConfigKey in note:
            return note[userConfigKey]
    return getDefaultValueByConfigKey(userConfigKey) if default is None else default


def getUserDataByKeyWithHash(userHash, userDataKey, botHash):
    redirected = getRedirectedBotHash(botHash, userDataKey)
    with gUserConfigLock:
        record = dictUserConfigData.get(userHash)
        entry = record.get(redirected) if record else None
        default = dictUserConfigDefault.get(userDataKey)
        return entry.get(userDataKey, default) if isinstance(entry, dict) else default


# basic
def setMsgCount():
    global gMsgCount
    with gMsgCountLock:
        gMsgCount -= 1


def releaseUnityMsgCount(data, botHash, flagForceWrite=False):
    global gMsgCount
    with gMsgCountLock:
        due = gMsgCount <= 0
        if due:
            gMsgCount = OlivaDiceCore.console.getConsoleSwitchByHash('userConfigCount')
    with gUserConfigLock:
        for userId, userType, platform in data:
            key = getUserHash(userId, userType, platform)
            # 原文件损坏处于隔离态的用户不记 lastHit，避免用空壳把管理员修复后的磁盘文件覆盖掉。
            if key in _files.corrupt:
                continue
            # lastHit 始终写实际收到消息的账号，不参与主从重定向。
            _editEntry(userId, userType, platform, botHash)['lastHit'] = int(time.time())
    if due or flagForceWrite:
        with storage.ioLock:
            try:
                _writePending(dictUserConfigData, listUserConfigDataUpdate, raiseErrors=flagForceWrite)
            finally:
                if flagForceWrite:
                    flushUserIndex()
                else:
                    pollUserChanges()


def jsonDataLoadSafe(data_f, dataType, dataName):
    tmp_userConfigData = {}
    try:
        tmp_userConfigData = json.loads(data_f.read())
    except Exception as e:
        tmp_log_str = OlivaDiceCore.msgCustomManager.formatReplySTRConst(
            OlivaDiceCore.msgCustom.dictStrConst['strInitDataError'],
            {'tInitDataType': dataType, 'tInitDataName': dataName, 'tResult': str(e)},
        )
        OlivaDiceCore.msgReply.globalLog(3, tmp_log_str, [('OlivaDice', 'default'), ('Init', 'default')])
        tmp_userConfigData = {}
    return tmp_userConfigData


def dataUserConfigLoadAll():
    global gMsgCount
    gMsgCount = OlivaDiceCore.console.getConsoleSwitchByHash('userConfigCount')
    readUserConfig()


def dataUserConfigTotalCount(userType: 'str|None' = None, botHash: 'str|None' = None):
    with gUserConfigLock:
        # 旧口径：未指定类型时只数外层 hash，忽略 botHash；指定类型时数匹配的账号条目。
        if userType is None:
            return len(dictUserConfigData)
        if isinstance(dictUserConfigData, userTypeIndex.UserStore):
            return dictUserConfigData.count(userType, botHash)
        return userTypeIndex.countRecords(dictUserConfigData.values(), userType, botHash)


def getUserHash(userId, userType, platform, subId=None):
    hash_tmp = hashlib.new('md5')
    if subId is not None:
        tmp_strID = '%s|%s' % (str(subId), str(userId))
        hash_tmp.update(tmp_strID.encode(encoding='UTF-8'))
    else:
        hash_tmp.update(str(userId).encode(encoding='UTF-8'))
    hash_tmp.update(str(userType).encode(encoding='UTF-8'))
    hash_tmp.update(str(platform).encode(encoding='UTF-8'))
    if subId is not None:
        hash_tmp.update(str(subId).encode(encoding='UTF-8'))
    return hash_tmp.hexdigest()


def releaseDir(dir_path):
    os.makedirs(dir_path, exist_ok=True)


def _path(bot, key):
    return f'{OlivaDiceCore.data.dataDirRoot}/{bot}/user/{key}'


def _validateName(name):
    if not isinstance(name, str) or not name.strip(' .') or any(char in name for char in '/\\:\0'):
        raise ValueError('用户记录路径无效')


def _validateRecord(record):
    for bot, entry in record.items():
        _validateName(bot)
        if not isinstance(entry, dict) or ('configNote' in entry and not isinstance(entry['configNote'], dict)):
            raise ValueError('账号配置必须为对象')


def _fingerprint(record):
    # 插件可直接修改内层字典，不能只靠 setter 判断磁盘与内存是否同时变更。
    return zlib.crc32(json.dumps(record, ensure_ascii=False, separators=(',', ':')).encode('utf-8'))


class _UserFiles:
    def __init__(self):
        self.sources = {}  # 用户 -> 按根目录 listdir 顺序排列的 {账号: 文件状态}
        self.order = {}
        self.index = None
        self.bad = {}
        self.verified = {}
        self.clean = {}
        self.corrupt = set()

    def ordered(self, files):
        if len(files) < 2:
            return files
        if not self.order.keys() >= files.keys():
            self.order = dict.fromkeys(os.listdir(OlivaDiceCore.data.dataDirRoot))
        return {bot: files[bot] for bot in self.order if bot in files}

    def read(self, key, bot, stamp):
        with gUserConfigLock:
            is_bad = self.bad.get((key, bot)) == stamp
        if is_bad:
            raise ValueError(f'用户记录格式错误：{bot}/{key}')
        try:
            value = storage.readRecord(_path(bot, key), '用户记录', f'{bot}/{key}')
        except ValueError:
            with gUserConfigLock:
                self.bad[key, bot] = stamp
            raise
        with gUserConfigLock:
            self.bad.pop((key, bot), None)
        return value

    def load(self, key):
        # 列目录后副本可能已消失。只在缺失时向前回退，坏文件不能悄悄切换到旧副本。
        value = None
        failed = False
        for bot in reversed(self.sources.get(key, {})):
            stamp = self.sources[key][bot]
            try:
                value = self.read(key, bot, stamp)
            except ValueError:
                failed = True
                break
            if value is not None:
                with gUserConfigLock:
                    self.verified[key, bot] = stamp
                break
        if failed:
            self.corrupt.add(key)
        else:
            self.corrupt.discard(key)
        if value is None:
            value = {}
        self.clean[key] = _fingerprint(value)
        return value

    def scan(self, lazy):
        root = OlivaDiceCore.data.dataDirRoot
        releaseDir(root)
        cache = OlivaDiceCore.dataLoadCache
        snapshot = None if lazy else cache.DataLoadSnapshot('userConfig', '用户记录')
        records = {}
        self.order = dict.fromkeys(os.listdir(root))
        for bot in self.order:
            if not os.path.isdir(f'{root}/{bot}'):
                continue
            folder = f'{root}/{bot}/user'
            releaseDir(folder)
            with os.scandir(folder) as entries:
                for entry in entries:
                    key = entry.name
                    if cache.isTempFileName(key):
                        continue
                    stamp = cache.getEntryKey(entry)
                    if not stamp:
                        continue
                    if key not in self.sources:
                        self.sources[key] = {}
                    self.sources[key][bot] = stamp
                    dataWatch.track(entry.path, stamp)
                    if snapshot is not None:
                        path = f'{folder}/{key}'
                        value = snapshot.load(path, stamp, f'{bot}/{key}')
                        if not value and storage.fileStamp(path) is None:
                            del self.sources[key][bot]
                            if not self.sources[key]:
                                del self.sources[key]
                            dataWatch.track(path, None)
                            continue
                        if snapshot.lastInvalid or not isinstance(value, dict):
                            if not snapshot.lastInvalid:
                                storage.warn(f'用户记录格式错误：{bot}/{key}')
                            self.bad[key, bot] = stamp
                            self.corrupt.add(key)
                            value = {}
                        else:
                            self.corrupt.discard(key)
                        records[key] = value
        if snapshot is not None:
            snapshot.finish()
            self.clean = {key: _fingerprint(value) for key, value in records.items()}
            return records

        index = self.index = userTypeIndex.UserTypeIndex(OlivaDiceCore.data.cacheDirRoot)
        for key in index.rows.keys() - self.sources.keys():
            index.forget(key)
        vanished = []
        for key, files in self.sources.items():
            while files:
                bot = next(reversed(files))
                stamp = files[bot]
                if index.matches(key, bot, stamp):
                    break
                try:
                    value = self.read(key, bot, stamp)
                except ValueError:
                    index.forget(key)
                    break
                if value is not None:
                    index.update(key, bot, stamp, value)
                    break
                # 只在既已列出、又已消失的情况下回退前一副本。
                del files[bot]
                dataWatch.track(_path(bot, key), None)
            else:
                vanished.append(key)
                index.forget(key)
        for key in vanished:
            del self.sources[key]
        index.flush(force=True)
        return userTypeIndex.UserStore(self.sources, self.load, gUserConfigLock, index)


_files = _UserFiles()


def readUserConfig():
    global _files, dictUserConfigData
    lazy = OlivaDiceCore.console.getConsoleSwitchByHash('initLazyLoad', 'unity') == 1
    with storage.ioLock, gUserConfigLock, OlivaDiceCore.dataLoadCache.pauseGC():
        files = _UserFiles()
        records = files.scan(lazy)
        _files, dictUserConfigData = files, records
        listUserConfigDataUpdate.clear()


def collectUserFileStates():
    """分块转置用户索引。每批结束先释放业务锁，再让调度器判断本轮是否到期。"""
    states = {}
    with storage.ioLock:
        sources = _files.sources
        keys = tuple(sources)
    for offset in range(0, len(keys), 256):
        with storage.ioLock:
            for key in keys[offset:offset + 256]:
                files = sources.get(key)
                if files:
                    for bot, stamp in files.items():
                        states.setdefault(bot, {})[key] = stamp
        yield
    return states


def flushUserIndex():
    with storage.ioLock:
        if _files.index is not None:
            _files.index.flush(force=True)


def pollUserChanges():
    with storage.ioLock:
        if _files.index is not None:
            _files.index.flush()


def writeUserConfigDataAtomic(userConfigDataPath, data):
    storage.atomicWrite(userConfigDataPath, data)


def _preflight(key, bot, previous):
    path = _path(bot, key)
    stamp = storage.fileStamp(path)
    with gUserConfigLock:
        verified = _files.verified.get((key, bot)) == stamp
    if stamp is not None and not verified:
        # 非生效副本在启动时没有解码。覆盖前也要确认它没有损坏。
        value = _files.read(key, bot, stamp)
        if value is None or storage.fileStamp(path) != stamp:
            raise OSError(f'用户记录读取期间被修改：{bot}/{key}')
        _validateRecord(value)
        with gUserConfigLock:
            _files.verified[key, bot] = stamp
    if previous != stamp:
        storage.preserveConflict(path)
    return stamp


def _writeCopies(key, record):
    _validateName(key)
    _validateRecord(record)
    if not record:
        return
    files = _files.sources.get(key, {})
    # 除实际成员外，已存在但不含自身成员的冗余副本也可能在下次启动时胜出。
    destinations = dict.fromkeys(record)
    destinations.update(files)
    for bot in destinations:
        destinations[bot] = _preflight(key, bot, files.get(bot))
    for bot, expected in destinations.items():
        if bot not in record and expected is None:
            continue
        path = _path(bot, key)
        if storage.fileStamp(path) != expected:
            raise OSError(f'用户记录提交期间被修改：{bot}/{key}')
        writeUserConfigDataAtomic(path, record)
        stamp = storage.fileStamp(path)
        if stamp is None:
            raise FileNotFoundError(path)
        dataWatch.track(path, stamp)
        with gUserConfigLock:
            _files.verified[key, bot] = stamp
            files[bot] = stamp
            files = _files.sources[key] = _files.ordered(files)
            if _files.index is not None and bot == next(reversed(files)):
                _files.index.update(key, bot, stamp, record)


def _save(key, data, cleaned=None):
    with gUserConfigLock:
        if key in _files.corrupt:
            raise ValueError(f'用户记录原文件损坏，拒绝用空壳覆盖：{key}')
        if key not in data:
            if key not in dictUserConfigData:
                if cleaned is not None:
                    cleaned.add(key)
                elif key in listUserConfigDataUpdate:
                    listUserConfigDataUpdate.remove(key)
            return
        # 先取 ioLock 再取快照。磁盘等待期间允许 setter 继续更新同一个对象。
        snapshot = copy.deepcopy(data[key])
    _writeCopies(key, snapshot)
    with gUserConfigLock:
        _files.clean[key] = _fingerprint(snapshot)
        if key in dictUserConfigData:
            if dictUserConfigData[key] != snapshot:
                _markDirty(key)
            elif cleaned is not None:
                cleaned.add(key)
            elif key in listUserConfigDataUpdate:
                listUserConfigDataUpdate.remove(key)


def _writePending(data, updateList, raiseErrors):
    with gUserConfigLock:
        pending = dict.fromkeys(updateList)
    cleaned = set()
    error = None
    for key in pending:
        try:
            _save(key, data, cleaned=cleaned)
        except (OSError, ValueError, TypeError, RuntimeError) as exc:
            with gUserConfigLock:
                if key in dictUserConfigData and key not in _files.corrupt:
                    _markDirty(key)
            storage.warn(f'用户记录保存失败，保留待写项：{key} ({type(exc).__name__})')
            if error is None:
                error = exc
    if cleaned:
        with gUserConfigLock:
            # 保持 listUserConfigDataUpdate 原列表对象与顺序契约，避免逐项 remove 的 O(N^2) 扫描。
            listUserConfigDataUpdate[:] = [k for k in listUserConfigDataUpdate if k not in cleaned]
    # 计数触发的刷盘发生在消息分发前，不能让某个坏文件阻断其他用户的命令。
    if raiseErrors and error is not None:
        raise error


def writeUserConfig(data, updateList):
    with storage.ioLock:
        _writePending(data, updateList, raiseErrors=True)


def writeUserConfigByUserHash(userHash):
    with storage.ioLock:
        _writePending(dictUserConfigData, (userHash,), raiseErrors=True)


def _loaded(key):
    if isinstance(dictUserConfigData, userTypeIndex.UserStore):
        return dictUserConfigData.isLoaded(key)
    return key in dictUserConfigData


def _publish(key, files, record):
    index = _files.index
    if not files:
        if key in dictUserConfigData:
            del dictUserConfigData[key]
        if index is not None:
            index.forget(key)
        _files.sources.pop(key, None)
        _files.clean.pop(key, None)
        return
    _files.sources[key] = files
    bot = next(reversed(files))
    if index is not None and not _loaded(key):
        dictUserConfigData.refreshCold(key, bot, files[bot], record)
    else:
        if index is not None:
            index.update(key, bot, files[bot], record)
        dictUserConfigData[key] = record
        _files.clean[key] = _fingerprint(record)


def refreshUserFile(botHash, userHash):
    refreshUserFiles((botHash,), userHash)


def refreshUserFiles(accounts, userHash):
    """一次确认同一用户的已知副本和本批新发现的副本，只发布最终生效的账号。"""
    with storage.ioLock, gUserConfigLock:
        key = userHash
        old = _files.sources.get(key, {})
        files = old.copy()
        for bot in accounts:
            files.setdefault(bot, None)
        changed = {}
        for bot in tuple(files):
            stamp = storage.fileStamp(_path(bot, key))
            if stamp is None:
                del files[bot]
            else:
                files[bot] = stamp
            if stamp != old.get(bot):
                changed[bot] = stamp
        if not changed:
            return
        files = _files.ordered(files)
        winner = next(reversed(files), None)
        previous = next(reversed(old), None)
        # 无效的编辑不发布。待修复后重新校验；坏文件也不能被定时写盘覆盖。
        values = {}
        was_corrupt = key in _files.corrupt
        if winner is not None and (winner != previous or was_corrupt):
            changed.setdefault(winner, files[winner])
        for bot, stamp in changed.items():
            if stamp is None:
                continue
            try:
                value = _files.read(key, bot, stamp)
                if value is None or storage.fileStamp(_path(bot, key)) != stamp:
                    raise OSError(f'用户记录读取期间被修改：{bot}/{key}')
                _validateRecord(value)
            except ValueError as exc:
                if _files.bad.get((key, bot)) != stamp:
                    _files.bad[key, bot] = stamp
                    storage.warn(f'用户记录更新失败：{bot}/{key} ({exc})')
                return
            values[bot] = value
        dirty = (not was_corrupt) and (
            key in listUserConfigDataUpdate
            or (_loaded(key) and _files.clean.get(key) != _fingerprint(dictUserConfigData[key]))
        )
        if dirty:
            for bot, stamp in changed.items():
                if stamp != old.get(bot):
                    storage.preserveConflict(_path(bot, key))
            _markDirty(key)
        for bot, stamp in changed.items():
            if stamp is None:
                _files.bad.pop((key, bot), None)
                _files.verified.pop((key, bot), None)
            else:
                _files.verified[key, bot] = stamp
            dataWatch.track(_path(bot, key), stamp)
        if dirty or (not was_corrupt and winner == previous and winner not in changed):
            _files.sources[key] = files
        else:
            if winner is not None and winner not in values:
                values[winner] = _files.read(key, winner, files[winner])
            _publish(key, files, values.get(winner))
            if was_corrupt:
                # 确认胜出副本成功读取并发布后再解除损坏隔离，避免非胜出副本变动意外清除保护。
                _files.corrupt.discard(key)
                if key in listUserConfigDataUpdate:
                    listUserConfigDataUpdate[:] = [k for k in listUserConfigDataUpdate if k != key]
                storage.warn(f'损坏的用户记录已修复，已从磁盘重新加载：{key}')


def _accountKeys(target, incoming=()):
    _validateName(target)
    keys = dict.fromkeys(incoming)
    for key, files in _files.sources.items():
        if target in files:
            keys[key] = None
    store = dictUserConfigData
    lazy = isinstance(store, userTypeIndex.UserStore)
    for key in store:
        members = store.members(key) if lazy else store[key]
        if target in members:
            keys[key] = None
    folder = f'{OlivaDiceCore.data.dataDirRoot}/{target}/user'
    if os.path.isdir(folder):
        with os.scandir(folder) as entries:
            for entry in entries:
                if not entry.name.endswith('.tmp') and entry.is_file():
                    keys[entry.name] = None
    return keys


def _accountRecord(target, key):
    _validateName(key)
    refreshUserFile(target, key)
    files = _files.sources.get(key, {})
    # 刷新遇到坏文件会保留旧缓存。备份或替换目录时不能把坏文件当作已删除。
    if storage.fileStamp(_path(target, key)) != files.get(target):
        raise ValueError(f'目标账号用户记录未能刷新：{target}/{key}')
    winner = next(reversed(files), None)
    for bot in (target, winner):
        if bot in files and (key, bot) in _files.bad:
            raise ValueError(f'用户记录损坏：{bot}/{key}')
    # 启动时只解码最后一个副本，目标目录中的非生效副本也须在被替换前检查。
    if target in files and target != winner:
        _preflight(key, target, files[target])
    if _loaded(key):
        record = dictUserConfigData[key]
    elif files:
        record = _files.read(key, winner, files[winner])
        if record is None:
            raise FileNotFoundError(_path(winner, key))
    else:
        record = {}
    _validateRecord(record)
    return record


def iterAccountRecords(botHash):
    """按实际账号成员导出跨账号记录，冷记录不驻留。调用方在迭代期间持有 I/O 锁及用户锁。"""
    for key in _accountKeys(botHash):
        record = _accountRecord(botHash, key)
        if botHash in record:
            yield key, record


def prepareAccountImport(targetBotHash, incoming):
    """在 Master 换目录之前捕获目标涉及的用户，未命中目标的冷数据不加载。调用方持两把锁。"""
    target = targetBotHash
    keys = _accountKeys(target, incoming)
    for key in keys:
        record = _accountRecord(target, key)
        if _loaded(key):
            record = record.copy()
        record.pop(target, None)
        if key in incoming:
            record[target] = incoming[key]
        _validateRecord(record)
        # 只同步本地原有副本和合并后的真实成员，不从 ZIP 导入外部账号的数据。
        copies = dict.fromkeys(record)
        for bot, stamp in _files.sources.get(key, {}).items():
            if bot != target:
                copies[bot] = stamp
        keys[key] = (record, copies)
    return target, keys


def _restoreCopies(journal):
    failures = []
    for bot, key, previous in reversed(journal):
        path = _path(bot, key)
        try:
            if previous is None:
                os.unlink(path)
                stamp = None
            else:
                storage.atomicBytes(path, previous)
                stamp = storage.fileStamp(path)
                _files.sources[key][bot] = stamp
            dataWatch.track(path, stamp)
        except OSError as exc:
            failures.append(f'{bot}/{key} ({exc.errno})')
            if previous is not None:
                backup = f'{OlivaDiceCore.data.backupDirRoot}/conflicts/{time.time_ns()}/{bot}/user/{key}'
                try:
                    storage.atomicBytes(backup, previous)
                    storage.warn(f'账号回滚失败，原副本已保留至 {backup}')
                except OSError as backupError:
                    storage.warn(f'账号回滚副本无法写入：{backup} ({backupError.errno})')
    if failures:
        raise OSError('非目标账号回滚失败：' + ', '.join(failures))


def commitAccountImport(changes):
    """先提交文件，全部成功后再发布统计和内存。目标目录的整体恢复由 Master 负责。"""
    target, users = changes
    journal = []
    try:
        for key, (record, copies) in users.items():
            for bot, expected in copies.items():
                path = _path(bot, key)
                if storage.fileStamp(path) != expected:
                    raise OSError(f'导入期间用户记录已变化：{bot}/{key}')
                if bot != target:
                    previous = None
                    if expected is not None:
                        previous = OlivaDiceCore.dataLoadCache.readFileBytes(path)
                        if previous is None or storage.fileStamp(path) != expected:
                            raise OSError(f'导入期间用户记录已变化：{bot}/{key}')
                        value = json.loads(previous.decode('utf-8-sig'))
                        if not isinstance(value, dict):
                            raise ValueError(f'用户记录格式错误：{bot}/{key}')
                        _validateRecord(value)
                        if value == record:
                            continue
                if record:
                    writeUserConfigDataAtomic(path, record)
                else:
                    os.unlink(path)
                if bot != target:
                    journal.append((bot, key, previous))
                stamp = storage.fileStamp(path)
                if record and stamp is None:
                    raise FileNotFoundError(path)
                copies[bot] = stamp
        _files.order = dict.fromkeys(os.listdir(OlivaDiceCore.data.dataDirRoot))
    except (OSError, ValueError, TypeError, RuntimeError):
        _restoreCopies(journal)
        raise
    for key, (record, copies) in users.items():
        if target not in copies:
            dataWatch.track(_path(target, key), None)
        for bot, stamp in copies.items():
            dataWatch.track(_path(bot, key), stamp)
            _files.verified.pop((key, bot), None)
        _publish(key, _files.ordered(copies) if record else {}, record)
    listUserConfigDataUpdate[:] = [key for key in listUserConfigDataUpdate if key not in users]
    flushUserIndex()
