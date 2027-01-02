# -*- encoding: utf-8 -*-
r"""
_______________________    _________________________________________
__  __ \__  /____  _/_ |  / /__    |__  __ \___  _/_  ____/__  ____/
_  / / /_  /  __  / __ | / /__  /| |_  / / /__  / _  /    __  __/
/ /_/ /_  /____/ /  __ |/ / _  ___ |  /_/ /__/ /  / /___  _  /___
\____/ /_____/___/  _____/  /_/  |_/_____/ /___/  \____/  /_____/

@File      :   drawCard.py
@Author    :   lunzhiPenxil仑质
@Contact   :   lunzhipenxil@gmail.com
@License   :   AGPL
@Copyright :   (C) 2020-2026, OlivOS-Team
@Desc      :   None
"""

import OlivOS
import OlivaDiceCore

import os
import json

import re
import traceback
import random
import codecs

from . import resourceCache

# 兼容OlivOS 0.10.2及以下版本
try:
    import openpyxl
except ImportError:
    openpyxl = None
try:
    import yaml
except ImportError:
    yaml = None
try:
    import pyjson5
except ImportError:
    pyjson5 = None

dictReMappingDrawFormat = {'player': 'tName'}


def reMappingDrawFormat(data: str):
    res = data
    for key in dictReMappingDrawFormat:
        res = res.replace('{%s}' % key, '{%s}' % dictReMappingDrawFormat[key])
    return res


def formatUTF8WithBOM(data: bytes):
    res = data
    if res[:3] == codecs.BOM_UTF8:
        res = res[3:]
    return res


def deckHelp(bot, target):
    data = OlivaDiceCore.drawCardData
    mode = OlivaDiceCore.console.getConsoleSwitchByHash('drawListMode', bot)
    if mode not in (1, 2, 3) or target not in data.dictDeck:
        return {}
    builtin = '/'.join(k for k in data.dictDeckTemp if isVisibleDrawDeckName(k))
    if mode == 1:
        names = [name for name in data.dictDeck[target] if isVisibleDrawDeckName(name)]
        return {
            '全牌堆列表': '/'.join(names),
            '内置牌堆': builtin,
            '扩展牌堆': '/'.join(k for k in names if k not in data.dictDeckTemp),
        }
    index = data.dictDeckIndex[target]
    sections = {name: '%s:\n%s' % (name, '/'.join(keys)) for name, keys in index.items()}
    builtin = '内置牌堆:\n%s' % builtin
    if mode == 2:
        return {
            '全牌堆列表': '/'.join(['内置牌堆', *index]),
            '内置牌堆': builtin,
            '扩展牌堆': '/'.join(index),
            **{'扩展牌堆 %s' % name: section for name, section in sections.items()},
        }
    return {
        '全牌堆列表': '\n'.join([builtin, *sections.values()]),
        '内置牌堆': builtin,
        '扩展牌堆': '\n'.join(sections.values()),
    }


def initDeckHelp(bot_info_dict):
    with resourceCache.ioLock:
        OlivaDiceCore.helpDoc.rebuildHelp(('unity', *resourceCache.targets(bot_info_dict)))


def setDeckIndex(bot_hash: str, deck_name: str, deck_data: dict):
    if isinstance(bot_hash, str) and isinstance(deck_name, str) and isinstance(deck_data, dict):
        with resourceCache.ioLock:
            bot = OlivaDiceCore.userConfig.getRedirectedBotHash(bot_hash)
            index = OlivaDiceCore.drawCardData.dictDeckIndex.setdefault(bot, {})
            index[deck_name] = [name for name in deck_data if isVisibleDrawDeckName(name)]


def cleanDeck():
    with resourceCache.ioLock:
        for table in (OlivaDiceCore.drawCardData.dictDeck, OlivaDiceCore.drawCardData.dictDeckIndex):
            for bot in table:
                table[bot] = {}


