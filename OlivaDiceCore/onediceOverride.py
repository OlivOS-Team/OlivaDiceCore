# -*- encoding: utf-8 -*-
r"""
   ____  _   ____________  ________________
  / __ \/ | / / ____/ __ \/  _/ ____/ ____/
 / / / /  |/ / __/ / / / // // /   / __/
/ /_/ / /|  / /___/ /_/ // // /___/ /___
\____/_/ |_/_____/_____/___/\____/_____/

@File      :   onediceOverride.py
@Author    :   lunzhiPenxil仑质
@Contact   :   lunzhipenxil@gmail.com
@License   :   AGPL
@Copyright :   (C) 2020-2026, OlivOS-Team
@Desc      :   None
"""

import random
import threading
import time
import requests as req
import json

import OlivaDiceCore

# random_default_mode = 'default'
random_default_mode = 'real'
# random_default_mode = 'real_full'

rng = None
_rngLock = threading.Lock()
_realRetryAfter = 0.0
_REAL_RETRY_COOLDOWN = 60.0
_RANDOM_ORG_MIN = -1000000000
_RANDOM_ORG_MAX = 1000000000
_RANDOM_ORG_RANGE = _RANDOM_ORG_MAX - _RANDOM_ORG_MIN + 1

dictRuleOperationPriority = {'DX3': {'dx': 7, 'DX': 7}}

dictRuleOperationMapping = {'DX3': {'dx': 'c', 'a': 'c'}}

OlivaDiceCore.onedice.dictRuleOperationPriority = dictRuleOperationPriority
OlivaDiceCore.onedice.dictRuleOperationMapping = dictRuleOperationMapping

dictRandomInt = {'default': []}


def get_data_from_random_org(count: int = 1000, nMin: int = -1000000000, nMax: int = 1000000000):
    send_url = (
        'https://www.random.org/integers/'
        f'?num={count}&min={nMin}&max={nMax}&col=1&base=10&format=plain&rnd=new'
    )
    headers = {
        'User-Agent': OlivaDiceCore.data.bot_version_short_header,
    }
    msg_res = req.request('GET', send_url, headers=headers, timeout=4)
    if msg_res.status_code != 200:
        return None
    res = [line.strip() for line in str(msg_res.text).splitlines() if line.strip()]
    if len(res) < count:
        return None
    return res


def initOnedice(bot_info_dict=None):
    global random_default_mode, _realRetryAfter
    if bot_info_dict is None:
        bot_info_dict = OlivaDiceCore.data.global_Proc.Proc_data['bot_info_dict']
    # 骰子引擎全局共享；最后一个要求本地随机的账号关闭开关时才恢复真实随机。
    local = any(OlivaDiceCore.console.getConsoleSwitchByHash('randomMode', bot) == 1 for bot in bot_info_dict)
    with _rngLock:
        random_default_mode = 'default' if local else 'real'
        _realRetryAfter = 0.0


def _parse_random_org_int(raw):
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text:
        return None
    if text[0] == '-':
        if len(text) < 2 or not text[1:].isdigit():
            return None
    elif not text.isdigit():
        return None
    val = int(text)
    if val < _RANDOM_ORG_MIN or val > _RANDOM_ORG_MAX:
        return None
    return val


