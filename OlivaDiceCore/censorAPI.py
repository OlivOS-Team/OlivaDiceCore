r"""
_______________________    _________________________________________
__  __ \__  /____  _/_ |  / /__    |__  __ \___  _/_  ____/__  ____/
_  / / /_  /  __  / __ | / /__  /| |_  / / /__  / _  /    __  __/
/ /_/ /_  /____/ /  __ |/ / _  ___ |  /_/ /__/ /  / /___  _  /___
\____/ /_____/___/  _____/  /_/  |_/_____/ /___/  \____/  /_____/

@File      :   censorAPI.py
@Author    :   lunzhiPenxil仑质
@Contact   :   lunzhipenxil@gmail.com
@License   :   AGPL
@Copyright :   (C) 2022-2026, OlivOS-Team
@Desc      :   None
"""

import OlivOS
import OlivaDiceCore

import os
import codecs
import copy
import time
import traceback

from . import lazyDataStore, resourceCache

_CONFIG = 'censor.json'
# 兼容先读写词表、稍后才调用 rebuild 的管理页；若半途退出，下轮轮询也会更新匹配器。
_dirty = set()

gCensorDFA = {}

gCensorList = {}
gCensorConfigList = {}
gCensorInfoList = {}

gCensorConfigListUnitTemplate = {'censorList': []}


def formatUTF8WithBOM(data: bytes):
    res = data
    if res[:3] == codecs.BOM_UTF8:
        res = res[3:]
    return res


def _readWords(path):
    raw = OlivaDiceCore.dataLoadCache.readFileBytes(path)
    if raw is None:
        raise FileNotFoundError(path)
    return raw.decode('utf-8-sig').replace('\r\n', '\n').split('\n')


def readListFromFile(path):
    try:
        return _readWords(path)
    except (OSError, UnicodeError) as error:
        lazyDataStore.warn('读取敏感词文件[%s]失败: %s' % (path, error))
        return []


def _validate(data):
    words = data.setdefault('censorList', [])
    if not isinstance(words, list) or not all(isinstance(word, str) for word in words):
        raise ValueError('censorList 应为字符串列表')
    return data


def _restoreConfig(bot):
    saved = resourceCache.savedConfig(bot, _CONFIG)
    gCensorConfigList[bot] = copy.deepcopy(saved if saved is not None else gCensorConfigListUnitTemplate)


def readConfigListByHash(bot_hash):
    with resourceCache.ioLock:
        resourceCache.readConfig(bot_hash, _CONFIG, _validate, force=True)
        _restoreConfig(bot_hash)
        _dirty.add(bot_hash)


def reloadConfigList(bot_hash):
    # 管理面板随后调用 rebuildCensorByHash；重读不回写文件。
    with resourceCache.ioLock:
        resourceCache.readConfig(bot_hash, _CONFIG, _validate, force=True, strict=True)
        _restoreConfig(bot_hash)
        _dirty.add(bot_hash)
        return list(getConfigList(bot_hash))


def _commit(bot, data):
    # 保存失败时保留 addConfigList/delConfigList 的待提交内容，不能退回旧基线。
    resourceCache.saveConfig(bot, _CONFIG, _validate(data), _validate)
    _dirty.add(bot)
    _restoreConfig(bot)


def writeConfigListByHash(bot_hash):
    with resourceCache.ioLock:
        data = gCensorConfigList.get(bot_hash, gCensorConfigListUnitTemplate)
        _commit(bot_hash, copy.deepcopy(data))


def addConfigList(bot_hash, setWord):
    with resourceCache.ioLock:
        words = getConfigList(bot_hash)
        if setWord not in words:
            words.append(setWord)


def changeConfigList(bot_hash, words, add):
    # 命令增删和刷盘必须位于同一临界区，保留原命令不截断词条的语义。
    with resourceCache.ioLock:
        current = getConfigList(bot_hash)
        if add:
            updated = list(dict.fromkeys([*current, *words]))
        else:
            removed = set(words)
            updated = [word for word in current if word not in removed]
        if current != updated:
            _commit(bot_hash, {**gCensorConfigList.get(bot_hash, {}), 'censorList': updated})
            rebuildCensorByHash(bot_hash)