def reloadDeck():
    proc = OlivaDiceCore.data.global_Proc
    if proc is not None and 'bot_info_dict' in proc.Proc_data:
        initDeck(proc.Proc_data['bot_info_dict'])


_MAX_DRAW_DEPTH = 16
_MAX_DRAW_CALLS = 200
_MAX_DECK_WEIGHT = 10000
_MAX_DECK_TOTAL_ITEMS = 50000


def _isSafePathPart(name):
    return (
        isinstance(name, str)
        and bool(name.strip(' .'))
        and '..' not in name
        and not any(ch in name for ch in '/\\:\0')
    )


# 根除指定牌堆
def removeDeck(deckName: str, botHash: str):
    if not _isSafePathPart(deckName) or not _isSafePathPart(botHash):
        return
    data_root = os.path.realpath(OlivaDiceCore.data.dataDirRoot)
    checkDict = {'deckclassic': ['.json', '.json5'], 'deckyaml': ['', '.yaml'], 'deckexcel': ['.xlsx', '.xls']}
    for deck_type in ['deckclassic', 'deckyaml', 'deckexcel']:
        raw_base_dir = os.path.join(OlivaDiceCore.data.dataDirRoot, botHash, 'extend', deck_type)
        base_dir = os.path.realpath(raw_base_dir)
        try:
            if os.path.commonpath([data_root, base_dir]) != data_root:
                continue
        except ValueError:
            continue
        for dfix in checkDict.get(deck_type, []):
            raw_path = os.path.join(base_dir, deckName + dfix)
            if os.path.islink(raw_path):
                continue
            deck_path = os.path.realpath(raw_path)
            try:
                if os.path.commonpath([base_dir, deck_path]) != base_dir:
                    continue
                if os.path.commonpath([data_root, deck_path]) != data_root:
                    continue
            except ValueError:
                continue
            if os.path.isfile(deck_path):
                try:
                    os.remove(deck_path)
                except Exception:
                    traceback.print_exc()


_DECK_FORMATS = {
    'deckclassic': ('.json', '.json5'),
    'deckyaml': ('.yaml', '.yml'),
    'deckexcel': ('.xlsx', '.xls'),
}


def _readDeck(path):
    kind = os.path.basename(os.path.dirname(path))
    name = os.path.basename(path)
    if name.lower().endswith(_DECK_FORMATS[kind]):
        name = os.path.splitext(name)[0]
    if kind == 'deckexcel':
        if openpyxl is None:
            raise ValueError('未安装 openpyxl')
        # 工作簿解析可能抛出来自压缩包、XML 或 openpyxl 的多种异常。
        try:
            book = openpyxl.load_workbook(path, read_only=True)
            try:
                decks = initExcelDeckData(book)
            finally:
                book.close()
        except OSError:
            raise
        except Exception as error:
            raise ValueError('无法解析 Excel 牌堆: %s' % error) from error
        if not decks:
            raise ValueError('工作簿缺少 Content 列或牌堆内容')
    else:
        with open(path, encoding='utf-8-sig') as file:
            text = file.read()
        if kind == 'deckyaml':
            if yaml is None:
                raise ValueError('未安装 PyYAML')
            try:
                raw = yaml.safe_load(text)
            except yaml.YAMLError as error:
                raise ValueError('无法解析 YAML 牌堆: %s' % error) from error
            if not isinstance(raw, dict) or not isinstance(raw.get('default'), list):
                raise ValueError('YAML 牌堆缺少 default 列表')
            if not isinstance(raw.get('includes', []), list):
                raise ValueError('YAML 牌堆 includes 应为列表')
            decks = initYamlDeckData(raw, deckName=name)
        elif pyjson5 is not None:
            try:
                decks = pyjson5.loads(text)
            except pyjson5.Json5DecoderException as error:
                raise ValueError('无法解析 JSON5 牌堆') from error
        else:
            decks = json.loads(text)
    if not isinstance(decks, dict) or not all(
        isinstance(key, str) and isinstance(cards, list) and all(isinstance(card, str) for card in cards)
        for key, cards in decks.items()
    ):
        raise ValueError('牌堆应为名称到字符串列表的映射')
    return name, decks