class RD(OlivaDiceCore.onedice.RD):
    def random(self, nMin: int, nMax: int, mode: 'str|None' = None):
        global rng, _realRetryAfter
        if mode is None:
            mode = random_default_mode
        res = None
        if mode == 'real':
            local_rng = None
            need_fetch = False
            now = time.monotonic()
            with _rngLock:
                local_rng = rng
                if local_rng is None and now >= _realRetryAfter:
                    need_fetch = True
            if need_fetch:
                fetched_rng = None
                try:
                    tmp_random_int_list = get_data_from_random_org(count=32, nMin=0, nMax=255)
                    if tmp_random_int_list is not None:
                        seed_bytes = bytes(int(x) for x in tmp_random_int_list[:32])
                        fetched_rng = random.Random(seed_bytes)
                except Exception:
                    fetched_rng = None
                with _rngLock:
                    if fetched_rng is not None:
                        if rng is None:
                            rng = fetched_rng
                        local_rng = rng
                        _realRetryAfter = 0.0
                    else:
                        _realRetryAfter = time.monotonic() + _REAL_RETRY_COOLDOWN
                        local_rng = rng
            if local_rng is not None:
                with _rngLock:
                    res = local_rng.randint(nMin, nMax)
        elif mode == 'real_full':
            span = nMax - nMin + 1
            if span <= 0:
                span = 1
            # 拒绝采样消除取模偏差；超出源区间范围时回退系统随机
            if span <= _RANDOM_ORG_RANGE:
                limit = (_RANDOM_ORG_RANGE // span) * span
                for _ in range(16):
                    raw_val = None
                    need_fetch = False
                    now = time.monotonic()
                    with _rngLock:
                        if dictRandomInt['default']:
                            raw_val = dictRandomInt['default'].pop()
                        elif now >= _realRetryAfter:
                            need_fetch = True
                    if need_fetch:
                        fetched = None
                        try:
                            fetched = get_data_from_random_org()
                        except Exception:
                            fetched = None
                        with _rngLock:
                            if fetched:
                                dictRandomInt['default'] = fetched
                                _realRetryAfter = 0.0
                                raw_val = dictRandomInt['default'].pop()
                            else:
                                _realRetryAfter = time.monotonic() + _REAL_RETRY_COOLDOWN
                    if raw_val is None:
                        break
                    parsed = _parse_random_org_int(raw_val)
                    if parsed is None:
                        continue
                    shifted = parsed - _RANDOM_ORG_MIN
                    if shifted < limit:
                        res = (shifted % span) + nMin
                        break
        else:
            mode = 'default'
        if res is None or mode == 'default':
            res = random.randint(nMin, nMax)
        return res


OlivaDiceCore.onedice.RD = RD


def saveRDDataUser(
    data: OlivaDiceCore.onedice.RD, botHash: str, userId: str, platform: str, skillValue: 'None|int' = None
):
    if data.resError is None:
        OlivaDiceCore.userConfig.setUserConfigByKey(
            userConfigKey='RDRecord',
            userConfigValue=data.resDetailData,
            botHash=botHash,
            userId=userId,
            userType='user',
            platform=platform,
        )
        OlivaDiceCore.userConfig.setUserConfigByKey(
            userConfigKey='RDRecordRaw',
            userConfigValue=data.originDataRaw,
            botHash=botHash,
            userId=userId,
            userType='user',
            platform=platform,
        )
        tmp_resInt = data.resInt
        if data.resMetaTupleEnable and len(data.resMetaTuple) > 0:
            tmp_resInt = data.resMetaTuple
        OlivaDiceCore.userConfig.setUserConfigByKey(
            userConfigKey='RDRecordInt',
            userConfigValue=tmp_resInt,
            botHash=botHash,
            userId=userId,
            userType='user',
            platform=platform,
        )
        OlivaDiceCore.userConfig.setUserConfigByKey(
            userConfigKey='RDRecordSkillInt',
            userConfigValue=skillValue,
            botHash=botHash,
            userId=userId,
            userType='user',
            platform=platform,
        )
        OlivaDiceCore.userConfig.writeUserConfigByUserHash(
            userHash=OlivaDiceCore.userConfig.getUserHash(userId=userId, userType='user', platform=platform)
        )


# getRDDataUser
def getRDDataUser(botHash: str, userId: str, platform: str):
    res = getRDDataUserByHash(
        botHash=botHash,
        userHash=OlivaDiceCore.userConfig.getUserHash(userId=userId, userType='user', platform=platform),
    )
    return res


def getRDDataUserByHash(botHash: str, userHash: str):
    res = OlivaDiceCore.userConfig.getUserConfigByKeyWithHash(
        userConfigKey='RDRecord', botHash=botHash, userHash=userHash
    )
    return res


# getRDDataRawUser
def getRDDataRawUser(botHash: str, userId: str, platform: str):
    res = getRDDataRawUserByHash(
        botHash=botHash,
        userHash=OlivaDiceCore.userConfig.getUserHash(userId=userId, userType='user', platform=platform),
    )
    return res


def getRDDataRawUserByHash(botHash: str, userHash: str):
    res = OlivaDiceCore.userConfig.getUserConfigByKeyWithHash(
        userConfigKey='RDRecordRaw', botHash=botHash, userHash=userHash
    )
    return res


# getRDDataIntUser
def getRDDataIntUser(botHash: str, userId: str, platform: str):
    res = getRDDataIntUserByHash(
        botHash=botHash,
        userHash=OlivaDiceCore.userConfig.getUserHash(userId=userId, userType='user', platform=platform),
    )
    return res


def getRDDataIntUserByHash(botHash: str, userHash: str):
    res = OlivaDiceCore.userConfig.getUserConfigByKeyWithHash(
        userConfigKey='RDRecordInt', botHash=botHash, userHash=userHash
    )
    return res


# format
dictFormatMappingMode = {'默认': 'default', '美化': 'pretty', '无限': 'ww', '双重十字': 'dx', '短': 'short'}


def RDDataFormat(data: 'list|None', mode: str = 'default'):
    res = None
    mode_real = mode
    if mode in dictFormatMappingMode:
        mode_real = dictFormatMappingMode[mode]
    if data is not None and type(data) is list:
        if mode_real == 'debug':
            res = RDDataFormat_debug(data)
        elif mode_real == 'default':
            res = RDDataFormat_default(data)
        elif mode_real == 'pretty':
            res = RDDataFormat_default(data, 'pretty')
        elif mode_real == 'dx':
            res = RDDataFormat_default(data, 'dx')
        elif mode_real == 'ww':
            res = RDDataFormat_default(data, 'ww')
        elif mode_real == 'short':
            res = RDDataFormat_short(data)
    return res


def RDDataFormat_debug(data: list):
    res = str(data)
    try:
        res = json.dumps(data, ensure_ascii=False, indent=4)
    except Exception:
        pass
    return res


def RDDataFormat_default_is1step(data: list):
    res = False
    if len(data) == 1 and type(data[0]) is dict:
        if 'key' in data[0] and type(data[0]['key']) is dict:
            if (
                ('op' in data[0]['key'] and type(data[0]['key']['op']) is str and data[0]['key']['op'] == 'd')
                and ('l' in data[0]['key'] and type(data[0]['key']['l']) is int)
                and ('r' in data[0]['key'] and type(data[0]['key']['r']) is int)
                and ('v' in data[0]['key'] and type(data[0]['key']['v']) is dict)
            ):
                if data[0]['key']['l'] == 1:
                    res = 1
                else:
                    res = 2
                for v_this in data[0]['key']['v']:
                    if data[0]['key']['v'][v_this] is not None:
                        res = False
    elif len(data) == 3:
        if (
            (
                type(data[0]) is dict
                and ('key' in data[0] and type(data[0]['key']) is dict)
                and ('op' in data[0]['key'] and type(data[0]['key']['op']) is str and data[0]['key']['op'] == 'd')
                and ('l' in data[0]['key'] and type(data[0]['key']['l']) is int)
                and ('r' in data[0]['key'] and type(data[0]['key']['r']) is int)
                and ('v' in data[0]['key'] and type(data[0]['key']['v']) is dict)
            )
            and (
                type(data[1]) is dict
                and ('op' in data[1] and type(data[1]['op']) is str and data[1]['op'] in ['+', '-', '*', '/'])
            )
            and (type(data[2]) is int)
        ):
            res = 3
            for v_this in data[0]['key']['v']:
                if data[0]['key']['v'][v_this] is not None:
                    res = False
    return res


def RDDataFormat_default_1step(data: list):
    res = None
    res_1step = RDDataFormat_default_is1step(data)
    if res_1step is not False:
        if res_1step in [1, 2]:
            res = '%dD%d' % (data[0]['key']['l'], data[0]['key']['r'])
        elif res_1step == 3:
            res = '%dD%d%s%d' % (data[0]['key']['l'], data[0]['key']['r'], data[1]['op'], data[2])
    return res


def RDDataFormat_default(data: list, mode='default'):
    if data is None:
        return ''
    if type(data) is not list:
        data = [data]
    res = ''
    for data_this in data:
        if type(data_this) in (int, float):
            res += str(data_this)
        elif str == type(data_this):
            res += data_this
        elif dict == type(data_this):
            if 'op' in data_this:
                if data_this['op'] in ['(', ')', '+', '-', '*', '/', '^', '<', '>']:
                    res += data_this['op']
                elif data_this['op'] in ['[']:
                    if len(data) > 1:
                        if 'v' in data_this:
                            res += '[%s]' % ', '.join([str(data_this) for data_this in data_this['v']])
                        else:
                            res += '[多元组]'
            elif 'key' in data_this and 'result' in data_this:
                if checkRDdataNodeKeyOP(data_this, 'd'):
                    if checkRDdataNodeKeyVActive(data_this, 'k') or checkRDdataNodeKeyVActive(data_this, 'q'):
                        if checkRDdataNodeResult(data_this, 0):
                            res += '{%s}' % (', '.join(getRDdataNodeResultListStr(data_this, 0)))
                        if checkRDdataNodeResult(data_this, 1):
                            res += '[%s]' % ('+'.join(getRDdataNodeResultListStr(data_this, 1)))
                        if checkRDdataNodeResult(data_this, 2):
                            res += '(%s)' % (', '.join(getRDdataNodeResultListStr(data_this, 2)))
                    elif checkRDdataNodeKeyVActive(data_this, 'b') or checkRDdataNodeKeyVActive(data_this, 'p'):
                        if checkRDdataNodeResult(data_this, 0):
                            tmp_data_this_list = []
                            for data_this_this in data_this['result'][0]:
                                if type(data_this_this) is list and len(data_this_this) == 1:
                                    tmp_data_this_list.append(RDDataFormat_default(data_this_this))
                            if mode == 'pretty':
                                res += '{\n%s\n}' % (',\n'.join(tmp_data_this_list))
                            else:
                                res += '{%s}' % (', '.join(tmp_data_this_list))
                        if checkRDdataNodeResult(data_this, 1):
                            res += '[%s]' % ('+'.join(getRDdataNodeResultListStr(data_this, 1)))
                        if checkRDdataNodeResult(data_this, 2):
                            res += '(%s)' % (', '.join(getRDdataNodeResultListStr(data_this, 2)))
                    else:
                        if checkRDdataNodeResult(data_this, 0):
                            res += '{%s}' % ('+'.join(getRDdataNodeResultListStr(data_this, 0)))
                        if checkRDdataNodeResult(data_this, 0) and checkRDdataNodeResult(data_this, 2):
                            if ' - '.join(getRDdataNodeResultListStr(data_this, 0)) != ' - '.join(
                                getRDdataNodeResultListStr(data_this, 2)
                            ):
                                res += '(%s)' % (', '.join(getRDdataNodeResultListStr(data_this, 2)))
                        elif checkRDdataNodeResult(data_this, 2):
                            res += '(%s)' % (', '.join(getRDdataNodeResultListStr(data_this, 2)))
                elif checkRDdataNodeKeyOP(data_this, 'a'):
                    if checkRDdataNodeResult(data_this, 0):
                        if mode in ['dx', 'ww']:
                            count = 0
                            tmp_data_this_list_0 = []
                            for data_this_this_0 in data_this['result'][0]:
                                tmp_data_this_list_0.append(
                                    '{%s}(%s)'
                                    % (
                                        ', '.join([
                                            RDDataFormat_default_getMark(data_this_this_0_this)
                                            for data_this_this_0_this in data_this_this_0
                                        ]),
                                        str(data_this['result'][1][count])
                                        if len(data_this['result'][1]) > count
                                        else str(0),
                                    )
                                )
                                count += 1
                        else:
                            tmp_data_this_list_0 = [
                                '{%s}'
                                % (
                                    ', '.join([
                                        RDDataFormat_default_getMark(data_this_this_0_this)
                                        for data_this_this_0_this in data_this_this_0
                                    ])
                                )
                                for data_this_this_0 in data_this['result'][0]
                            ]
                        if mode in ['dx', 'ww']:
                            res += '{轮数: %s\n%s\n}' % (
                                str(len(data_this['result'][0])),
                                '+\n'.join(tmp_data_this_list_0),
                            )
                        elif mode == 'pretty':
                            res += '{\n%s\n}' % (',\n'.join(tmp_data_this_list_0))
                        else:
                            res += '{%s}' % (', '.join(tmp_data_this_list_0))
                    if checkRDdataNodeResult(data_this, 1):
                        if mode in ['dx', 'ww']:
                            pass
                        else:
                            res += '[%s]' % ('+'.join(getRDdataNodeResultListStr(data_this, 1)))
                    if checkRDdataNodeResult(data_this, 2):
                        res += '(%s)' % (', '.join(getRDdataNodeResultListStr(data_this, 2)))
                elif checkRDdataNodeKeyOP(data_this, 'c'):
                    if checkRDdataNodeResult(data_this, 0):
                        tmp_data_this_list_0 = [
                            '{%s}'
                            % (
                                ', '.join([
                                    RDDataFormat_default_getMark(data_this_this_0_this)
                                    for data_this_this_0_this in data_this_this_0
                                ])
                            )
                            for data_this_this_0 in data_this['result'][0]
                        ]
                        if mode in ['dx', 'ww']:
                            res += '{轮数: %s\n%s\n}' % (
                                str(len(data_this['result'][0])),
                                ',\n'.join(tmp_data_this_list_0),
                            )
                        elif mode == 'pretty':
                            res += '{\n%s\n}' % (',\n'.join(tmp_data_this_list_0))
                        else:
                            res += '{%s}' % (', '.join(tmp_data_this_list_0))
                    if checkRDdataNodeResult(data_this, 1):
                        tmp_c_parts = getRDdataNodeResultListStr(data_this, 1)
                        if len(tmp_c_parts) == 3:
                            res += '[%s*%s+%s]' % tuple(tmp_c_parts)
                        else:
                            res += '[%s]' % '+'.join(tmp_c_parts)
                    if checkRDdataNodeResult(data_this, 2):
                        res += '(%s)' % (', '.join(getRDdataNodeResultListStr(data_this, 2)))
                elif checkRDdataNodeKeyOP(data_this, 'b'):
                    if checkRDdataNodeResult(data_this, 0):
                        tmp_data_this_list_1 = []
                        if checkRDdataNodeResult(data_this, 1):
                            tmp_data_this_list_1 = [
                                RDDataFormat_default_getMark(data_this_this_1)
                                for data_this_this_1 in data_this['result'][1]
                            ]
                        res += ''.join([
                            '{1D100=%s bonus:[%s]}' % (str(data_this_this_0), ', '.join(tmp_data_this_list_1))
                            for data_this_this_0 in data_this['result'][0]
                        ])
                    if checkRDdataNodeResult(data_this, 2):
                        res += '(%s)' % (', '.join(getRDdataNodeResultListStr(data_this, 2)))
                elif checkRDdataNodeKeyOP(data_this, 'p'):
                    if checkRDdataNodeResult(data_this, 0):
                        tmp_data_this_list_1 = []
                        if checkRDdataNodeResult(data_this, 1):
                            tmp_data_this_list_1 = [
                                RDDataFormat_default_getMark(data_this_this_1)
                                for data_this_this_1 in data_this['result'][1]
                            ]
                        res += ''.join([
                            '{1D100=%s punish:[%s]}' % (str(data_this_this_0), ', '.join(tmp_data_this_list_1))
                            for data_this_this_0 in data_this['result'][0]
                        ])
                    if checkRDdataNodeResult(data_this, 2):
                        res += '(%s)' % (', '.join(getRDdataNodeResultListStr(data_this, 2)))
                elif checkRDdataNodeKeyOP(data_this, 'f'):
                    if (
                        checkRDdataNodeResult(data_this, 0)
                        and checkRDdataNodeResult(data_this, 1)
                        and checkRDdataNodeResult(data_this, 2)
                    ):
                        tmp_data_this_list_0 = []
                        for data_this_this_0 in data_this['result'][0]:
                            if type(data_this_this_0) is int:
                                if data_this_this_0 > 0:
                                    tmp_data_this_list_0.append('+')
                                elif data_this_this_0 < 0:
                                    tmp_data_this_list_0.append('-')
                                else:
                                    tmp_data_this_list_0.append('0')
                        tmp_data_this_str_1 = ''
                        flag_first = True
                        for data_this_this_1 in data_this['result'][1]:
                            if type(data_this_this_1) is int:
                                if data_this_this_1 >= 0:
                                    if not flag_first:
                                        tmp_data_this_str_1 += '+'
                                tmp_data_this_str_1 += str(data_this_this_1)
                            flag_first = False
                        res += '{%s}[%s](%s)' % (
                            ' '.join(tmp_data_this_list_0),
                            tmp_data_this_str_1,
                            ', '.join(getRDdataNodeResultListStr(data_this, 2)),
                        )
                elif checkRDdataNodeKeyOP(data_this, '&'):
                    if (
                        checkRDdataNodeResult(data_this, 0)
                        and checkRDdataNodeResult(data_this, 1)
                        and checkRDdataNodeResult(data_this, 2)
                    ):
                        tmp_data_this_list = []
                        for data_this_this in data_this['result'][0]:
                            tmp_data_this_list.append(RDDataFormat_default(data_this_this))
                        res += '{%s}' % ('&'.join(tmp_data_this_list))
                        res += '[%s]' % ('&'.join(getRDdataNodeResultListStr(data_this, 1)))
                        res += '(%s)' % (', '.join(getRDdataNodeResultListStr(data_this, 2)))
                elif checkRDdataNodeKeyOP(data_this, '|'):
                    if (
                        checkRDdataNodeResult(data_this, 0)
                        and checkRDdataNodeResult(data_this, 1)
                        and checkRDdataNodeResult(data_this, 2)
                    ):
                        tmp_data_this_list = []
                        for data_this_this in data_this['result'][0]:
                            if type(data_this_this) is list and len(data_this_this) == 1:
                                tmp_data_this_list.append(RDDataFormat_default(data_this_this))
                        res += '{%s}' % ('|'.join(tmp_data_this_list))
                        res += '[%s]' % ('|'.join(getRDdataNodeResultListStr(data_this, 1)))
                        res += '(%s)' % (', '.join(getRDdataNodeResultListStr(data_this, 2)))
                elif checkRDdataNodeKeyOP(data_this, '?'):
                    if checkRDdataNodeKeyVActive(data_this, ':'):
                        if checkRDdataNodeResult(data_this, 0):
                            if len(data_this['result'][0]) >= 3:
                                res += '{%s?%s:%s}' % (
                                    RDDataFormat_default(data_this['result'][0][0]),
                                    RDDataFormat_default(data_this['result'][0][1]),
                                    RDDataFormat_default(data_this['result'][0][2]),
                                )
                        if checkRDdataNodeResult(data_this, 2):
                            res += '(%s)' % (', '.join(getRDdataNodeResultListStr(data_this, 2)))
                    else:
                        if checkRDdataNodeResult(data_this, 0):
                            if len(data_this['result'][0]) >= 1:
                                res += '{%s?}' % (RDDataFormat_default(data_this['result'][0][0]))
                        if checkRDdataNodeResult(data_this, 1):
                            res += '[%s?]' % (' '.join(getRDdataNodeResultListStr(data_this, 1)))
                        if checkRDdataNodeResult(data_this, 2):
                            res += '(%s)' % (', '.join(getRDdataNodeResultListStr(data_this, 2)))
                elif (
                    (checkRDdataNodeKeyOP(data_this, 'kh'))
                    or (checkRDdataNodeKeyOP(data_this, 'kl'))
                    or (checkRDdataNodeKeyOP(data_this, 'dh'))
                    or (checkRDdataNodeKeyOP(data_this, 'dl'))
                    or (checkRDdataNodeKeyOP(data_this, 'max'))
                    or (checkRDdataNodeKeyOP(data_this, 'min'))
                ):
                    if (
                        checkRDdataNodeResult(data_this, 0)
                        and checkRDdataNodeResult(data_this, 1)
                        and checkRDdataNodeResult(data_this, 2)
                    ):
                        res_list_this = []
                        if len(data_this['result'][0]) == len(data_this['result'][1]):
                            for data_i in range(len(data_this['result'][0])):
                                try:
                                    if int(data_this['result'][1][data_i]) == data_this['result'][0][data_i]:
                                        res_list_this.append(str(data_this['result'][0][data_i]))
                                    else:
                                        raise Exception('not int')
                                except Exception:
                                    res_list_this.append(
                                        '%s = %s'
                                        % (str(data_this['result'][1][data_i]), str(data_this['result'][0][data_i]))
                                    )
                                if (checkRDdataNodeKeyOP(data_this, 'kh')) or (checkRDdataNodeKeyOP(data_this, 'kl')):
                                    if data_i + 1 == len(data_this['result'][2]):
                                        res_list_this.append(' <| ')
                                    else:
                                        res_list_this.append(', ')
                                elif (checkRDdataNodeKeyOP(data_this, 'dh')) or (checkRDdataNodeKeyOP(data_this, 'dl')):
                                    if data_i + 1 == len(data_this['result'][0]) - len(data_this['result'][2]):
                                        res_list_this.append(' |> ')
                                    else:
                                        res_list_this.append(', ')
                                else:
                                    res_list_this.append(', ')
                            res_list_this.pop()
                        else:
                            res_list_this = getRDdataNodeResultListStr(data_this, 0)
                        res += '{%s}' % (''.join(res_list_this))
                    elif checkRDdataNodeResult(data_this, 0):
                        res_list_this = getRDdataNodeResultListStr(data_this, 0)
                        res += '{%s}' % (', '.join(getRDdataNodeResultListStr(data_this, 0)))
                elif checkRDdataNodeKeyOP(data_this, 'sp'):
                    if checkRDdataNodeResult(data_this, 2):
                        res_list_this = getRDdataNodeResultListStr(data_this, 2)
                        res += '{%s}' % (', '.join(getRDdataNodeResultListStr(data_this, 2)))
                elif checkRDdataNodeKeyOP(data_this, 'tp'):
                    if checkRDdataNodeResult(data_this, 0):
                        res_list_this = getRDdataNodeResultListStr(data_this, 0)
                        res += '{%s}' % (', '.join(getRDdataNodeResultListStr(data_this, 0)))
                elif checkRDdataNodeKeyOP(data_this, 'lp'):
                    if checkRDdataNodeResult(data_this, 0):
                        res += '{%s}' % (':'.join(getRDdataNodeResultListStr(data_this, 0)))
                    res += 'lp'
                    if checkRDdataNodeResult(data_this, 1):
                        res += '{%s}' % (', '.join(getRDdataNodeResultListStr(data_this, 1)))
    if '' == res:
        res = None
    return res


def RDDataFormat_default_getMark(data: 'int|dict'):
    res = ''
    if type(data) is int:
        res = str(data)
    elif type(data) is dict:
        if 'op' in data and 'v' in data:
            if data['op'] == 'mark01':
                res = '[%s]' % RDDataFormat_default_getMark(data['v'])
            elif data['op'] == 'mark02':
                res = '<%s>' % RDDataFormat_default_getMark(data['v'])
    return res


def RDDataFormat_short(data: list):
    res = ''
    for data_this in data:
        if int == type(data_this):
            res += str(data_this)
        elif str == type(data_this):
            res += data_this
        elif dict == type(data_this):
            if 'op' in data_this:
                if data_this['op'] in ['(', ')', '+', '-', '*', '/', '^', '<', '>']:
                    res += data_this['op']
                elif data_this['op'] in ['[']:
                    if len(data) > 1:
                        if 'v' in data_this:
                            res += '[%s]' % ', '.join([str(data_this) for data_this in data_this['v']])
                        else:
                            res += '[多元组]'
            elif 'key' in data_this and 'result' in data_this:
                if checkRDdataNodeResult(data_this, 2):
                    res += '%s' % (', '.join(getRDdataNodeResultListStr(data_this, 2)))
                elif 'op' in data_this['key'] and data_this['key']['op'] == 'lp':
                    res += '[循环]'
    return res


def checkRDdataNodeResult(data: dict, offset: int):
    return 'result' in data and len(data['result']) > offset and len(data['result'][offset]) > 0


def checkRDdataNodeKeyOP(data: dict, key: str):
    return 'key' in data and 'op' in data['key'] and key == data['key']['op']


def checkRDdataNodeKeyV(data: dict, key: str):
    return 'key' in data and 'v' in data['key'] and key in data['key']['v']


def checkRDdataNodeKeyVActive(data: dict, key: str):
    return 'key' in data and 'v' in data['key'] and key in data['key']['v'] and data['key']['v'][key] is not None


def getRDdataNodeResultListStr(data: dict, offset: int, callback=None):
    return [str(int_this) for int_this in data['result'][offset]]


def getRDResultFromList(data: list):
    res = []
    for data_this in data:
        if type(data_this) is int:
            res.append(str(data_this))
        elif type(data_this) is str:
            tmp_para = OlivaDiceCore.onedice.RD(data_this)
            tmp_para.roll()
            if tmp_para.resError is None:
                res.append(str(tmp_para.resInt))
            else:
                res.append('出错')
    return res