censorWordMaxLen = 64


def normalizeCensorWord(word):
    # 单条词条清洗:去首尾空白、压掉换行与制表符、限制长度。
    # 清洗后为空或超长的返回 None,由调用方跳过。
    if not isinstance(word, str):
        return None
    text = word.replace('\r', '').replace('\n', '').replace('\t', '').strip()
    if text == '' or len(text) > censorWordMaxLen:
        return None
    return text


def normalizeCensorWordList(word_list):
    # 批量清洗并保序去重,供导入与全量写入共用。
    if not isinstance(word_list, (list, tuple)):
        return []
    res = []
    seen = set()
    for word_this in word_list:
        text = normalizeCensorWord(word_this)
        if text is None or text in seen:
            continue
        seen.add(text)
        res.append(text)
    return res


def summarizeCensorAdds(existing, raw_lines):
    # 按行判定要添加的敏感词。空行跳过，不计入总数。
    # 返回可写入的词，以及失败行和原因，供界面逐条反馈。
    if not isinstance(existing, (list, tuple)):
        existing = []
    if not isinstance(raw_lines, (list, tuple)):
        raw_lines = []
    seen = set(existing)
    batch = set()
    accepted = []
    failures = []
    total = 0
    for index, raw in enumerate(raw_lines, 1):
        if not isinstance(raw, str) or raw.strip() == '':
            continue
        total += 1
        word = normalizeCensorWord(raw)
        if word is None:
            failures.append({
                'line': index,
                'text': raw.strip()[:32],
                'reason': '无效或超过 64 字',
            })
            continue
        if word in seen:
            failures.append({'line': index, 'text': word, 'reason': '已存在'})
            continue
        if word in batch:
            failures.append({'line': index, 'text': word, 'reason': '本次重复'})
            continue
        batch.add(word)
        accepted.append(word)
    return {
        'total': total,
        'success': len(accepted),
        'failed': len(failures),
        'failures': failures,
        'accepted': accepted,
    }


def setConfigList(bot_hash, word_list):
    # 全量替换某个账号的自定义敏感词表,返回实际写入的列表。
    res = normalizeCensorWordList(word_list)
    with resourceCache.ioLock:
        _commit(bot_hash, {**gCensorConfigList.get(bot_hash, {}), 'censorList': res})
    return list(res)


def getCensorFileList(bot_hash):
    # 词库文件里的词(只读)。unity 是全局目录,其余按账号目录。
    res = []
    for word_this in gCensorList.get(bot_hash, []):
        text = normalizeCensorWord(word_this)
        if text is not None:
            res.append(text)
    return res


def censorFileDir(bot_hash):
    return OlivaDiceCore.data.dataDirRoot + '/' + bot_hash + '/censor'


def listCensorFiles(bot_hash):
    # 只读列出文本库文件。目录没有就当空，不创建、不改写。
    directory = censorFileDir(bot_hash)
    if not os.path.isdir(directory):
        return []
    try:
        names = sorted(os.listdir(directory))
    except OSError as error:
        raise ValueError('读取文本库失败: %s' % error)
    files = []
    for name in names:
        path = directory + '/' + name
        if not os.path.isfile(path):
            continue
        lines = readListFromFile(path)
        files.append({
            'name': name,
            'lines': lines,
            'count': len([line for line in lines if str(line).strip()]),
        })
    return files


def _loadWords(bot):
    gCensorList[bot] = [word for _, lines in resourceCache.contents(bot, 'censor') for word in lines]


def reloadCensorFiles(bot_hash):
    with resourceCache.ioLock:
        resourceCache.scan(bot_hash, 'censor', _readWords, force=True, strict=True)
        _loadWords(bot_hash)
        _dirty.add(bot_hash)
        return [
            {'name': name, 'lines': lines.copy(), 'count': sum(1 for line in lines if line.strip())}
            for name, lines in sorted(resourceCache.contents(bot_hash, 'censor'))
        ]