_activeAccounts = {}


def refreshDecks(accounts, force=False, init=False, replace=False):
    global _activeAccounts
    data = OlivaDiceCore.drawCardData
    changed = set()
    for bot in accounts if replace else ('unity', *accounts):
        # 离线主账号解除绑定期间可能错过全局变更，重新进入监控时从最新全局层合成。
        reactivated = bot != 'unity' and bot not in _activeAccounts
        dirty = init or replace or reactivated or 'unity' in changed or bot not in data.dictDeck
        for kind in _DECK_FORMATS:
            if resourceCache.scan(bot, kind, _readDeck, force, create=init, strict=replace):
                dirty = True
        if not dirty:
            continue
        # 仅复制名称表，各账号共享未覆盖的全局牌堆内容。
        if bot == 'unity':
            decks = data.dictDeckTemp.copy()
            index = {}
        else:
            decks = data.dictDeck.get('unity', data.dictDeckTemp).copy()
            index = data.dictDeckIndex.get('unity', {}).copy()
        initial = len(decks)
        for kind in _DECK_FORMATS:
            for _, (name, deck) in resourceCache.contents(bot, kind):
                decks.update(deck)
                index[name] = [key for key in deck if isVisibleDrawDeckName(key)]
        data.dictDeckIndex[bot] = index
        data.dictDeck[bot] = decks
        changed.add(bot)
        if init:
            values = OlivaDiceCore.msgCustom.dictTValue.copy()
            values.update(OlivaDiceCore.msgCustom.dictGValue)
            values.update(
                tName='全局' if bot == 'unity' else bot,
                tInitDataCount=str(len(decks) - initial),
                tInitDataCount01=str(len(decks)),
            )
            OlivaDiceCore.msgReply.globalLog(
                2,
                OlivaDiceCore.msgCustomManager.formatReplySTRConst(
                    OlivaDiceCore.msgCustom.dictStrConst['strInitDeckData'], values
                ),
                [('OlivaDice', 'default'), ('Init', 'default')],
            )
    if not replace:
        _activeAccounts = accounts
    return changed


def initDeck(bot_info_dict):
    with resourceCache.ioLock:
        refreshDecks(resourceCache.targets(bot_info_dict), force=True, init=True)
        initDeckHelp(bot_info_dict)


def initExcelDeckData(data):
    res = {}
    for obj_Deck_this_name in data.sheetnames:
        obj_Deck_this = data[obj_Deck_this_name]
        checkIndex = []
        deckData = []
        flag_first = True
        for data_row in obj_Deck_this:
            data_row_offset = 0
            checkData = {'Content': None, 'Weight': None, 'Redraw': None, 'Finalize': None}
            for data_cell in data_row:
                data_row_value = data_cell.value
                if flag_first:
                    checkIndex.append(data_row_value)
                else:
                    if len(checkIndex) > data_row_offset:
                        dataType = checkIndex[data_row_offset]
                        if dataType in checkData and data_row_value not in [None, '']:
                            checkData[dataType] = data_row_value
                data_row_offset += 1
            if flag_first:
                flag_first = False
            else:
                if checkData['Content'] is not None:
                    tmp_deckData_this = checkData['Content']
                    tmp_deckData_this = re.sub(r'DRAW\(\s*(.+?)\s*,\s*0\s*\)', r'{\1}', tmp_deckData_this)
                    tmp_deckData_this = re.sub(r'DRAW\(\s*(.+?)\s*,\s*1\s*\)', r'{%\1}', tmp_deckData_this)
                    tmp_deckData_this = re.sub(r'DRAW\(\s*(.+?)\s*\)', r'{\1}', tmp_deckData_this)
                    if checkData['Weight'] is not None:
                        tmp_deckData_this = '::%s::%s' % (str(checkData['Weight']), tmp_deckData_this)
                    deckData.append(tmp_deckData_this)
        if len(deckData) > 0:
            res[obj_Deck_this_name] = deckData
    return res


