r"""
_______________________    _________________________________________
__  __ \__  /____  _/_ |  / /__    |__  __ \___  _/_  ____/__  ____/
_  / / /_  /  __  / __ | / /__  /| |_  / / /__  / _  /    __  __/
/ /_/ /_  /____/ /  __ |/ / _  ___ |  /_/ /__/ /  / /___  _  /___
\____/ /_____/___/  _____/  /_/  |_/_____/ /___/  \____/  /_____/

@File      :   censorDFA.py
@Author    :   lunzhiPenxil仑质
@Contact   :   lunzhipenxil@gmail.com
@License   :   AGPL
@Copyright :   (C) 2022-2026, lunzhiPenxil
@Desc      :   一个基于DFA算法实现的高性能敏感词解析库
"""

import json

defautDFANode = {'_is_end': True}


def loadListFromFile(path):
    res = []
    try:
        with open(path, 'r', encoding='utf-8') as fileObj:
            res = fileObj.read().replace('\r\n', '\n').split('\n')
    except Exception:
        res = []
    return res


minMatchType = 'MIN'  # 最小匹配规则
maxMatchType = 'MAX'  # 最大匹配规则


class DFA(object):
    def __init__(self, textList: list):
        self.data = {}
        self._initDFAFromList(textList)

    def _initDFAFromList(self, textList: list):
        self.data = defautDFANode.copy()
        self.loadl(textList)
        return self.data

    def loadl(self, textList: list):
        for textThis in textList:
            if not isinstance(textThis, str) or textThis == '':
                continue
            res_this = self.data
            for textThis_i in textThis:
                child = res_this.get(textThis_i)
                if child is None:
                    res_this.pop('_is_end', None)
                    child = res_this[textThis_i] = defautDFANode.copy()
                res_this = child
            res_this['_is_break'] = True
        return self.data

    def dumpf(self, path: str, indent=None):
        DFAObj = self.data
        with open(path, 'w', encoding='utf-8') as fileObj:
            fileObj.write(json.dumps(DFAObj, ensure_ascii=False, indent=indent))

    def dumps(self, indent=None):
        DFAObj = self.data
        return json.dumps(DFAObj, ensure_ascii=False, indent=indent)

    def _findByOffset(self, rawData: str, offset: int):
        res = []
        DFAData = self.data
        matchData = ''
        for i in range(offset, len(rawData)):
            ch = rawData[i]
            child = DFAData.get(ch)
            if child is None or ch in ('_is_end', '_is_break'):
                break
            matchData += ch
            DFAData = child
            if DFAData.get('_is_break') is True:
                res.append(matchData)
            if DFAData.get('_is_end') is True:
                break
        return res

    def find(self, rawData: str, mode=maxMatchType):
        res = []
        seen = set()
        for i in range(len(rawData)):
            res_this = self._findByOffset(rawData, i)
            for res_this_this in res_this:
                if res_this_this and res_this_this not in seen:
                    seen.add(res_this_this)
                    res.append(res_this_this)
        flagReverse = mode == maxMatchType
        res.sort(key=lambda x: len(x), reverse=flagReverse)
        return res

    def doReplace(self, inData: str, replaceMark: str = '*', mode=maxMatchType):
        if not inData or not self.data or self.data.get('_is_end') is True:
            return inData
        spans = []
        data_len = len(inData)
        i = 0
        while i < data_len:
            node = self.data
            matched_end = -1
            for j in range(i, data_len):
                ch = inData[j]
                child = node.get(ch)
                if child is None or ch in ('_is_end', '_is_break'):
                    break
                node = child
                if node.get('_is_break') is True:
                    matched_end = j + 1
                    if mode == minMatchType:
                        break
                if node.get('_is_end') is True:
                    break
            if matched_end != -1:
                spans.append((i, matched_end))
                i = matched_end
            else:
                i += 1
        if not spans:
            return inData
        parts = []
        cursor = 0
        for start, end in spans:
            if start > cursor:
                parts.append(inData[cursor:start])
            parts.append(replaceMark * (end - start))
            cursor = end
        if cursor < data_len:
            parts.append(inData[cursor:])
        return ''.join(parts)