def getCensorSnapshot(bot_hash):
    # 敏感词管理页的数据快照:可编辑的自定义词 + 只读文本库文件。
    return {
        'config': list(getConfigList(bot_hash)),
        'fromFiles': getCensorFileList(bot_hash),
        'files': listCensorFiles(bot_hash),
    }


def rebuildCensorByHash(bot_hash):
    with resourceCache.ioLock:
        if bot_hash == 'unity':
            for target_hash in gCensorInfoList:
                initCensorByHash(target_hash)
            _dirty.discard('unity')
        else:
            initCensorByHash(bot_hash)


def getConfigList(bot_hash):
    res = []
    if (
        bot_hash in gCensorConfigList
        and 'censorList' in gCensorConfigList[bot_hash]
        and type(gCensorConfigList[bot_hash]['censorList']) is list
    ):
        res = gCensorConfigList[bot_hash]['censorList']
    return res


def delConfigList(bot_hash, setWord):
    with resourceCache.ioLock:
        words = getConfigList(bot_hash)
        if setWord in words:
            words.remove(setWord)


def _hasLocalChanges(bot):
    saved = resourceCache.savedConfig(bot, _CONFIG)
    baseline = saved if saved is not None else gCensorConfigListUnitTemplate
    return gCensorConfigList.get(bot, baseline) != baseline


def refreshCensor(bots, force=False, init=False, replace=False):
    changed = set()
    for bot in bots if replace else ('unity', *bots):
        config = resourceCache.readConfig(
            bot, _CONFIG, _validate, force=force, strict=replace,
            hasLocalChanges=None if init or replace else _hasLocalChanges,
        )
        if init or replace or config is not None:
            _restoreConfig(bot)
            if init and config is None:
                try:
                    writeConfigListByHash(bot)
                except (OSError, ValueError) as error:
                    lazyDataStore.warn('账号[%s]敏感词配置未保存: %s' % (bot, error))
            changed.add(bot)
        if resourceCache.scan(bot, 'censor', _readWords, force, create=init, strict=replace) or init or replace:
            _loadWords(bot)
            changed.add(bot)
    # 同一轮全局和账号配置同时变化，每个受影响账号只建一次 DFA。
    if not replace:
        changed.update(_dirty)
    for bot in bots if 'unity' in changed else changed:
        initCensorByHash(bot)
    if not replace:
        _dirty.discard('unity')


def initCensor(bot_info_dict):
    with resourceCache.ioLock:
        for bot, info in bot_info_dict.items():
            gCensorInfoList[bot] = '%s|%s' % (info.platform['platform'], info.id)
        refreshCensor(bot_info_dict, force=True, init=True)


@lazyDataStore.serialized
def initCensorByHash(bot_hash):
    dictTValue = OlivaDiceCore.msgCustom.dictTValue.copy()
    dictStrConst = OlivaDiceCore.msgCustom.dictStrConst
    dictGValue = OlivaDiceCore.msgCustom.dictGValue
    dictTValue.update(dictGValue)

    dictTValue['tName'] = bot_hash
    if bot_hash in gCensorInfoList:
        dictTValue['tName'] = gCensorInfoList[bot_hash]

    censorList_this = []
    for bot_hash_this in ['unity', bot_hash]:
        if bot_hash_this in gCensorList:
            censorList_this += gCensorList[bot_hash_this]
    for bot_hash_this in ['unity', bot_hash]:
        censorList_this += getConfigList(bot_hash_this)

    time_start = time.perf_counter()
    gCensorDFA[bot_hash] = OlivaDiceCore.censorDFA.DFA(censorList_this)
    _dirty.discard(bot_hash)
    time_end = time.perf_counter()
    dictTValue['tInitDataCount'] = str(len(censorList_this))
    dictTValue['tInitDataTimeCost'] = '%.2fms' % ((time_end - time_start) * 1000)
    OlivaDiceCore.msgReply.globalLog(
        2,
        OlivaDiceCore.msgCustomManager.formatReplySTRConst(dictStrConst['strInitCensor'], dictTValue),
        [('OlivaDice', 'default'), ('Init', 'default')],
    )