def initYamlDeckData(data: dict, deckName=None):
    name = deckName
    includes = ['default']
    default = None
    keyList = ['name', 'author', 'version', 'command', 'desc', 'includes']
    res = {}
    if name is None and 'name' in data:
        name = data['name']
    if 'includes' in data:
        includes = data['includes']
    if 'default' in data:
        default = data['default']
    if 'default' not in includes:
        includes.append('default')
    if None not in [name, includes, default]:
        for key in data:
            keyNew = '%s:%s' % (name, key)
            dataNew = []
            if key not in keyList:
                if not isinstance(data[key], list):
                    raise ValueError('YAML 牌堆条目应为列表')
                for dataThis in data[key]:
                    dataThisNew = str(dataThis)
                    dataThisNew = re.sub(r'\{%(.+?)\}', lambda m: '{_' + name + ':' + m[1] + '}', dataThisNew)
                    dataThisNew = re.sub(r'\{\$(.+?)\}', lambda m: '{%_' + name + ':' + m[1] + '}', dataThisNew)
                    for keyIncThis in includes:
                        keyIncThisNew = '%s:%s' % (name, keyIncThis)
                        dataThisNew = dataThisNew.replace('{_%s}' % keyIncThisNew, '{%s}' % keyIncThisNew)
                        dataThisNew = dataThisNew.replace('{%%_%s}' % keyIncThisNew, '{%%%s}' % keyIncThisNew)
                    dataNew.append(dataThisNew)
                if key in includes:
                    res[keyNew] = dataNew
                else:
                    res['_%s' % keyNew] = dataNew
                if 'default' == key:
                    res[name] = dataNew
    return res


def getDrawDeck(key_str, bot_hash, count=1, valDict=None):
    dictTValue = OlivaDiceCore.msgCustom.dictTValue.copy()
    dictStrCustom = OlivaDiceCore.msgCustom.dictStrCustom
    tmp_reply_str = None

    # 应用重定向逻辑（仅用于牌堆数据，自定义回复不重定向）
    redirected_bot_hash = OlivaDiceCore.userConfig.getRedirectedBotHash(bot_hash)

    if bot_hash in OlivaDiceCore.msgCustom.dictStrCustomDict:
        dictStrCustom = OlivaDiceCore.msgCustom.dictStrCustomDict[bot_hash]
    if valDict is not None and 'dictTValue' in valDict:
        dictTValue = valDict['dictTValue']
    key_str_resolved = key_str
    if redirected_bot_hash in OlivaDiceCore.drawCardData.dictDeck:
        if key_str not in OlivaDiceCore.drawCardData.dictDeck[redirected_bot_hash]:
            key_str_resolved = resolveDrawDeckNameByIndex(key_str, bot_hash)
        if key_str_resolved in OlivaDiceCore.drawCardData.dictDeck[redirected_bot_hash]:
            if count >= 1 and count <= 10:
                tmp_for_list = range(count)
                tmp_card_list = []
                plugin_event = None
                if (
                    valDict is not None
                    and 'dictTValue' in valDict
                    and 'vValDict' in valDict['dictTValue']
                    and 'vPluginEvent' in valDict['dictTValue']['vValDict']
                ):
                    plugin_event = valDict['dictTValue']['vValDict']['vPluginEvent']
                for tmp_for_list_this in tmp_for_list:
                    tmp_draw_str = draw(key_str_resolved, bot_hash, mark_dict=None, plugin_event=plugin_event)
                    if tmp_draw_str is not None and type(tmp_draw_str) is str:
                        tmp_card_list.append(tmp_draw_str)
                dictTValue['tDrawDeckResult'] = '\n'.join(tmp_card_list)
                tmp_reply_str = OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strDrawDeck'], dictTValue)
                return tmp_reply_str
    tmp_recommend_list = []
    if OlivaDiceCore.console.getConsoleSwitchByHash('drawRecommendMode', bot_hash) == 1:
        tmp_recommend_list = getDeckRecommend(key_str_resolved, bot_hash)
    if type(tmp_recommend_list) is list:
        if len(tmp_recommend_list) > 0:
            tmp_recommend_str = '\n'.join([
                '[.draw %s]' % tmp_recommend_list_this for tmp_recommend_list_this in tmp_recommend_list
            ])
            dictTValue['tDrawDeckResult'] = tmp_recommend_str
            tmp_reply_str = OlivaDiceCore.msgCustomManager.formatReplySTR(
                dictStrCustom['strDrawDeckRecommend'], dictTValue
            )
        else:
            tmp_reply_str = OlivaDiceCore.msgCustomManager.formatReplySTR(
                dictStrCustom['strDrawDeckNotFound'], dictTValue
            )
    return tmp_reply_str


def getDeckRecommend(key_str: str, bot_hash: str):
    res = []
    tmp_RecommendRank_list = []

    # 应用重定向逻辑
    redirected_bot_hash = OlivaDiceCore.userConfig.getRedirectedBotHash(bot_hash)

    if redirected_bot_hash in OlivaDiceCore.drawCardData.dictDeck:
        for dictDeck_this in OlivaDiceCore.drawCardData.dictDeck[redirected_bot_hash]:
            tmp_RecommendRank_list.append([
                OlivaDiceCore.helpDoc.getRecommendRank(key_str, dictDeck_this),
                dictDeck_this,
            ])
        tmp_RecommendRank_list.sort(key=lambda x: x[0])
    tmp_count_max = min(8, len(tmp_RecommendRank_list))
    count = 0
    while count < tmp_count_max:
        if tmp_RecommendRank_list[count][0] < 1000:
            if len(tmp_RecommendRank_list[count][1]) < 25:
                if len(tmp_RecommendRank_list[count][1]) > 0 and tmp_RecommendRank_list[count][1][0] != '_':
                    res.append(tmp_RecommendRank_list[count][1])
        count += 1
    return res


def isVisibleDrawDeckName(deck_name):
    return type(deck_name) is str and len(deck_name) > 0 and not deck_name.startswith('_')


def getDrawDeckNameTable(bot_hash: str):
    res = []

    redirected_bot_hash = OlivaDiceCore.userConfig.getRedirectedBotHash(bot_hash)

    if redirected_bot_hash in OlivaDiceCore.drawCardData.dictDeck:
        deck_name_list = list(OlivaDiceCore.drawCardData.dictDeck[redirected_bot_hash].keys())
        res = [
            deck_name_list_this
            for deck_name_list_this in deck_name_list
            if isVisibleDrawDeckName(deck_name_list_this)
        ]
        # 按名称排序，保证数字索引映射稳定
        res.sort()

    return res


def resolveDrawDeckNameByIndex(key_str: str, bot_hash: str):
    res = key_str

    if type(key_str) is str and key_str.isdecimal():
        key_index = int(key_str)
        if key_index >= 1:
            deck_name_table = getDrawDeckNameTable(bot_hash)
            if key_index <= len(deck_name_table):
                res = deck_name_table[key_index - 1]

    return res