@lazyDataStore.serialized
def patchCensorByHash(bot_hash, patchList: list):
    dictTValue = OlivaDiceCore.msgCustom.dictTValue.copy()
    dictStrConst = OlivaDiceCore.msgCustom.dictStrConst
    dictGValue = OlivaDiceCore.msgCustom.dictGValue
    dictTValue.update(dictGValue)

    dictTValue['tName'] = bot_hash
    if bot_hash in gCensorInfoList:
        dictTValue['tName'] = gCensorInfoList[bot_hash]

    time_start = time.perf_counter()
    if bot_hash in gCensorDFA:
        # 复制并构建新 DFA 后原子替换引用，避免并发读取线程遍历正在原地修改的 Trie
        new_dfa = OlivaDiceCore.censorDFA.DFA([])
        new_dfa.data = copy.deepcopy(gCensorDFA[bot_hash].data)
        new_dfa.loadl(patchList)
        gCensorDFA[bot_hash] = new_dfa
    time_end = time.perf_counter()

    dictTValue['tInitDataCount'] = str(len(patchList))
    dictTValue['tInitDataTimeCost'] = '%.2fms' % ((time_end - time_start) * 1000)
    OlivaDiceCore.msgReply.globalLog(
        2,
        OlivaDiceCore.msgCustomManager.formatReplySTRConst(dictStrConst['strPatchCensor'], dictTValue),
        [('OlivaDice', 'default'), ('Init', 'default')],
    )


def doCensorReplace(botHash: str, msg: str, replaceMark: str = '*', mode: str = OlivaDiceCore.censorDFA.maxMatchType):
    res = msg
    if botHash in gCensorDFA:
        res: str = gCensorDFA[botHash].doReplace(inData=msg, replaceMark=replaceMark, mode=mode)
    return res


def releaseDir(dir_path):
    if not os.path.exists(dir_path):
        os.makedirs(dir_path)


# 外部调用的直接接口
def doCensorReplaceOlivOSSafe(botHash: str, msg: str):
    censorMode = OlivaDiceCore.console.getConsoleSwitchByHash('censorMode', botHash)
    if censorMode != 1:
        return msg

    dictStrConst = OlivaDiceCore.msgCustom.dictStrConst
    dictStrCustom = OlivaDiceCore.msgCustom.dictStrCustom
    dictTValue = OlivaDiceCore.msgCustom.dictTValue.copy()
    if botHash in OlivaDiceCore.msgCustom.dictStrCustomDict:
        dictStrCustom = OlivaDiceCore.msgCustom.dictStrCustomDict[botHash]
    dictGValue = OlivaDiceCore.msgCustom.dictGValue
    dictTValue.update(dictGValue)

    msg_para = OlivOS.messageAPI.Message_templet('old_string', msg)
    censorMatchMode = OlivaDiceCore.console.getConsoleSwitchByHash('censorMatchMode', botHash)

    censorMatchModeFlag = OlivaDiceCore.censorDFA.minMatchType
    if censorMatchMode == 1:
        censorMatchModeFlag = OlivaDiceCore.censorDFA.maxMatchType
    elif censorMatchMode == 0:
        censorMatchModeFlag = OlivaDiceCore.censorDFA.minMatchType

    res = ''
    try:
        replace_mark = OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strCensorReplace'], dictTValue)
        for msg_para_this in msg_para.data:
            if type(msg_para_this) is OlivOS.messageAPI.PARA.text:
                res += OlivaDiceCore.censorAPI.doCensorReplace(
                    botHash=botHash,
                    replaceMark=replace_mark,
                    mode=censorMatchModeFlag,
                    msg=msg_para_this.CQ(),
                )
            else:
                res += msg_para_this.CQ()
    except Exception as e:
        dictTValue['tResult'] = '%s\n%s' % (str(e), traceback.format_exc())
        OlivaDiceCore.msgReply.globalLog(
            4,
            OlivaDiceCore.msgCustomManager.formatReplySTRConst(dictStrConst['strRunCensorError'], dictTValue),
            [('OlivaDice', 'default'), ('Censor', 'default')],
        )
        res = msg

    return res