def draw(
    key_str: str,
    bot_hash: str,
    flag_need_give_back: bool = True,
    mark_dict: 'dict|None' = None,
    plugin_event: 'OlivOS.API.Event|None' = None,
    _depth: int = 0,
    _budget: 'list|None' = None,
):
    if _depth > _MAX_DRAW_DEPTH:
        return None
    if _budget is None:
        _budget = [_MAX_DRAW_CALLS]
    if _budget[0] <= 0:
        return None
    _budget[0] -= 1
    tmp_reply_str = None
    tmp_deck_this = []
    tmp_deck_this_len = 1
    tmp_deck_this_hit = 0

    # 应用重定向逻辑
    redirected_bot_hash = OlivaDiceCore.userConfig.getRedirectedBotHash(bot_hash)

    decks = OlivaDiceCore.drawCardData.dictDeck.get(redirected_bot_hash)
    if decks is not None:
        if key_str in decks:
            tmp_mark_dict = {} if mark_dict is None else mark_dict
            if not tmp_mark_dict.get(key_str):
                tmp_mark_dict[key_str] = initCloneDeckList(decks[key_str])
            tmp_deck_this = tmp_mark_dict[key_str]
            if type(tmp_deck_this) is list:
                tmp_deck_this_len = len(tmp_deck_this)
                if tmp_deck_this_len > 0:
                    tmp_deck_this_hit = random.randint(0, tmp_deck_this_len - 1)
                    tmp_reply_str = tmp_deck_this[tmp_deck_this_hit]
                    if not flag_need_give_back:
                        tmp_deck_this.pop(tmp_deck_this_hit)
                    flag_need_roll = True
                    tmp_mark_left = -1
                    tmp_mark_right = -1
                    tmp_base_offset = 0
                    tmp_reply_str_2 = tmp_reply_str
                    tmp_reply_str = ''
                    while flag_need_roll:
                        tmp_reply_str_1 = None
                        tmp_mark_left = tmp_reply_str_2.find('{', tmp_base_offset)
                        flag_need_give_back_2 = False
                        if tmp_mark_left != -1:
                            tmp_mark_right = tmp_reply_str_2.find('}', tmp_mark_left)
                        if tmp_mark_left != -1 and tmp_mark_right != -1:
                            tmp_reply_str += tmp_reply_str_2[tmp_base_offset:tmp_mark_left]
                            if tmp_mark_right - tmp_mark_left > 2:
                                if tmp_reply_str_2[tmp_mark_left + 1] == '%':
                                    tmp_reply_str_1 = tmp_reply_str_2[tmp_mark_left + 2 : tmp_mark_right]
                                    flag_need_give_back_2 = True
                                else:
                                    tmp_reply_str_1 = tmp_reply_str_2[tmp_mark_left + 1 : tmp_mark_right]
                            else:
                                tmp_reply_str_1 = tmp_reply_str_2[tmp_mark_left + 1 : tmp_mark_right]
                            tmp_reply_str_1 = draw(
                                tmp_reply_str_1,
                                bot_hash,
                                flag_need_give_back_2,
                                tmp_mark_dict,
                                plugin_event=plugin_event,
                                _depth=_depth + 1,
                                _budget=_budget,
                            )
                            if tmp_reply_str_1 is not None:
                                tmp_reply_str += tmp_reply_str_1
                            else:
                                tmp_reply_str += tmp_reply_str_2[tmp_mark_left : tmp_mark_right + 1]
                            tmp_base_offset = tmp_mark_right + 1
                        else:
                            tmp_reply_str += tmp_reply_str_2[tmp_base_offset:]
                            flag_need_roll = False
                        tmp_mark_left = -1
                        tmp_mark_right = -1
                    flag_need_roll = True
                    tmp_mark_left = -1
                    tmp_mark_right = -1
                    tmp_base_offset = 0
                    tmp_reply_str_2 = tmp_reply_str
                    tmp_reply_str = ''
                    while flag_need_roll:
                        tmp_reply_str_1 = None
                        tmp_mark_left = tmp_reply_str_2.find('[', tmp_base_offset)
                        flag_need_give_back_2 = False
                        if tmp_mark_left != -1:
                            tmp_mark_right = tmp_reply_str_2.find(']', tmp_mark_left)
                        if tmp_mark_left != -1 and tmp_mark_right != -1:
                            tmp_reply_str += tmp_reply_str_2[tmp_base_offset:tmp_mark_left]
                            tmp_reply_str_1 = tmp_reply_str_2[tmp_mark_left + 1 : tmp_mark_right]
                            tmp_rd = OlivaDiceCore.onedice.RD(tmp_reply_str_1)
                            tmp_rd.roll()
                            if tmp_rd.resError is None:
                                tmp_reply_str += str(tmp_rd.resInt)
                            else:
                                tmp_reply_str += tmp_reply_str_2[tmp_mark_left : tmp_mark_right + 1]
                            tmp_base_offset = tmp_mark_right + 1
                        else:
                            tmp_reply_str += tmp_reply_str_2[tmp_base_offset:]
                            flag_need_roll = False
                        tmp_mark_left = -1
                        tmp_mark_right = -1
    if _depth == 0:
        dictTValue = {}
        if tmp_reply_str is not None and plugin_event is not None:
            tmp_reply_str = OlivaDiceCore.crossHook.dictHookFunc['drawFormatHook'](tmp_reply_str, plugin_event)
            dictTValue = dictTValueGet(plugin_event)
        if tmp_reply_str is not None and type(tmp_reply_str) is str:
            tmp_reply_str = reMappingDrawFormat(tmp_reply_str)
            if dictTValue is not None:
                tmp_reply_str = OlivaDiceCore.msgCustomManager.formatReplySTR(
                    tmp_reply_str, dictTValue, flagCross=False, flagSplit=False
                )
    return tmp_reply_str


def dictTValueGet(plugin_event):
    res = {}
    if 'name' in plugin_event.data.sender:
        res['tName'] = plugin_event.data.sender['name']
    return res


def initCloneDeckList(src_deck):
    res_deck = []
    for src_deck_this in src_deck:
        tmp_mark_left = -1
        tmp_mark_right = -1
        tmp_reply_str_1 = None
        tmp_reply_str_2 = src_deck_this
        if len(tmp_reply_str_2) > 4:
            if tmp_reply_str_2[:2] == '::':
                tmp_mark_left = 0
            if tmp_mark_left != -1:
                tmp_mark_right = tmp_reply_str_2.find('::', 2)
        if tmp_mark_left != -1 and tmp_mark_right != -1:
            tmp_reply_str_1 = tmp_reply_str_2[tmp_mark_left + 2 : tmp_mark_right]
            if len(tmp_reply_str_1) > 3 and tmp_reply_str_1[0] == '[' and tmp_reply_str_1[-1] == ']':
                tmp_reply_str_1 = tmp_reply_str_1[1:-1]
                tmp_rd = OlivaDiceCore.onedice.RD(tmp_reply_str_1)
                tmp_rd.roll()
                if tmp_rd.resError is None:
                    if tmp_rd.resInt > 0:
                        if tmp_mark_right + 2 < len(tmp_reply_str_2):
                            remain = _MAX_DECK_TOTAL_ITEMS - len(res_deck)
                            weight = min(tmp_rd.resInt, _MAX_DECK_WEIGHT, max(0, remain))
                            if weight > 0:
                                res_deck += [tmp_reply_str_2[tmp_mark_right + 2 :]] * weight
                else:
                    if len(res_deck) < _MAX_DECK_TOTAL_ITEMS:
                        res_deck += [src_deck_this]
            elif tmp_reply_str_1.isdigit():
                if tmp_mark_right + 2 < len(tmp_reply_str_2):
                    remain = _MAX_DECK_TOTAL_ITEMS - len(res_deck)
                    weight = min(int(tmp_reply_str_1), _MAX_DECK_WEIGHT, max(0, remain))
                    if weight > 0:
                        res_deck += [tmp_reply_str_2[tmp_mark_right + 2 :]] * weight
                else:
                    if len(res_deck) < _MAX_DECK_TOTAL_ITEMS:
                        res_deck += [src_deck_this]
            else:
                if len(res_deck) < _MAX_DECK_TOTAL_ITEMS:
                    res_deck += [src_deck_this]
        else:
            if len(res_deck) < _MAX_DECK_TOTAL_ITEMS:
                res_deck += [src_deck_this]
    return res_deck


def releaseDir(dir_path):
    if not os.path.exists(dir_path):
        os.makedirs(dir_path)
