# -*- encoding: utf-8 -*-
r"""
_______________________    _________________________________________
__  __ \__  /____  _/_ |  / /__    |__  __ \___  _/_  ____/__  ____/
_  / / /_  /  __  / __ | / /__  /| |_  / / /__  / _  /    __  __/
/ /_/ /_  /____/ /  __ |/ / _  ___ |  /_/ /__/ /  / /___  _  /___
\____/ /_____/___/  _____/  /_/  |_/_____/ /___/  \____/  /_____/

@File      :   msgReplyModel.py
@Author    :   lunzhiPenxil仑质
@Contact   :   lunzhipenxil@gmail.com
@License   :   AGPL
@Copyright :   (C) 2020-2026, OlivOS-Team
@Desc      :   None
"""

import OlivaDiceCore
import OlivOS

import time
import hashlib
import re
import copy
import math
import threading

contextFeq = 0.1
_contextRegLock = threading.Lock()
_MAX_BATCH_INIT = 100


def _contextHagKey(plugin_event):
    if plugin_event is None or getattr(plugin_event, 'data', None) is None:
        return None
    func_type = getattr(plugin_event, 'plugin_info', {}).get('func_type')
    if func_type == 'group_message':
        host_id = getattr(plugin_event.data, 'host_id', None)
        group_id = getattr(plugin_event.data, 'group_id', None)
        if host_id is not None:
            return f'group:{host_id}|{group_id}'
        return f'group:{group_id}'
    return 'private'


def get_user_name(plugin_event, user_id):
    """
    获取用户名称
    """
    user_name = OlivaDiceCore.userConfig.getUserConfigByKey(
        userId=user_id,
        userType='user',
        platform=plugin_event.platform['platform'],
        userConfigKey='userName',
        botHash=plugin_event.bot_info.hash,
    )
    # 没获取到再用api获取
    if user_name is None or user_name == '用户':
        plres = plugin_event.get_stranger_info(user_id)
        if (
            type(plres) is dict
            and 'active' in plres
            and plres['active'] is True
            and 'data' in plres
            and type(plres['data']) is dict
            and 'name' in plres['data']
            and type(plres['data']['name']) is str
        ):
            user_name = plres['data']['name']
        else:
            user_name = f'用户{user_id}'
    return user_name


def op_list_get():
    return ['+', '-', '*', '/', '^']


def split_expr_para(data, op_list=None):
    """从串首截出骰子表达式段（数字、运算符、D），返回 (表达式, 剩余串)。

    用于把 `+2`、`+3d40` 这类跟在技能名或数值后的表达式切出来，
    切分规则与 ra 原有的表达式解析保持一致。
    """
    if op_list is None:
        op_list = op_list_get()
    expr_end = 0
    in_dice = False
    for i, char in enumerate(data):
        if char.isspace():
            expr_end = i
            break
        if char.upper() == 'D':
            in_dice = True
        if not (char.isdigit() or char in op_list or char.upper() == 'D'):
            if not in_dice:
                expr_end = i
                break
    expr_str = data[:expr_end] if expr_end > 0 else data
    return expr_str, data[len(expr_str) :]


def skill_check_custom(dict_str_custom, base_key, dict_t_value):
    """有理由时用带理由的回复词，没有就用原来那条。"""
    if dict_t_value.get('tRollReason'):
        with_reason = base_key + 'WithReason'
        if with_reason in dict_str_custom:
            return dict_str_custom[with_reason]
    return dict_str_custom[base_key]


def set_check_reason(dict_t_value, reason):
    """理由只写入模板变量，发送时不再另起一行拼接。"""
    dict_t_value['tRollReason'] = (reason or '').strip()


def parse_forced_roll_prefix(text):
    """只消费开头的指定骰点，保留科学表达式前缀。"""
    match = re.match(r'\s*\(\s*(-?[0-9]+)\s*\)', text)
    if not match:
        return None, text
    rest = text[match.end():].lstrip()
    if rest.startswith(('+', '-', '*', '/', '^')):
        return None, text
    try:
        value = int(match.group(1))
    except ValueError:
        return None, text
    return max(1, value), rest


def parse_forced_opposed_roll_prefix(text):
    error = OlivaDiceCore.onedice.RD.resErrorType.INPUT_RAW_INVALID
    if not text.lstrip().startswith('('):
        return (None, None), text, None
    match = re.match(r'\s*\(([^()]*)\)', text)
    if not match:
        return (None, None), text, error
    parts = match.group(1).split(',')
    if len(parts) > 2 or not any(part.strip() for part in parts):
        return (None, None), text, error
    values = []
    for part in parts:
        part = part.strip()
        if not part:
            values.append(None)
        elif re.fullmatch(r'-?[0-9]+', part):
            try:
                values.append(max(1, int(part)))
            except ValueError:
                return (None, None), text, error
        else:
            return (None, None), text, error
    if len(values) == 1:
        values.append(None)
    return tuple(values), text[match.end():].lstrip(), None


def roll_check_die(expression, forced_roll=None, custom_default=None):
    if forced_roll is not None:
        return None, forced_roll, f'({forced_roll})'
    dice = OlivaDiceCore.onedice.RD(expression, custom_default)
    dice.roll()
    return dice, dice.resInt, expression


def split_san_loss(text):
    depth = 0
    separator = None
    for index, char in enumerate(text):
        if char == '(':
            depth += 1
        elif char == ')':
            depth -= 1
            if depth < 0:
                return None, None, OlivaDiceCore.onedice.RD.resErrorType.INPUT_CHILD_PARA_INVALID
        elif char == '/' and depth == 0 and separator is None:
            separator = index
    if depth:
        return None, None, OlivaDiceCore.onedice.RD.resErrorType.INPUT_CHILD_PARA_INVALID
    if separator is None:
        return None, text.strip(), None
    return text[:separator].strip(), text[separator + 1:].strip(), None


def format_skill_update_roll(expression, rd_para):
    """使用与单次 .r 相同的长度限制展示技能运算。"""
    detail = OlivaDiceCore.onediceOverride.RDDataFormat(data=rd_para.resDetailData, mode='short')
    result = str(rd_para.resInt)
    limit = 50 if detail else 100
    if len(result) > limit:
        result = result[:50] + '...的天文数字'
    return f'{expression}={detail}={result}' if detail else f'{expression}={result}'


def split_check_reason(text):
    """分离检定参数和空格后的理由，保留旧式技能显式值。"""
    parts = list(re.finditer(r'\S+', text))
    if not parts:
        return '', ''
    end = parts[0].end()
    for part in parts[1:]:
        current = text[:end].strip()
        token = part.group()
        legacy_value = token.isdecimal() and re.fullmatch(
            r'[^\d\s+\-*/^()\[\],<>&|?$=:]+(?:[+\-*/^][\dD+\-*/^().]+)?',
            current.upper(),
        )
        if legacy_value or current[-1] in '+-*/^' or token[0] in '+-*/^':
            end = part.end()
        else:
            break
    return text[:end].strip(), text[end:].strip()


def check_roll_detail(dice):
    """按普通 .r 的单骰及 150 字符规则返回掷骰过程。"""
    formatter = OlivaDiceCore.onediceOverride
    if formatter.RDDataFormat_default_is1step(dice.resDetailData) == 1:
        return ''
    detail = formatter.RDDataFormat(data=dice.resDetailData, mode='default') or ''
    return detail if len(detail) <= 150 else ''


def evaluate_check_target(text, pc_hash, hag_id, custom_default=None, template_name=None, bot_hash=None):
    """解析并独立掷出一次检定目标值；失败时不返回可用于检定的数值。"""
    text = (text or '').strip().upper()
    if not text:
        return None, None, None, OlivaDiceCore.onedice.RD.resErrorType.INPUT_RAW_INVALID
    pc_name = OlivaDiceCore.pcCard.pcCardDataGetSelectionKey(pc_hash, hag_id)
    values = (OlivaDiceCore.pcCard.pcCardDataGetByPcName(pc_hash, hagId=hag_id) or {}).copy()
    rule = 'default'
    if pc_name is not None:
        rule = OlivaDiceCore.pcCard.pcCardDataGetTemplateKey(pc_hash, pc_name) or 'default'
    if template_name is not None:
        rule = template_name
    template = OlivaDiceCore.pcCard.pcCardDataGetTemplateByKey(rule) or {}
    template_synonyms = template.get('synonyms')
    if isinstance(template_synonyms, dict):
        for canonical, synonyms in template_synonyms.items():
            if canonical in values and isinstance(synonyms, (list, tuple)):
                for synonym in synonyms:
                    if isinstance(synonym, str):
                        values.setdefault(synonym.upper(), values[canonical])
    if pc_name is not None:
        mappings = OlivaDiceCore.pcCard.pcCardDataGetTemplateDataByKey(
            pcHash=pc_hash, pcCardName=pc_name, dataKey='mappingRecord', resDefault={}
        )
        if isinstance(mappings, dict):
            for name, expression in mappings.items():
                values.setdefault(name, expression)

    # 旧式“技能+修正 显式值”和“技能显式值”与一般表达式有歧义。
    skill = None
    explicit = None
    adjustment = None
    name_pattern = r'[^\d\s+\-*/^()\[\],<>&|?$=:]+?'
    match = re.fullmatch(rf'({name_pattern})\s*([+\-*/^]\s*[\dD+\-*/^().]+)\s+(\d+)', text)
    if match:
        skill, adjustment, explicit = match.groups()
    else:
        match = re.fullmatch(rf'({name_pattern})\s*(\d+)\s*([+\-*/^]\s*[\dD+\-*/^().]+)', text)
        if match and match.group(1) not in OlivaDiceCore.onedice.dictOperationPriority:
            skill, explicit, adjustment = match.groups()
        else:
            match = re.fullmatch(rf'({name_pattern})\s*(\d+)', text)
            if match and match.group(1) not in OlivaDiceCore.onedice.dictOperationPriority:
                skill, explicit = match.groups()
            else:
                match = re.fullmatch(rf'({name_pattern})\s*([+\-*/^]\s*[\dD+\-*/^().]+)', text)
                if match and match.group(1) not in OlivaDiceCore.onedice.dictOperationPriority:
                    skill, adjustment = match.groups()
                elif re.fullmatch(name_pattern, text) and text not in OlivaDiceCore.onedice.dictOperationPriority:
                    skill = text
    if skill:
        skill = OlivaDiceCore.pcCard.fixName(skill, flagMode='skillName')
        if explicit is not None:
            base = int(explicit)
        elif skill in values:
            base = values[skill]
        else:
            canonical = OlivaDiceCore.pcCard.pcCardDataSkillNameMapper(pc_hash, skill, hagId=hag_id)
            if canonical in values:
                base = values[canonical]
            elif OlivaDiceCore.skillCheck.isSpecialSkill(skill, rule):
                base = OlivaDiceCore.skillCheck.getSpecialSkill(skill, rule, values)
            else:
                base = OlivaDiceCore.pcCard.pcCardDataGetBySkillName(pc_hash, skill, hagId=hag_id)
        if adjustment:
            text = f'({base}){adjustment}'
        else:
            text = str(base)
    elif re.search(r'\d\s+\d', text) or any(
        left[-1].isalnum() and right[0].isalnum()
        and left not in OlivaDiceCore.onedice.dictOperationPriority
        and right not in OlivaDiceCore.onedice.dictOperationPriority
        for left, right in zip(text.split(), text.split()[1:])
    ):
        return None, None, None, OlivaDiceCore.onedice.RD.resErrorType.INPUT_RAW_INVALID
    text = re.sub(r'\s+', '', text)
    display_text = text
    # 在表达式内，技能名后紧跟的数字仅覆盖该次引用，不写入人物卡。
    for name in sorted(values, key=len, reverse=True):
        if name and name not in OlivaDiceCore.onedice.dictOperationPriority:
            text = re.sub(re.escape(name) + r'(\d+)', lambda match: f'({match.group(1)})', text)
    try:
        expression, rest = OlivaDiceCore.msgReply.getExpression(
            text, valueTable=values, pcCardRule=rule, flagDynamic=True, ruleMode='default'
        )
        if not expression or rest or re.search(r'\)\d', expression):
            return skill, None, None, OlivaDiceCore.onedice.RD.resErrorType.INPUT_RAW_INVALID
        dice = OlivaDiceCore.onedice.RD(expression, custom_default)
        dice.roll()
        if dice.resError is not None or dice.resInt is None:
            return skill, None, None, dice.resError or OlivaDiceCore.onedice.RD.resErrorType.INPUT_RAW_INVALID
        detail = str(dice.resInt)
        if display_text != detail and OlivaDiceCore.console.getConsoleSwitchByHash(
            'checkTargetDetail', bot_hash
        ) != 0:
            detail = display_text
            roll_detail = check_roll_detail(dice)
            if roll_detail and roll_detail != text:
                detail += '=' + roll_detail
            detail += '=' + str(dice.resInt)
        return skill, dice.resInt, detail, None
    except (ValueError, TypeError, ArithmeticError, KeyError, IndexError, RecursionError):
        return skill, None, None, OlivaDiceCore.onedice.RD.resErrorType.INPUT_RAW_INVALID


def replyCONTEXT_fliter(tmp_reast_str):
    res = False
    if 'replyContextPrefixFliter' in OlivaDiceCore.crossHook.dictHookList:
        for key_this in OlivaDiceCore.crossHook.dictHookList['replyContextPrefixFliter']:
            if OlivaDiceCore.msgReply.isMatchWordStart(tmp_reast_str, key_this):
                res = True
    return res


def _contextRegKey(tmp_hash, scope):
    if scope is None:
        return tmp_hash
    return f'{tmp_hash}@{scope}'


def replyCONTEXT_regGet(plugin_event: OlivOS.API.Event, tmp_reast_str: str):
    res = False
    flagResult = False
    tmp_hagID = None
    tmp_bothash = plugin_event.bot_info.hash
    tmp_userID = plugin_event.data.user_id
    tmp_hash = contextRegHash([tmp_hagID, tmp_userID])
    incoming_scope = _contextHagKey(plugin_event)
    scoped_key = _contextRegKey(tmp_hash, incoming_scope)
    wake_event = None
    with _contextRegLock:
        bot_reg = OlivaDiceCore.crossHook.dictReplyContextReg.get(tmp_bothash)
        entry = None
        entry_key = None
        if isinstance(bot_reg, dict):
            if scoped_key in bot_reg:
                entry = bot_reg[scoped_key]
                entry_key = scoped_key
            elif tmp_hash in bot_reg:
                entry = bot_reg[tmp_hash]
                entry_key = tmp_hash
        if (
            isinstance(entry, dict)
            and 'block' in entry
            and 'res' in entry
            and entry['res'] is None
            and (entry.get('scope') is None or entry.get('scope') == incoming_scope)
        ):
            tmp_data_block = entry['block']
            if type(tmp_data_block) is bool:
                res = tmp_data_block
                flagResult = True
            elif type(tmp_data_block) is str:
                if tmp_data_block == 'allowCommand':
                    [_, flag_is_command] = OlivaDiceCore.msgReply.msgIsCommand(
                        tmp_reast_str, OlivaDiceCore.crossHook.dictHookList['prefix']
                    )
                    if flag_is_command:
                        res = False
                        bot_reg.pop(entry_key, None)
                        wake_event = entry.get('event')
                    else:
                        res = True
                        flagResult = True
                else:
                    res = True
            if flagResult:
                entry['res'] = tmp_reast_str
                wake_event = entry.get('event')
    if wake_event is not None:
        wake_event.set()
    return res


def contextRegHash(data: list):
    res = None
    hash_tmp = hashlib.new('md5')
    for data_this in data:
        if type(data_this) is str:
            hash_tmp.update(str(data_this).encode(encoding='UTF-8'))
    res = hash_tmp.hexdigest()
    return res


def replyCONTEXT_regWait(plugin_event: OlivOS.API.Event, flagBlock=True, hash: 'str|None' = None):
    res = None
    tmp_hash = hash
    tmp_bothash = plugin_event.bot_info.hash
    scope = _contextHagKey(plugin_event)
    reg_key = _contextRegKey(tmp_hash, scope)
    wake_event = threading.Event()
    entry = {
        'hash': tmp_hash,
        'block': flagBlock,
        'res': None,
        'scope': scope,
        'event': wake_event,
    }
    with _contextRegLock:
        bot_reg = OlivaDiceCore.crossHook.dictReplyContextReg.setdefault(tmp_bothash, {})
        previous = bot_reg.get(reg_key)
        if isinstance(previous, dict) and isinstance(previous.get('event'), threading.Event):
            previous['event'].set()
        bot_reg[reg_key] = entry
    try:
        wake_event.wait(timeout=30.0)
        with _contextRegLock:
            if entry['res'] is not None:
                res = entry['res']
    finally:
        with _contextRegLock:
            bot_reg = OlivaDiceCore.crossHook.dictReplyContextReg.get(tmp_bothash)
            if isinstance(bot_reg, dict) and bot_reg.get(reg_key) is entry:
                bot_reg.pop(reg_key, None)
    return res


def replySET_command(plugin_event, Proc, valDict):
    tmp_reast_str = valDict['tmp_reast_str']
    flag_is_from_master = valDict['flag_is_from_master']  # NOQA: F841
    tmp_userID = valDict['tmp_userID']  # NOQA: F841
    tmp_hagID = valDict['tmp_hagID']
    dictTValue = valDict['dictTValue']
    dictStrCustom = valDict['dictStrCustom']
    flag_is_from_group = valDict['flag_is_from_group']
    replyMsg = OlivaDiceCore.msgReply.replyMsg
    isMatchWordStart = OlivaDiceCore.msgReply.isMatchWordStart
    getMatchWordStartRight = OlivaDiceCore.msgReply.getMatchWordStartRight
    skipSpaceStart = OlivaDiceCore.msgReply.skipSpaceStart

    tmp_user_platform = plugin_event.platform['platform']
    tmp_reply_str = None

    tmp_reast_str = OlivaDiceCore.msgReply.getMatchWordStartRight(tmp_reast_str, 'set')
    tmp_reast_str = OlivaDiceCore.msgReply.skipSpaceStart(tmp_reast_str)
    tmp_set_para = None
    tmp_set_D_right = None
    tmp_set_D_left = None
    if tmp_reast_str == 'show':
        tmp_set_para = OlivaDiceCore.userConfig.getUserConfigByKey(
            userId=tmp_hagID,
            userType='group',
            platform=tmp_user_platform,
            userConfigKey='groupMainDice',
            botHash=plugin_event.bot_info.hash,
        )
        if tmp_set_para is not None:
            dictTValue['tResult'] = tmp_set_para
            tmp_reply_str = OlivaDiceCore.msgCustomManager.formatReplySTR(
                dictStrCustom['strShowGroupMainDice'], dictTValue
            )
        else:
            tmp_reply_str = OlivaDiceCore.msgCustomManager.formatReplySTR(
                dictStrCustom['strShowGroupMainDiceNone'], dictTValue
            )
    elif isMatchWordStart(tmp_reast_str, 'coc', isCommand=True):
        if flag_is_from_group:
            tmp_user_platform = plugin_event.platform['platform']
            tmp_hag_id = tmp_hagID
            tmp_reast_str = getMatchWordStartRight(tmp_reast_str, 'coc')
            tmp_reast_str = skipSpaceStart(tmp_reast_str)
            tmp_reast_str = tmp_reast_str.rstrip()
            tmp_switch_setcoc = None
            if tmp_reast_str.isdecimal():
                tmp_switch_setcoc = int(tmp_reast_str)
                if tmp_switch_setcoc not in [0, 1, 2, 3, 4, 5, 6, 7]:
                    tmp_switch_setcoc = None
            if tmp_switch_setcoc is not None:
                tmp_templateName = 'COC7'
                tmp_templateRuleName = 'default'
                if tmp_switch_setcoc in [0, 1, 2, 3, 4, 5, 6]:
                    tmp_templateRuleName = 'C%s' % str(tmp_switch_setcoc)
                elif tmp_switch_setcoc == 7:
                    tmp_templateRuleName = 'DeltaGreen'
                OlivaDiceCore.userConfig.setUserConfigByKey(
                    userConfigKey='groupTemplate',
                    userConfigValue=tmp_templateName,
                    botHash=plugin_event.bot_info.hash,
                    userId=tmp_hag_id,
                    userType='group',
                    platform=tmp_user_platform,
                )
                OlivaDiceCore.userConfig.setUserConfigByKey(
                    userConfigKey='groupTemplateRule',
                    userConfigValue=tmp_templateRuleName,
                    botHash=plugin_event.bot_info.hash,
                    userId=tmp_hag_id,
                    userType='group',
                    platform=tmp_user_platform,
                )
                dictTValue['tPcTempName'] = tmp_templateName
                dictTValue['tPcTempRuleName'] = tmp_templateRuleName
                if tmp_templateRuleName in OlivaDiceCore.msgCustom.dictSetCOCDetail:
                    dictTValue['tLazyResult'] = ':\n%s' % OlivaDiceCore.msgCustom.dictSetCOCDetail[tmp_templateRuleName]
                tmp_reply_str = OlivaDiceCore.msgCustomManager.formatReplySTR(
                    dictStrCustom['strSetGroupTempRule'], dictTValue
                )
            else:
                OlivaDiceCore.userConfig.setUserConfigByKey(
                    userConfigKey='groupTemplate',
                    userConfigValue=None,
                    botHash=plugin_event.bot_info.hash,
                    userId=tmp_hag_id,
                    userType='group',
                    platform=tmp_user_platform,
                )
                OlivaDiceCore.userConfig.setUserConfigByKey(
                    userConfigKey='groupTemplateRule',
                    userConfigValue=None,
                    botHash=plugin_event.bot_info.hash,
                    userId=tmp_hag_id,
                    userType='group',
                    platform=tmp_user_platform,
                )
                tmp_reply_str = OlivaDiceCore.msgCustomManager.formatReplySTR(
                    dictStrCustom['strDelGroupTempRule'], dictTValue
                )
            OlivaDiceCore.userConfig.writeUserConfigByUserHash(
                userHash=OlivaDiceCore.userConfig.getUserHash(
                    userId=tmp_hag_id, userType='group', platform=tmp_user_platform
                )
            )
        else:
            tmp_reply_str = OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strForGroupOnly'], dictTValue)
        replyMsg(plugin_event, tmp_reply_str)
        return
    elif isMatchWordStart(tmp_reast_str, 'rav', isCommand=True):
        if flag_is_from_group:
            tmp_user_platform = plugin_event.platform['platform']
            tmp_hag_id = tmp_hagID
            tmp_reast_str = getMatchWordStartRight(tmp_reast_str, 'rav')
            tmp_reast_str = skipSpaceStart(tmp_reast_str)
            tmp_reast_str = tmp_reast_str.rstrip()
            tmp_switch_setrav = None
            if tmp_reast_str.isdecimal():
                tmp_switch_setrav = int(tmp_reast_str)
                if tmp_switch_setrav not in [1, 2]:
                    tmp_switch_setrav = None
            if tmp_switch_setrav is not None:
                tmp_ravRuleName = str(tmp_switch_setrav)
                OlivaDiceCore.userConfig.setUserConfigByKey(
                    userConfigKey='groupRavRule',
                    userConfigValue=tmp_ravRuleName,
                    botHash=plugin_event.bot_info.hash,
                    userId=tmp_hag_id,
                    userType='group',
                    platform=tmp_user_platform,
                )
                dictTValue['tRavRuleName'] = tmp_ravRuleName
                if tmp_ravRuleName in OlivaDiceCore.msgCustom.dictSetRAVDetail:
                    dictTValue['tLazyResult'] = ':\n%s' % OlivaDiceCore.msgCustom.dictSetRAVDetail[tmp_ravRuleName]
                tmp_reply_str = OlivaDiceCore.msgCustomManager.formatReplySTR(
                    dictStrCustom['strSetGroupRavRule'], dictTValue
                )
            else:
                OlivaDiceCore.userConfig.setUserConfigByKey(
                    userConfigKey='groupRavRule',
                    userConfigValue=None,
                    botHash=plugin_event.bot_info.hash,
                    userId=tmp_hag_id,
                    userType='group',
                    platform=tmp_user_platform,
                )
                tmp_reply_str = OlivaDiceCore.msgCustomManager.formatReplySTR(
                    dictStrCustom['strDelGroupRavRule'], dictTValue
                )
            OlivaDiceCore.userConfig.writeUserConfigByUserHash(
                userHash=OlivaDiceCore.userConfig.getUserHash(
                    userId=tmp_hag_id, userType='group', platform=tmp_user_platform
                )
            )
        else:
            tmp_reply_str = OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strForGroupOnly'], dictTValue)
        replyMsg(plugin_event, tmp_reply_str)
        return
    elif isMatchWordStart(tmp_reast_str, 'dnd', fullMatch=True, isCommand=True):
        if flag_is_from_group:
            tmp_user_platform = plugin_event.platform['platform']
            tmp_hag_id = tmp_hagID
            tmp_switch_setcoc = None
            flag_groupTemplate = OlivaDiceCore.userConfig.getUserConfigByKey(
                userId=tmp_hag_id,
                userType='group',
                platform=tmp_user_platform,
                userConfigKey='groupTemplate',
                botHash=plugin_event.bot_info.hash,
            )
            flag_groupTemplateRule = OlivaDiceCore.userConfig.getUserConfigByKey(  # NOQA: F841
                userId=tmp_hag_id,
                userType='group',
                platform=tmp_user_platform,
                userConfigKey='groupTemplateRule',
                botHash=plugin_event.bot_info.hash,
            )
            if flag_groupTemplate not in ['DND5E']:
                tmp_templateName = 'DND5E'
                tmp_templateRuleName = 'default'
                OlivaDiceCore.userConfig.setUserConfigByKey(
                    userConfigKey='groupTemplate',
                    userConfigValue=tmp_templateName,
                    botHash=plugin_event.bot_info.hash,
                    userId=tmp_hag_id,
                    userType='group',
                    platform=tmp_user_platform,
                )
                OlivaDiceCore.userConfig.setUserConfigByKey(
                    userConfigKey='groupTemplateRule',
                    userConfigValue=tmp_templateRuleName,
                    botHash=plugin_event.bot_info.hash,
                    userId=tmp_hag_id,
                    userType='group',
                    platform=tmp_user_platform,
                )
                dictTValue['tPcTempName'] = tmp_templateName
                dictTValue['tPcTempRuleName'] = tmp_templateRuleName
                tmp_reply_str = OlivaDiceCore.msgCustomManager.formatReplySTR(
                    dictStrCustom['strSetGroupTempRule'], dictTValue
                )
            else:
                OlivaDiceCore.userConfig.setUserConfigByKey(
                    userConfigKey='groupTemplate',
                    userConfigValue=None,
                    botHash=plugin_event.bot_info.hash,
                    userId=tmp_hag_id,
                    userType='group',
                    platform=tmp_user_platform,
                )
                OlivaDiceCore.userConfig.setUserConfigByKey(
                    userConfigKey='groupTemplateRule',
                    userConfigValue=None,
                    botHash=plugin_event.bot_info.hash,
                    userId=tmp_hag_id,
                    userType='group',
                    platform=tmp_user_platform,
                )
                tmp_reply_str = OlivaDiceCore.msgCustomManager.formatReplySTR(
                    dictStrCustom['strDelGroupTempRule'], dictTValue
                )
            OlivaDiceCore.userConfig.writeUserConfigByUserHash(
                userHash=OlivaDiceCore.userConfig.getUserHash(
                    userId=tmp_hag_id, userType='group', platform=tmp_user_platform
                )
            )
        else:
            tmp_reply_str = OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strForGroupOnly'], dictTValue)
        replyMsg(plugin_event, tmp_reply_str)
        return
    elif isMatchWordStart(tmp_reast_str, ['temp', 'rule'], isCommand=True):
        if flag_is_from_group:
            flag_settemp_mode = 'settemp'
            tmp_templateName_input = 'default'
            tmp_templateRuleName_input = 'default'
            tmp_user_platform = plugin_event.platform['platform']
            tmp_hag_id = tmp_hagID
            if isMatchWordStart(tmp_reast_str, 'temp'):
                flag_settemp_mode = 'settemp'
                tmp_reast_str = getMatchWordStartRight(tmp_reast_str, 'temp')
            elif isMatchWordStart(tmp_reast_str, 'rule'):
                flag_settemp_mode = 'setrule'
                tmp_reast_str = getMatchWordStartRight(tmp_reast_str, 'rule')
            tmp_reast_str = skipSpaceStart(tmp_reast_str)
            tmp_reast_str = tmp_reast_str.rstrip()
            if flag_settemp_mode == 'settemp':
                tmp_templateName_input = tmp_reast_str
            elif flag_settemp_mode == 'setrule':
                flag_groupTemplate = OlivaDiceCore.userConfig.getUserConfigByKey(
                    userId=tmp_hag_id,
                    userType='group',
                    platform=tmp_user_platform,
                    userConfigKey='groupTemplate',
                    botHash=plugin_event.bot_info.hash,
                )
                if flag_groupTemplate is not None:
                    tmp_templateName_input = flag_groupTemplate
                tmp_templateRuleName_input = tmp_reast_str
                if tmp_templateRuleName_input == '':
                    tmp_templateRuleName_input = 'default'
            if tmp_templateName_input == '' or OlivaDiceCore.pcCard.pcCardDataCheckTemplateKey(
                tmp_templateName_input, tmp_templateRuleName_input
            ):
                if tmp_templateName_input != '':
                    tmp_templateName_input = OlivaDiceCore.pcCard.pcCardDataCheckTemplateKey(
                        tmp_templateName_input, tmp_templateRuleName_input, resMode='temp'
                    )
                    tmp_templateRuleName_input = OlivaDiceCore.pcCard.pcCardDataCheckTemplateKey(
                        tmp_templateName_input, tmp_templateRuleName_input, resMode='rule'
                    )
                    tmp_templateName = tmp_templateName_input
                    tmp_templateRuleName = tmp_templateRuleName_input
                    OlivaDiceCore.userConfig.setUserConfigByKey(
                        userConfigKey='groupTemplate',
                        userConfigValue=tmp_templateName,
                        botHash=plugin_event.bot_info.hash,
                        userId=tmp_hag_id,
                        userType='group',
                        platform=tmp_user_platform,
                    )
                    OlivaDiceCore.userConfig.setUserConfigByKey(
                        userConfigKey='groupTemplateRule',
                        userConfigValue=tmp_templateRuleName,
                        botHash=plugin_event.bot_info.hash,
                        userId=tmp_hag_id,
                        userType='group',
                        platform=tmp_user_platform,
                    )
                    dictTValue['tPcTempName'] = tmp_templateName
                    dictTValue['tPcTempRuleName'] = tmp_templateRuleName
                    tmp_reply_str = OlivaDiceCore.msgCustomManager.formatReplySTR(
                        dictStrCustom['strSetGroupTempRule'], dictTValue
                    )
                else:
                    OlivaDiceCore.userConfig.setUserConfigByKey(
                        userConfigKey='groupTemplate',
                        userConfigValue=None,
                        botHash=plugin_event.bot_info.hash,
                        userId=tmp_hag_id,
                        userType='group',
                        platform=tmp_user_platform,
                    )
                    OlivaDiceCore.userConfig.setUserConfigByKey(
                        userConfigKey='groupTemplateRule',
                        userConfigValue=None,
                        botHash=plugin_event.bot_info.hash,
                        userId=tmp_hag_id,
                        userType='group',
                        platform=tmp_user_platform,
                    )
                    tmp_reply_str = OlivaDiceCore.msgCustomManager.formatReplySTR(
                        dictStrCustom['strDelGroupTempRule'], dictTValue
                    )
                OlivaDiceCore.userConfig.writeUserConfigByUserHash(
                    userHash=OlivaDiceCore.userConfig.getUserHash(
                        userId=tmp_hag_id, userType='group', platform=tmp_user_platform
                    )
                )
            else:
                if flag_settemp_mode == 'settemp':
                    tmp_reply_str = OlivaDiceCore.msgCustomManager.formatReplySTR(
                        dictStrCustom['strSetGroupTempError'], dictTValue
                    )
                elif flag_settemp_mode == 'setrule':
                    tmp_reply_str = OlivaDiceCore.msgCustomManager.formatReplySTR(
                        dictStrCustom['strSetGroupTempRuleError'], dictTValue
                    )
        else:
            tmp_reply_str = OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strForGroupOnly'], dictTValue)
        replyMsg(plugin_event, tmp_reply_str)
        return
    else:
        if len(tmp_reast_str) > 0:
            if tmp_reast_str.isdigit():
                tmp_set_D_right = int(tmp_reast_str)
                tmp_set_D_left = 1
                tmp_set_para = '1D%d' % tmp_set_D_right
            else:
                tmp_set_para = tmp_reast_str
                tmp_set_para = tmp_set_para.upper()
                tmp_set_para_rd = OlivaDiceCore.onedice.RD(tmp_set_para)
                tmp_set_para_rd.roll()
                if tmp_set_para_rd.resError is None:
                    tmp_set_para_list = tmp_set_para.split('D')
                    if len(tmp_set_para_list) == 2:
                        if tmp_set_para_list[0].isdigit() and tmp_set_para_list[1].isdigit():
                            tmp_set_D_left = int(tmp_set_para_list[0])
                            tmp_set_D_right = int(tmp_set_para_list[1])
                        elif tmp_set_para_list[0].isdigit() and tmp_set_para_list[1] == '':
                            tmp_set_D_left = int(tmp_set_para_list[0])
                            tmp_set_D_right = 100
                            tmp_set_para = '%sD%d' % (tmp_set_para_list[0], tmp_set_D_right)
                        elif tmp_set_para_list[0] == '' and tmp_set_para_list[1].isdigit():
                            tmp_set_D_left = 1
                            tmp_set_D_right = int(tmp_set_para_list[1])
                            tmp_set_para = '1D%d' % (tmp_set_D_right)
                        elif tmp_set_para_list[0] == '' and tmp_set_para_list[1] == '':
                            tmp_set_D_left = 1
                            tmp_set_D_right = 100
                            tmp_set_para = '1D%d' % (tmp_set_D_right)
                else:
                    tmp_set_para = None
        if tmp_set_para is not None:
            OlivaDiceCore.userConfig.setUserConfigByKey(
                userConfigKey='groupMainDice',
                userConfigValue=tmp_set_para,
                botHash=plugin_event.bot_info.hash,
                userId=tmp_hagID,
                userType='group',
                platform=tmp_user_platform,
            )
            OlivaDiceCore.userConfig.setUserConfigByKey(
                userConfigKey='groupMainDiceDRight',
                userConfigValue=tmp_set_D_right,
                botHash=plugin_event.bot_info.hash,
                userId=tmp_hagID,
                userType='group',
                platform=tmp_user_platform,
            )
            OlivaDiceCore.userConfig.setUserConfigByKey(
                userConfigKey='groupMainDiceDLeft',
                userConfigValue=tmp_set_D_left,
                botHash=plugin_event.bot_info.hash,
                userId=tmp_hagID,
                userType='group',
                platform=tmp_user_platform,
            )
            dictTValue['tResult'] = tmp_set_para
            tmp_reply_str = OlivaDiceCore.msgCustomManager.formatReplySTR(
                dictStrCustom['strSetGroupMainDice'], dictTValue
            )
        else:
            OlivaDiceCore.userConfig.setUserConfigByKey(
                userConfigKey='groupMainDice',
                userConfigValue=None,
                botHash=plugin_event.bot_info.hash,
                userId=tmp_hagID,
                userType='group',
                platform=tmp_user_platform,
            )
            OlivaDiceCore.userConfig.setUserConfigByKey(
                userConfigKey='groupMainDiceDRight',
                userConfigValue=None,
                botHash=plugin_event.bot_info.hash,
                userId=tmp_hagID,
                userType='group',
                platform=tmp_user_platform,
            )
            OlivaDiceCore.userConfig.setUserConfigByKey(
                userConfigKey='groupMainDiceDLeft',
                userConfigValue=None,
                botHash=plugin_event.bot_info.hash,
                userId=tmp_hagID,
                userType='group',
                platform=tmp_user_platform,
            )
            tmp_reply_str = OlivaDiceCore.msgCustomManager.formatReplySTR(
                dictStrCustom['strDelGroupMainDice'], dictTValue
            )
        OlivaDiceCore.userConfig.writeUserConfigByUserHash(
            userHash=OlivaDiceCore.userConfig.getUserHash(
                userId=tmp_hagID, userType='group', platform=tmp_user_platform
            )
        )
    if tmp_reply_str not in ['', None]:
        replyMsg(plugin_event, tmp_reply_str)


def replyRR_command(plugin_event, Proc, valDict):
    tmp_reast_str = valDict['tmp_reast_str']
    flag_is_from_master = valDict['flag_is_from_master']
    tmp_userID = valDict['tmp_userID']
    dictTValue = valDict['dictTValue']
    dictStrCustom = valDict['dictStrCustom']
    replyMsg = OlivaDiceCore.msgReply.replyMsg

    tmp_reast_str = OlivaDiceCore.msgReply.getMatchWordStartRight(tmp_reast_str, 'rr')
    tmp_reast_str = OlivaDiceCore.msgReply.skipSpaceStart(tmp_reast_str)
    tmp_reast_str = tmp_reast_str.rstrip(' ')
    flag_mode = '默认'
    tmp_user_platform = plugin_event.platform['platform']
    if len(tmp_reast_str) > 0:
        if not flag_is_from_master and tmp_reast_str in ['debug']:
            pass
        else:
            flag_mode = tmp_reast_str
    tmp_RDData_str = OlivaDiceCore.onediceOverride.RDDataFormat(
        data=OlivaDiceCore.onediceOverride.getRDDataUser(
            botHash=plugin_event.bot_info.hash, userId=tmp_userID, platform=tmp_user_platform
        ),
        mode=flag_mode,
    )
    tmp_reply_str = None
    if tmp_RDData_str is not None:
        dictTValue['tRollFormatType'] = flag_mode
        tmp_RDDataIntUser = OlivaDiceCore.onediceOverride.getRDDataIntUser(
            botHash=plugin_event.bot_info.hash, userId=tmp_userID, platform=tmp_user_platform
        )
        if type(tmp_RDDataIntUser) is int:
            tmp_RDDataIntUser = str(tmp_RDDataIntUser)
        elif type(tmp_RDDataIntUser) is str:
            tmp_RDDataIntUser = str(tmp_RDDataIntUser)
        elif type(tmp_RDDataIntUser) is list:
            tmp_RDDataIntUser = ', '.join([str(tmp_RDDataIntUser_this) for tmp_RDDataIntUser_this in tmp_RDDataIntUser])
        dictTValue['tRollResult'] = '%s=%s=%s' % (
            OlivaDiceCore.onediceOverride.getRDDataRawUser(
                botHash=plugin_event.bot_info.hash, userId=tmp_userID, platform=tmp_user_platform
            ),
            tmp_RDData_str,
            str(tmp_RDDataIntUser),
        )
        tmp_reply_str = OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strRollRecord'], dictTValue)
    if tmp_reply_str is not None:
        replyMsg(plugin_event, tmp_reply_str)


dictSkillCheckRank = {
    OlivaDiceCore.skillCheck.resultType.SKILLCHECK_GREAT_SUCCESS: 5,
    OlivaDiceCore.skillCheck.resultType.SKILLCHECK_EXTREME_HARD_SUCCESS: 4,
    OlivaDiceCore.skillCheck.resultType.SKILLCHECK_HARD_SUCCESS: 3,
    OlivaDiceCore.skillCheck.resultType.SKILLCHECK_SUCCESS: 2,
    OlivaDiceCore.skillCheck.resultType.SKILLCHECK_FAIL: 1,
    OlivaDiceCore.skillCheck.resultType.SKILLCHECK_GREAT_FAIL: 0,
}


def get_SkillCheckResult(
    tmpSkillCheckType,
    dictStrCustom,
    dictTValue,
    pcHash=None,
    pcCardName=None,
    user_id=None,
    skill_name=None,
    platform=None,
    botHash=None,
    hagId=None,
):
    res = dictStrCustom['strPcSkillCheckError']
    # 存储hiy统计数据
    if pcHash and pcCardName:
        hiy_key = None
        if tmpSkillCheckType == OlivaDiceCore.skillCheck.resultType.SKILLCHECK_SUCCESS:
            hiy_key = '普通成功'
        elif tmpSkillCheckType == OlivaDiceCore.skillCheck.resultType.SKILLCHECK_HARD_SUCCESS:
            hiy_key = '困难成功'
        elif tmpSkillCheckType == OlivaDiceCore.skillCheck.resultType.SKILLCHECK_EXTREME_HARD_SUCCESS:
            hiy_key = '极难成功'
        elif tmpSkillCheckType == OlivaDiceCore.skillCheck.resultType.SKILLCHECK_GREAT_SUCCESS:
            hiy_key = '大成功'
        elif tmpSkillCheckType == OlivaDiceCore.skillCheck.resultType.SKILLCHECK_FAIL:
            hiy_key = '失败'
        elif tmpSkillCheckType == OlivaDiceCore.skillCheck.resultType.SKILLCHECK_GREAT_FAIL:
            hiy_key = '大失败'

        if hiy_key:
            OlivaDiceCore.pcCard.pcCardDataSetHiyKey(pcHash, pcCardName, hiy_key, 1)

        # 记录技能检定结果到 logStatus
        if user_id and skill_name and platform and botHash and hagId:
            is_success = tmpSkillCheckType in [
                OlivaDiceCore.skillCheck.resultType.SKILLCHECK_SUCCESS,
                OlivaDiceCore.skillCheck.resultType.SKILLCHECK_HARD_SUCCESS,
                OlivaDiceCore.skillCheck.resultType.SKILLCHECK_EXTREME_HARD_SUCCESS,
                OlivaDiceCore.skillCheck.resultType.SKILLCHECK_GREAT_SUCCESS,
            ]
            record_skill_check_result(user_id, pcCardName, skill_name, is_success, platform, botHash, hagId)
    if tmpSkillCheckType == OlivaDiceCore.skillCheck.resultType.SKILLCHECK_SUCCESS:
        res = OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strPcSkillCheckSucceed'], dictTValue)
    elif tmpSkillCheckType == OlivaDiceCore.skillCheck.resultType.SKILLCHECK_HARD_SUCCESS:
        res = OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strPcSkillCheckHardSucceed'], dictTValue)
    elif tmpSkillCheckType == OlivaDiceCore.skillCheck.resultType.SKILLCHECK_EXTREME_HARD_SUCCESS:
        res = OlivaDiceCore.msgCustomManager.formatReplySTR(
            dictStrCustom['strPcSkillCheckExtremeHardSucceed'], dictTValue
        )
    elif tmpSkillCheckType == OlivaDiceCore.skillCheck.resultType.SKILLCHECK_GREAT_SUCCESS:
        res = OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strPcSkillCheckGreatSucceed'], dictTValue)
    elif tmpSkillCheckType == OlivaDiceCore.skillCheck.resultType.SKILLCHECK_FAIL:
        res = OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strPcSkillCheckFailed'], dictTValue)
    elif tmpSkillCheckType == OlivaDiceCore.skillCheck.resultType.SKILLCHECK_GREAT_FAIL:
        res = OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strPcSkillCheckGreatFailed'], dictTValue)
    elif tmpSkillCheckType == OlivaDiceCore.skillCheck.resultType.SKILLCHECK_FATE_01:
        res = OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strPcSkillCheckFate01'], dictTValue)
    elif tmpSkillCheckType == OlivaDiceCore.skillCheck.resultType.SKILLCHECK_FATE_02:
        res = OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strPcSkillCheckFate02'], dictTValue)
    elif tmpSkillCheckType == OlivaDiceCore.skillCheck.resultType.SKILLCHECK_FATE_03:
        res = OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strPcSkillCheckFate03'], dictTValue)
    elif tmpSkillCheckType == OlivaDiceCore.skillCheck.resultType.SKILLCHECK_FATE_04:
        res = OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strPcSkillCheckFate04'], dictTValue)
    elif tmpSkillCheckType == OlivaDiceCore.skillCheck.resultType.SKILLCHECK_FATE_05:
        res = OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strPcSkillCheckFate05'], dictTValue)
    elif tmpSkillCheckType == OlivaDiceCore.skillCheck.resultType.SKILLCHECK_FATE_06:
        res = OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strPcSkillCheckFate06'], dictTValue)
    elif tmpSkillCheckType == OlivaDiceCore.skillCheck.resultType.SKILLCHECK_FATE_07:
        res = OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strPcSkillCheckFate07'], dictTValue)
    elif tmpSkillCheckType == OlivaDiceCore.skillCheck.resultType.SKILLCHECK_FATE_08:
        res = OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strPcSkillCheckFate08'], dictTValue)
    elif tmpSkillCheckType == OlivaDiceCore.skillCheck.resultType.SKILLCHECK_FATE_09:
        res = OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strPcSkillCheckFate09'], dictTValue)
    elif tmpSkillCheckType == OlivaDiceCore.skillCheck.resultType.SKILLCHECK_FATE_10:
        res = OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strPcSkillCheckFate10'], dictTValue)
    elif tmpSkillCheckType == OlivaDiceCore.skillCheck.resultType.SKILLCHECK_FATE_11:
        res = OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strPcSkillCheckFate11'], dictTValue)
    elif tmpSkillCheckType == OlivaDiceCore.skillCheck.resultType.SKILLCHECK_NOPE:
        res = OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strPcSkillCheckNope'], dictTValue)
    else:
        res = OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strPcSkillCheckError'], dictTValue)
    return res


def get_SkillCheckError(resError, dictStrCustom, dictTValue):
    if resError == OlivaDiceCore.onedice.RD.resErrorType.UNKNOWN_GENERATE_FATAL:
        tmp_reply_str_1 = OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strRollError01'], dictTValue)
    elif resError == OlivaDiceCore.onedice.RD.resErrorType.UNKNOWN_COMPLETE_FATAL:
        tmp_reply_str_1 = OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strRollError02'], dictTValue)
    elif resError == OlivaDiceCore.onedice.RD.resErrorType.INPUT_RAW_INVALID:
        tmp_reply_str_1 = OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strRollError03'], dictTValue)
    elif resError == OlivaDiceCore.onedice.RD.resErrorType.INPUT_CHILD_PARA_INVALID:
        tmp_reply_str_1 = OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strRollError04'], dictTValue)
    elif resError == OlivaDiceCore.onedice.RD.resErrorType.INPUT_NODE_OPERATION_INVALID:
        tmp_reply_str_1 = OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strRollError05'], dictTValue)
    elif resError == OlivaDiceCore.onedice.RD.resErrorType.NODE_OPERATION_INVALID:
        tmp_reply_str_1 = OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strRollError06'], dictTValue)
    elif resError == OlivaDiceCore.onedice.RD.resErrorType.NODE_STACK_EMPTY:
        tmp_reply_str_1 = OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strRollError07'], dictTValue)
    elif resError == OlivaDiceCore.onedice.RD.resErrorType.NODE_LEFT_VAL_INVALID:
        tmp_reply_str_1 = OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strRollError08'], dictTValue)
    elif resError == OlivaDiceCore.onedice.RD.resErrorType.NODE_RIGHT_VAL_INVALID:
        tmp_reply_str_1 = OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strRollError09'], dictTValue)
    elif resError == OlivaDiceCore.onedice.RD.resErrorType.NODE_SUB_VAL_INVALID:
        tmp_reply_str_1 = OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strRollError10'], dictTValue)
    elif resError == OlivaDiceCore.onedice.RD.resErrorType.NODE_EXTREME_VAL_INVALID:
        tmp_reply_str_1 = OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strRollError11'], dictTValue)
    elif resError == OlivaDiceCore.onedice.RD.resErrorType.UNKNOWN_REPLACE_FATAL:
        tmp_reply_str_1 = OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strRollError12'], dictTValue)
    elif resError == OlivaDiceCore.onedice.RD.resErrorType.RESOURCE_LIMIT_EXCEEDED:
        tmp_reply_str_1 = OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strRollError13'], dictTValue)
    else:
        tmp_reply_str_1 = OlivaDiceCore.msgCustomManager.formatReplySTR(
            dictStrCustom['strRollErrorUnknown'], dictTValue
        )
    return tmp_reply_str_1


def record_skill_check_result(user_id, pc_name, skill_name, is_success, platform, botHash, hagId):
    """
    记录技能检定结果到logStatus
    """
    try:
        # 获取logStatus
        log_status = OlivaDiceCore.userConfig.getUserConfigByKey(
            userId=hagId, userType='group', platform=platform, userConfigKey='logStatus', botHash=botHash
        )

        if log_status is None:
            return

        # 获取当前活跃日志的UUID
        log_enable = OlivaDiceCore.userConfig.getUserConfigByKey(
            userId=hagId, userType='group', platform=platform, userConfigKey='logEnable', botHash=botHash
        )

        if not log_enable:
            return

        log_active_name = OlivaDiceCore.userConfig.getUserConfigByKey(
            userId=hagId, userType='group', platform=platform, userConfigKey='logActiveName', botHash=botHash
        )

        if not log_active_name:
            return

        log_name_dict = OlivaDiceCore.userConfig.getUserConfigByKey(
            userId=hagId, userType='group', platform=platform, userConfigKey='logNameDict', botHash=botHash
        )

        if not log_name_dict or log_active_name not in log_name_dict:
            return

        log_uuid = log_name_dict[log_active_name]

        # 确保UUID条目存在
        if log_uuid not in log_status:
            log_status[log_uuid] = {}

        # 计算用户哈希
        user_hash = OlivaDiceCore.userConfig.getUserHash(user_id, 'user', platform)

        # 确保用户条目存在
        if user_hash not in log_status[log_uuid]:
            log_status[log_uuid][user_hash] = {'id': str(user_id), '人物卡': {}}

        # 确保人物卡条目存在
        if pc_name not in log_status[log_uuid][user_hash]['人物卡']:
            log_status[log_uuid][user_hash]['人物卡'][pc_name] = {'成功': {}, '失败': {}}

        # 将技能名转换为主键名
        pc_hash = OlivaDiceCore.pcCard.getPcHash(user_id, platform)
        main_skill_name = OlivaDiceCore.pcCard.pcCardDataSkillNameMapper(
            pc_hash, skill_name, flagShow=False, hagId=hagId
        )

        # 记录结果
        result_key = '成功' if is_success else '失败'
        if main_skill_name not in log_status[log_uuid][user_hash]['人物卡'][pc_name][result_key]:
            log_status[log_uuid][user_hash]['人物卡'][pc_name][result_key][main_skill_name] = 0
        log_status[log_uuid][user_hash]['人物卡'][pc_name][result_key][main_skill_name] += 1

        # 更新logStatus
        OlivaDiceCore.userConfig.setUserConfigByKey(
            userId=hagId,
            userType='group',
            platform=platform,
            userConfigKey='logStatus',
            userConfigValue=log_status,
            botHash=botHash,
        )
        # 立即落盘：logStatus 是累积统计，此前只留在内存里等消息计数攒够
        # userConfigCount（默认 100 条）才批量 flush，进程异常退出会把这期间的记录全丢掉
        OlivaDiceCore.userConfig.writeUserConfigByUserHash(
            userHash=OlivaDiceCore.userConfig.getUserHash(userId=hagId, userType='group', platform=platform)
        )

    except Exception:
        import traceback
        traceback.print_exc()


def difficulty_analyze(res):
    difficulty = None
    if OlivaDiceCore.msgReply.isMatchWordStart(res, ['困难成功', '困难']):
        difficulty = '困难'
        res = OlivaDiceCore.msgReply.getMatchWordStartRight(res, ['困难成功', '困难']).strip()
    elif OlivaDiceCore.msgReply.isMatchWordStart(res, ['极难成功', '极限成功', '极难', '极限']):
        difficulty = '极难'
        res = OlivaDiceCore.msgReply.getMatchWordStartRight(res, ['极难成功', '极限成功', '极难', '极限']).strip()
    elif OlivaDiceCore.msgReply.isMatchWordStart(res, '大成功'):
        difficulty = '大成功'
        res = OlivaDiceCore.msgReply.getMatchWordStartRight(res, '大成功').strip()
    res = res.strip()
    return difficulty, res


def replyRAV_command(plugin_event, Proc, valDict):
    tmp_reast_str = valDict['tmp_reast_str']
    flag_is_from_master = valDict['flag_is_from_master']  # NOQA: F841
    tmp_userID = valDict['tmp_userID']
    tmp_hagID = valDict['tmp_hagID']
    tmp_platform = valDict['tmp_platform']
    dictTValue = valDict['dictTValue']
    dictStrCustom = valDict['dictStrCustom']
    dictTValue['tUserName'] = plugin_event.data.sender['name']
    dictTValue['tUserName01'] = '对方'
    replyMsg = OlivaDiceCore.msgReply.replyMsg

    if tmp_hagID is None:
        return

    tmp_reast_str = OlivaDiceCore.msgReply.getMatchWordStartRight(tmp_reast_str, 'rav')
    tmp_reast_str = OlivaDiceCore.msgReply.skipSpaceStart(tmp_reast_str)
    tmp_reast_str = tmp_reast_str.rstrip(' ')
    (forced0, forced1), tmp_reast_str, parse_error = parse_forced_opposed_roll_prefix(tmp_reast_str)
    if parse_error is not None:
        dictTValue['tRollPara'] = ''.join(
            item.data['text'] for item in OlivOS.messageAPI.Message_templet('old_string', tmp_reast_str).data
            if isinstance(item, OlivOS.messageAPI.PARA.text)
        ).strip()
        error_reply = get_SkillCheckError(parse_error, dictStrCustom, dictTValue)
        error_reply += OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strRollErrorHelp'], dictTValue)
        replyMsg(plugin_event, error_reply)
        return
    tmp_skill_name_0 = None
    tmp_skill_name_1 = None
    tmp_skill_value_0 = None
    tmp_skill_value_1 = None
    difficulty_0 = None
    difficulty_1 = None
    tmp_userID_1 = None
    tmp_pc_name_0 = '用户'
    tmp_pc_name_1 = '用户'
    tmp_Template = None
    tmp_TemplateRuleName = 'default'
    tmp_reast_str_para = OlivOS.messageAPI.Message_templet('old_string', tmp_reast_str)

    if len(tmp_reast_str_para.data) >= 2:
        if type(tmp_reast_str_para.data[-1]) is OlivOS.messageAPI.PARA.at:
            tmp_userID_1 = tmp_reast_str_para.data[-1].data['id']
            tmp_userName01 = get_user_name(plugin_event, tmp_userID_1)
            dictTValue['tUserName01'] = tmp_userName01
            # 提取所有文本部分并拼接
            text_parts = []
            for item in tmp_reast_str_para.data:
                if isinstance(item, OlivOS.messageAPI.PARA.text):
                    text_parts.append(item.data['text'].strip())
            full_text_str = ' '.join(filter(None, text_parts))
            is_rav = False
            skills = []
            values = []
            # 解析技能和数值
            remaining_str = full_text_str
            while remaining_str:
                # 提取直到数字或空格的技能名部分
                skill_part, rest = OlivaDiceCore.msgReply.getToNumberPara(remaining_str)
                skill_part = skill_part.strip()
                if skill_part:
                    skills.append(skill_part)
                # 提取数字部分
                value_part, rest = OlivaDiceCore.msgReply.getNumberPara(rest)
                value_part = value_part.strip()
                if value_part:
                    values.append(int(value_part))
                remaining_str = rest.strip()
            # 解析难度
            difficulties = [None, None]
            for i, skill in enumerate(skills):
                if i >= 2:
                    break
                difficulties[i], skills[i] = difficulty_analyze(skill)
            difficulty_0 = difficulties[0]
            difficulty_1 = difficulties[1] if difficulties[1] is not None else difficulties[0]
            # 进行分配技能和数值
            num_skills = len(skills)
            num_values = len(values)
            if num_skills == 1:
                # .rav 技能名1 @B -> A和B都用技能1，数值待查
                # .rav 技能名1 50 @B -> A用技能1 50，B用技能1 待查
                # .rav 技能名1 50 60 @B -> A用技能1 50，B用技能1 60
                tmp_skill_name_0 = skills[0]
                tmp_skill_name_1 = skills[0]
                if num_values == 1:
                    tmp_skill_value_0 = values[0]
                elif num_values >= 2:
                    tmp_skill_value_0 = values[0]
                    tmp_skill_value_1 = values[1]
                is_rav = True
            elif num_skills >= 2:
                # .rav 技能名1 技能名2 @B -> A用技能1，B用技能2，数值待查
                # .rav 技能名1 50 技能名2 @B -> A用技能1 50，B用技能2 待查
                # .rav 技能名1 50 技能名2 60 @B -> A用技能1 50，B用技能2 60
                tmp_skill_name_0 = skills[0]
                tmp_skill_name_1 = skills[1]
                if num_values == 1:
                    value_as_str = str(values[0])
                    # 如果技能名2的文本部分以数值结尾，则将其分配给技能2
                    if full_text_str.strip().endswith(value_as_str):
                        tmp_skill_value_1 = values[0]
                    else:
                        tmp_skill_value_0 = values[0]
                elif num_values >= 2:
                    tmp_skill_value_0 = values[0]
                    tmp_skill_value_1 = values[1]
                is_rav = True
            if is_rav:
                flag_groupTemplate = OlivaDiceCore.userConfig.getUserConfigByKey(
                    userId=tmp_hagID,
                    userType='group',
                    platform=tmp_platform,
                    userConfigKey='groupTemplate',
                    botHash=plugin_event.bot_info.hash,
                )
                flag_groupTemplateRule = OlivaDiceCore.userConfig.getUserConfigByKey(
                    userId=tmp_hagID,
                    userType='group',
                    platform=tmp_platform,
                    userConfigKey='groupTemplateRule',
                    botHash=plugin_event.bot_info.hash,
                )
                flag_groupRavRule = OlivaDiceCore.userConfig.getUserConfigByKey(
                    userId=tmp_hagID,
                    userType='group',
                    platform=tmp_platform,
                    userConfigKey='groupRavRule',
                    botHash=plugin_event.bot_info.hash,
                )
                # 默认使用规则1（官方规则）
                if flag_groupRavRule is None:
                    flag_groupRavRule = '1'

                tmp_pcHash_0 = OlivaDiceCore.pcCard.getPcHash(tmp_userID, tmp_platform)
                tmp_pcHash_1 = OlivaDiceCore.pcCard.getPcHash(tmp_userID_1, tmp_platform)
                # 修正技能名
                if tmp_skill_name_0 is not None:
                    tmp_skill_name_0 = OlivaDiceCore.pcCard.fixName(tmp_skill_name_0, flagMode='skillName')
                if tmp_skill_name_1 is not None:
                    tmp_skill_name_1 = OlivaDiceCore.pcCard.fixName(tmp_skill_name_1, flagMode='skillName')
                # 如果未从命令中获取数值，则从角色卡中获取
                if tmp_skill_value_0 is None and tmp_skill_name_0 is not None:
                    tmp_skill_value_0 = OlivaDiceCore.pcCard.pcCardDataGetBySkillName(
                        tmp_pcHash_0, tmp_skill_name_0, hagId=tmp_hagID
                    )
                tmp_pc_name_0 = OlivaDiceCore.pcCard.pcCardDataGetSelectionKey(tmp_pcHash_0, tmp_hagID)

                if tmp_skill_value_1 is None and tmp_skill_name_1 is not None:
                    tmp_skill_value_1 = OlivaDiceCore.pcCard.pcCardDataGetBySkillName(
                        tmp_pcHash_1, tmp_skill_name_1, hagId=tmp_hagID
                    )
                tmp_pc_name_1 = OlivaDiceCore.pcCard.pcCardDataGetSelectionKey(tmp_pcHash_1, tmp_hagID)

                tmp_template_name = None
                tmp_template_rule_name = None
                if tmp_pc_name_0 is not None:
                    dictTValue['tName'] = tmp_pc_name_0
                    tmp_template_name = OlivaDiceCore.pcCard.pcCardDataGetTemplateKey(tmp_pcHash_0, tmp_pc_name_0)
                    tmp_template_rule_name = OlivaDiceCore.pcCard.pcCardDataGetTemplateRuleKey(
                        tmp_pcHash_0, tmp_pc_name_0
                    )
                # 群房规优先于人物卡设置，且不依赖是否选中人物卡
                if flag_groupTemplate is not None:
                    tmp_template_name = flag_groupTemplate
                if flag_groupTemplateRule is not None:
                    tmp_template_rule_name = flag_groupTemplateRule
                if tmp_template_name is not None:
                    tmp_Template = OlivaDiceCore.pcCard.pcCardDataGetTemplateByKey(tmp_template_name)
                if tmp_template_rule_name is not None:
                    tmp_TemplateRuleName = tmp_template_rule_name

                if tmp_pc_name_1 is not None:
                    dictTValue['tName01'] = tmp_pc_name_1

                rd_para_str = '1D100'
                tmp_customDefault = None
                if tmp_Template is not None:
                    if 'mainDice' in tmp_Template:
                        rd_para_str = tmp_Template['mainDice']
                    if 'customDefault' in tmp_Template:
                        tmp_customDefault = tmp_Template['customDefault']

                rd_para, roll_value, display_expression = roll_check_die(rd_para_str, forced0, tmp_customDefault)
                tmpSkillCheckType = None
                dictRuleTempData = {'roll': 0, 'skill': tmp_skill_value_0}
                if rd_para is None or rd_para.resError is None:
                    if rd_para is None or rd_para.resDetail is None or rd_para.resDetail == '':
                        dictTValue['tRollResult'] = '%s=%d' % (display_expression, roll_value)
                    else:
                        dictTValue['tRollResult'] = '%s=%s=%d' % (display_expression, rd_para.resDetail, roll_value)
                    dictRuleTempData = {'roll': roll_value, 'skill': tmp_skill_value_0}
                    tmpSkillCheckType, tmpSkillThreshold = OlivaDiceCore.skillCheck.getSkillCheckByTemplate(
                        dictRuleTempData, tmp_Template, tmp_TemplateRuleName, difficulty_0
                    )
                    dictTValue['tSkillValue'] = (
                        str(tmp_skill_value_0) if not difficulty_0 else f'{tmpSkillThreshold}({str(tmp_skill_value_0)})'
                    )
                rd_para_1, roll_value_1, display_expression_1 = roll_check_die(rd_para_str, forced1, tmp_customDefault)
                tmpSkillCheckType_1 = None
                dictRuleTempData_1 = {'roll': 0, 'skill': tmp_skill_value_1}
                if rd_para_1 is None or rd_para_1.resError is None:
                    if rd_para_1 is None or rd_para_1.resDetail is None or rd_para_1.resDetail == '':
                        dictTValue['tRollResult01'] = '%s=%d' % (display_expression_1, roll_value_1)
                    else:
                        dictTValue['tRollResult01'] = '%s=%s=%d' % (
                            display_expression_1, rd_para_1.resDetail, roll_value_1
                        )
                    dictRuleTempData_1 = {'roll': roll_value_1, 'skill': tmp_skill_value_1}
                    tmpSkillCheckType_1, tmpSkillThreshold_1 = OlivaDiceCore.skillCheck.getSkillCheckByTemplate(
                        dictRuleTempData_1, tmp_Template, tmp_TemplateRuleName, difficulty_1
                    )
                    dictTValue['tSkillValue01'] = (
                        str(tmp_skill_value_1)
                        if not difficulty_1
                        else f'{tmpSkillThreshold_1}({str(tmp_skill_value_1)})'
                    )
                flag_rav_type = 'x'
                if tmpSkillCheckType in dictSkillCheckRank and tmpSkillCheckType_1 in dictSkillCheckRank:
                    dictTValue['tSkillCheckReasult'] = get_SkillCheckResult(
                        tmpSkillCheckType,
                        dictStrCustom,
                        dictTValue,
                        pcHash=tmp_pcHash_0,
                        pcCardName=tmp_pc_name_0,
                        user_id=tmp_userID,
                        skill_name=tmp_skill_name_0,
                        platform=tmp_platform,
                        botHash=plugin_event.bot_info.hash,
                        hagId=tmp_hagID,
                    )
                    dictTValue['tSkillCheckReasult01'] = get_SkillCheckResult(
                        tmpSkillCheckType_1,
                        dictStrCustom,
                        dictTValue,
                        pcHash=tmp_pcHash_1,
                        pcCardName=tmp_pc_name_1,
                        user_id=tmp_userID_1,
                        skill_name=tmp_skill_name_1,
                        platform=tmp_platform,
                        botHash=plugin_event.bot_info.hash,
                        hagId=tmp_hagID,
                    )
                    if dictSkillCheckRank[tmpSkillCheckType] > dictSkillCheckRank[tmpSkillCheckType_1]:
                        flag_rav_type = '0'
                    elif dictSkillCheckRank[tmpSkillCheckType] < dictSkillCheckRank[tmpSkillCheckType_1]:
                        flag_rav_type = '1'
                    elif dictSkillCheckRank[tmpSkillCheckType] is dictSkillCheckRank[tmpSkillCheckType_1]:
                        # 难度相同时，根据规则判断
                        if flag_groupRavRule == '1':
                            # 规则1：官方规则 - 比较属性值，不比较骰点
                            if dictRuleTempData['skill'] > dictRuleTempData_1['skill']:
                                flag_rav_type = '0'
                            elif dictRuleTempData['skill'] < dictRuleTempData_1['skill']:
                                flag_rav_type = '1'
                            else:
                                # 属性值相同直接平局
                                flag_rav_type = '-'
                        else:
                            # 规则2：现行规则 - 先比较骰点，再比较属性值
                            if dictRuleTempData['roll'] < dictRuleTempData_1['roll']:
                                flag_rav_type = '0'
                            elif dictRuleTempData['roll'] > dictRuleTempData_1['roll']:
                                flag_rav_type = '1'
                            elif dictRuleTempData['roll'] == dictRuleTempData_1['roll']:
                                if dictRuleTempData['skill'] > dictRuleTempData_1['skill']:
                                    flag_rav_type = '0'
                                elif dictRuleTempData['skill'] < dictRuleTempData_1['skill']:
                                    flag_rav_type = '1'
                                elif dictRuleTempData['skill'] == dictRuleTempData_1['skill']:
                                    flag_rav_type = '-'
                if flag_rav_type == '0' and tmpSkillCheckType in [
                    OlivaDiceCore.skillCheck.resultType.SKILLCHECK_SUCCESS,
                    OlivaDiceCore.skillCheck.resultType.SKILLCHECK_HARD_SUCCESS,
                    OlivaDiceCore.skillCheck.resultType.SKILLCHECK_EXTREME_HARD_SUCCESS,
                    OlivaDiceCore.skillCheck.resultType.SKILLCHECK_GREAT_SUCCESS,
                ]:
                    tmp_pcHash = OlivaDiceCore.pcCard.getPcHash(tmp_userID, tmp_platform)
                    tmp_enhanceList = OlivaDiceCore.pcCard.pcCardDataGetTemplateDataByKey(
                        tmp_pcHash, tmp_pc_name_0, 'enhanceList', []
                    )
                    tmp_skipEnhance_list = []
                    tmp_template_name = OlivaDiceCore.pcCard.pcCardDataGetTemplateKey(tmp_pcHash, tmp_pc_name_0)
                    if tmp_template_name is not None:
                        tmp_template = OlivaDiceCore.pcCard.pcCardDataGetTemplateByKey(tmp_template_name)
                        if 'skillConfig' in tmp_template and 'skipEnhance' in tmp_template['skillConfig']:
                            if isinstance(tmp_template['skillConfig']['skipEnhance'], list):
                                tmp_skipEnhance_list = tmp_template['skillConfig']['skipEnhance']
                    if (
                        tmp_skill_name_0.upper() not in tmp_enhanceList
                        and tmp_skill_name_0.upper() not in tmp_skipEnhance_list
                    ):
                        tmp_enhanceList.append(tmp_skill_name_0.upper())
                        OlivaDiceCore.pcCard.pcCardDataSetTemplateDataByKey(
                            tmp_pcHash, tmp_pc_name_0, 'enhanceList', tmp_enhanceList
                        )
                elif flag_rav_type == '1' and tmpSkillCheckType_1 in [
                    OlivaDiceCore.skillCheck.resultType.SKILLCHECK_SUCCESS,
                    OlivaDiceCore.skillCheck.resultType.SKILLCHECK_HARD_SUCCESS,
                    OlivaDiceCore.skillCheck.resultType.SKILLCHECK_EXTREME_HARD_SUCCESS,
                    OlivaDiceCore.skillCheck.resultType.SKILLCHECK_GREAT_SUCCESS,
                ]:
                    tmp_pcHash = OlivaDiceCore.pcCard.getPcHash(tmp_userID_1, tmp_platform)
                    tmp_enhanceList = OlivaDiceCore.pcCard.pcCardDataGetTemplateDataByKey(
                        tmp_pcHash, tmp_pc_name_1, 'enhanceList', []
                    )
                    tmp_skipEnhance_list = []
                    tmp_template_name = OlivaDiceCore.pcCard.pcCardDataGetTemplateKey(tmp_pcHash, tmp_pc_name_1)
                    if tmp_template_name is not None:
                        tmp_template = OlivaDiceCore.pcCard.pcCardDataGetTemplateByKey(tmp_template_name)
                        if 'skillConfig' in tmp_template and 'skipEnhance' in tmp_template['skillConfig']:
                            if isinstance(tmp_template['skillConfig']['skipEnhance'], list):
                                tmp_skipEnhance_list = tmp_template['skillConfig']['skipEnhance']
                    if (
                        tmp_skill_name_1.upper() not in tmp_enhanceList
                        and tmp_skill_name_1.upper() not in tmp_skipEnhance_list
                    ):
                        tmp_enhanceList.append(tmp_skill_name_1.upper())
                        OlivaDiceCore.pcCard.pcCardDataSetTemplateDataByKey(
                            tmp_pcHash, tmp_pc_name_1, 'enhanceList', tmp_enhanceList
                        )
                if tmp_pc_name_1 is None:
                    dictTValue['tName01'] = tmp_userName01
                dictTValue['tSkillName'] = (
                    tmp_skill_name_0 if not difficulty_0 else f'{tmp_skill_name_0}({difficulty_0})'
                )
                dictTValue['tSkillName01'] = (
                    tmp_skill_name_1 if not difficulty_1 else f'{tmp_skill_name_1}({difficulty_1})'
                )
                if flag_rav_type == '0':
                    dictTValue['tRAVResult'] = OlivaDiceCore.msgCustomManager.formatReplySTR(
                        dictStrCustom['strRAVResult01'], dictTValue
                    )
                elif flag_rav_type == '1':
                    dictTValue['tRAVResult'] = OlivaDiceCore.msgCustomManager.formatReplySTR(
                        dictStrCustom['strRAVResult02'], dictTValue
                    )
                elif flag_rav_type == '-':
                    dictTValue['tRAVResult'] = OlivaDiceCore.msgCustomManager.formatReplySTR(
                        dictStrCustom['strRAVResult03'], dictTValue
                    )
                tmp_reply_str = OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strRAVShow'], dictTValue)
                replyMsg(plugin_event, tmp_reply_str)
            else:
                OlivaDiceCore.msgReply.replyMsgLazyHelpByEvent(plugin_event, 'rav')
    else:
        OlivaDiceCore.msgReply.replyMsgLazyHelpByEvent(plugin_event, 'rav')


def setPcNoteOrRecData(
    plugin_event,
    tmp_pc_id,
    tmp_pc_platform,
    tmp_hagID,
    dictTValue,
    dictStrCustom,
    keyName,
    tmp_key,
    tmp_value,
    flag_mode,
    enableFalse: bool = True,
    is_remove: bool = False,
):
    tmp_pcHash = OlivaDiceCore.pcCard.getPcHash(tmp_pc_id, tmp_pc_platform)
    tmp_pc_name = OlivaDiceCore.pcCard.pcCardDataGetSelectionKey(tmp_pcHash, tmp_hagID)
    if tmp_pc_name is None:
        tmp_pc_name = dictTValue['tName']
        tmp_pc_name = OlivaDiceCore.pcCard.fixName(tmp_pc_name)
        if not OlivaDiceCore.pcCard.checkPcName(tmp_pc_name):
            tmp_pc_name = '用户'
        if not OlivaDiceCore.pcCard.pcCardRebase(tmp_pcHash, tmp_pc_name, tmp_hagID):
            return
    dictTValue['tName'] = tmp_pc_name
    tmp_mappingRecord = OlivaDiceCore.pcCard.pcCardDataGetTemplateDataByKey(
        pcHash=tmp_pcHash, pcCardName=tmp_pc_name, dataKey=keyName, resDefault={}
    )

    # 处理删除操作
    if is_remove and tmp_key is not None:
        if tmp_key in tmp_mappingRecord:
            del tmp_mappingRecord[tmp_key]
            OlivaDiceCore.pcCard.pcCardDataSetTemplateDataByKey(
                pcHash=tmp_pcHash, pcCardName=tmp_pc_name, dataKey=keyName, dataContent=tmp_mappingRecord
            )
            if enableFalse:
                if flag_mode == 'rec':
                    dictTValue['tSkillName'] = tmp_key
                    tmp_reply_str = OlivaDiceCore.msgCustomManager.formatReplySTR(
                        dictStrCustom['strPcRecRm'], dictTValue
                    )
                    OlivaDiceCore.msgReply.trigger_auto_sn_update(
                        plugin_event, tmp_pc_id, tmp_pc_platform, tmp_hagID, dictTValue
                    )
                    OlivaDiceCore.msgReply.replyMsg(plugin_event, tmp_reply_str)
                else:
                    dictTValue['tSkillName'] = tmp_key
                    OlivaDiceCore.msgReply.trigger_auto_sn_update(
                        plugin_event, tmp_pc_id, tmp_pc_platform, tmp_hagID, dictTValue
                    )
                    tmp_reply_str = OlivaDiceCore.msgCustomManager.formatReplySTR(
                        dictStrCustom['strPcNoteRm'], dictTValue
                    )
                    OlivaDiceCore.msgReply.replyMsg(plugin_event, tmp_reply_str)
        else:
            if enableFalse:
                if flag_mode == 'rec':
                    dictTValue['tSkillName'] = tmp_key
                    tmp_reply_str = OlivaDiceCore.msgCustomManager.formatReplySTR(
                        dictStrCustom['strPcRecError'], dictTValue
                    )
                    OlivaDiceCore.msgReply.replyMsg(plugin_event, tmp_reply_str)
                else:
                    dictTValue['tSkillName'] = tmp_key
                    tmp_reply_str = OlivaDiceCore.msgCustomManager.formatReplySTR(
                        dictStrCustom['strPcNoteError'], dictTValue
                    )
                    OlivaDiceCore.msgReply.replyMsg(plugin_event, tmp_reply_str)
        return

    if tmp_key is not None and tmp_value is not None:
        # # 删除 rec 的合规检测
        # if flag_mode == 'rec':
        #     tmp_rd = OlivaDiceCore.onedice.RD(tmp_value)
        #     tmp_rd.roll()
        #     if tmp_rd.resError is not None:
        #         if enableFalse:
        #             dictTValue['tResult'] = tmp_value
        #             tmp_reply_str = OlivaDiceCore.msgCustomManager.formatReplySTR(
        #                 dictStrCustom['strPcSetMapValueError'], dictTValue
        #             )
        #             OlivaDiceCore.msgReply.replyMsg(plugin_event, tmp_reply_str)
        #         return
        # 添加特殊技能检测
        tmp_pcCardRule = 'default'
        if tmp_pc_name is not None:
            tmp_pcCardRule_new = OlivaDiceCore.pcCard.pcCardDataGetTemplateKey(
                OlivaDiceCore.pcCard.getPcHash(tmp_pc_id, tmp_pc_platform), tmp_pc_name
            )
            if tmp_pcCardRule_new:
                tmp_pcCardRule = tmp_pcCardRule_new

        special_skills = []
        if tmp_pcCardRule in OlivaDiceCore.pcCardData.dictPcCardMappingSpecial:
            if tmp_key.upper() in [
                skill.upper() for skill in OlivaDiceCore.pcCardData.dictPcCardMappingSpecial[tmp_pcCardRule]
            ]:
                special_skills.append(tmp_key)
        tmp_mappingRecord[tmp_key] = tmp_value
        write_success = OlivaDiceCore.pcCard.pcCardDataSetTemplateDataByKey(
            pcHash=tmp_pcHash, pcCardName=tmp_pc_name, dataKey=keyName, dataContent=tmp_mappingRecord
        )
        # 如果有特殊技能，添加提示
        if special_skills:
            dictTValue['tSpecialSkills'] = '、'.join([f'[{skill}]' for skill in special_skills])
            tmp_notice = OlivaDiceCore.msgCustomManager.formatReplySTR(
                dictStrCustom['strPcSetSpecialSkills'], dictTValue
            )
        else:
            tmp_notice = ''
        if enableFalse:
            OlivaDiceCore.msgReply.trigger_auto_sn_update(
                plugin_event, tmp_pc_id, tmp_pc_platform, tmp_hagID, dictTValue
            )
            dictTValue['tEntryCount'] = int(bool(write_success))
            tmp_reply_str = OlivaDiceCore.msgCustomManager.formatReplySTR(
                dictStrCustom['strPcSetSkillValue'], dictTValue
            )
            OlivaDiceCore.msgReply.replyMsg(plugin_event, tmp_reply_str + tmp_notice)
        return write_success
    elif tmp_key is not None and tmp_value is None:
        if tmp_key in tmp_mappingRecord:
            tmp_value = tmp_mappingRecord[tmp_key]
            if enableFalse:
                dictTValue['tSkillName'] = tmp_key
                dictTValue['tSkillValue'] = tmp_value
                OlivaDiceCore.msgReply.trigger_auto_sn_update(
                    plugin_event, tmp_pc_id, tmp_pc_platform, tmp_hagID, dictTValue
                )
                tmp_reply_str = OlivaDiceCore.msgCustomManager.formatReplySTR(
                    dictStrCustom['strPcGetSingleSkillValue'], dictTValue
                )
                OlivaDiceCore.msgReply.replyMsg(plugin_event, tmp_reply_str)


def replyRI_command(
    plugin_event, tmp_reast_str, tmp_pc_id, tmp_pc_platform, tmp_hagID, dictTValue, dictStrCustom, flag_reply=True
):
    # 支持多种分隔符: 逗号、分号、空格
    # 首先将所有分隔符统一替换为逗号
    tmp_reast_str_normalized = tmp_reast_str.replace('；', ',').replace(';', ',')
    # 对于空格分隔，需要更谨慎处理，避免破坏表达式内部的空格
    # 使用正则表达式来智能分割
    tmp_reast_str_list = re.split(r'[,;；]|\s{2,}', tmp_reast_str_normalized)

    result_list = []
    count = 1
    flag_lazy = False
    # 分隔符切出的空 token 与「整条命令没有参数」要区别对待：
    # 前者是用户多打了逗号，直接跳过；只有后者才回退到人物卡记录的「先攻」值
    flag_has_valid = any(tmp_reast_str_list_this.strip() for tmp_reast_str_list_this in tmp_reast_str_list)

    for tmp_reast_str_list_this in tmp_reast_str_list:
        tmp_reast_str_list_this = tmp_reast_str_list_this.strip(' ')
        if not tmp_reast_str_list_this:
            if flag_has_valid or flag_lazy:
                continue
            # 未提供表达式与名称时，回退到当前选中人物卡记录的「先攻」值，且只回退一次
            flag_lazy = True

        # 检查是否是批量生成格式: 5#敌人+3 或 1D3黄色敌人
        batch_match = re.match(r'^(\d+)#(.+)$', tmp_reast_str_list_this)
        dice_batch_match = re.match(r'^(\d+[dD]\d+)(.+)$', tmp_reast_str_list_this)

        if batch_match:
            # 批量生成模式: 5#敌人+3
            batch_count = int(batch_match.group(1))
            batch_content = batch_match.group(2).strip()
            # 传入 count 作为起始序号，并获取实际添加的数量
            added_count = process_batch_init(
                plugin_event,
                batch_count,
                batch_content,
                tmp_pc_id,
                tmp_pc_platform,
                tmp_hagID,
                dictTValue,
                dictStrCustom,
                result_list,
                count,
            )
            # 批量添加只算1个条目（整体显示），全部失败时不占用序号
            if added_count:
                count += 1
        elif dice_batch_match:
            # 骰子批量生成模式: 1D3黄色敌人
            dice_expr = dice_batch_match.group(1)
            batch_content = dice_batch_match.group(2).strip()

            # 投骰决定数量
            tmp_dice_rd = OlivaDiceCore.onedice.RD(dice_expr)
            tmp_dice_rd.roll()
            if tmp_dice_rd.resError is None:
                batch_count = tmp_dice_rd.resInt
                added_count = process_batch_init(
                    plugin_event,
                    batch_count,
                    batch_content,
                    tmp_pc_id,
                    tmp_pc_platform,
                    tmp_hagID,
                    dictTValue,
                    dictStrCustom,
                    result_list,
                    count,
                )
                # 批量添加只算1个条目（整体显示），全部失败时不占用序号
                if added_count:
                    count += 1
        else:
            # 普通单个处理
            added = process_single_init(
                plugin_event,
                tmp_reast_str_list_this,
                tmp_pc_id,
                tmp_pc_platform,
                tmp_hagID,
                dictTValue,
                dictStrCustom,
                result_list,
                count,
            )
            if added:
                count += 1

    if flag_reply:
        dictTValue['tResult'] = '\n'.join(result_list)
        if result_list:
            tmp_reply_str = OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strPcInitSet'], dictTValue)
            OlivaDiceCore.msgReply.replyMsg(plugin_event, tmp_reply_str)
        else:
            # 没有任何有效条目时不回复「设置完成」，改为给出用法提示
            OlivaDiceCore.msgReply.replyMsgLazyHelpByEvent(plugin_event, 'ri')


def process_batch_init(
    plugin_event,
    batch_count,
    batch_content,
    tmp_pc_id,
    tmp_pc_platform,
    tmp_hagID,
    dictTValue,
    dictStrCustom,
    result_list,
    start_count,
):
    """处理批量先攻录入，返回实际添加的数量"""
    # 解析批量内容: 敌人+3 或 敌人-1
    # 支持: 名称+修正值 或 名称 (默认+0)
    advantage_mode = None
    tmp_value_modifier = '+0'
    tmp_base_name = batch_content

    # 检查是否有优势/劣势
    if batch_content.startswith('优势'):
        advantage_mode = 'advantage'
        batch_content = batch_content[2:].strip()
    elif batch_content.startswith('劣势'):
        advantage_mode = 'disadvantage'
        batch_content = batch_content[2:].strip()

    # 提取修正值
    modifier_match = re.search(r'([+\-*/^]\d+)$', batch_content)
    if modifier_match:
        tmp_value_modifier = modifier_match.group(1)
        tmp_base_name = batch_content[: modifier_match.start()].strip()
    else:
        tmp_base_name = batch_content.strip()

    # 生成字母序号: a, b, c, ... z, aa, ab, ... zz, aaa, aab, ...
    def get_letter_suffix(index):
        """
        将数字索引转换为字母序号
        0 -> a, 1 -> b, ..., 25 -> z
        26 -> aa, 27 -> ab, ..., 51 -> az
        52 -> ba, 53 -> bb, ..., 701 -> zz
        702 -> aaa, 703 -> aab, ...
        """
        letters = 'abcdefghijklmnopqrstuvwxyz'
        result = ''

        # 确定需要几位字母
        if index < 26:
            # 单字母: a-z
            return letters[index]
        elif index < 26 + 26 * 26:
            # 双字母: aa-zz
            index -= 26
            return letters[index // 26] + letters[index % 26]
        else:
            # 三字母及以上: aaa-zzz...
            index -= 26 + 26 * 26
            # 计算需要的位数
            base = 26 * 26 * 26
            digits = 3
            while index >= base:
                index -= base
                digits += 1
                base *= 26

            # 转换为对应位数的字母
            for _ in range(digits):
                result = letters[index % 26] + result
                index //= 26
            return result

    if batch_count <= 0:
        return 0
    if batch_count > _MAX_BATCH_INIT:
        batch_count = _MAX_BATCH_INIT

    result_values = []
    added_count = 0

    for i in range(batch_count):
        letter = get_letter_suffix(i)
        tmp_name = f'{tmp_base_name}{letter}'

        # 构建骰子表达式 - 使用 kh/kl
        if advantage_mode == 'advantage':
            # 优势: 投两次取高
            tmp_value = f'2D20kh{tmp_value_modifier}'
        elif advantage_mode == 'disadvantage':
            # 劣势: 投两次取低
            tmp_value = f'2D20kl{tmp_value_modifier}'
        else:
            # 普通投掷
            tmp_value = f'1D20{tmp_value_modifier}'

        # 投骰
        tmp_value_rd = OlivaDiceCore.onedice.RD(tmp_value)
        tmp_value_rd.roll()

        if tmp_value_rd.resError is None:
            tmp_value_final = tmp_value_rd.resInt
            result_values.append(tmp_value_final)

            # 保存到先攻列表（批量循环内暂不落盘，结束后统一写盘一次）
            setUserConfigForInit(
                tmp_hagID=tmp_hagID,
                tmp_pc_platform=tmp_pc_platform,
                bot_hash=plugin_event.bot_info.hash,
                config_key='groupInitList',
                init_name=tmp_name,
                init_value=tmp_value_final,
                save=False,
            )
            setUserConfigForInit(
                tmp_hagID=tmp_hagID,
                tmp_pc_platform=tmp_pc_platform,
                bot_hash=plugin_event.bot_info.hash,
                config_key='groupInitParaList',
                init_name=tmp_name,
                init_value=tmp_value,
                save=False,
            )
            setUserConfigForInit(
                tmp_hagID=tmp_hagID,
                tmp_pc_platform=tmp_pc_platform,
                bot_hash=plugin_event.bot_info.hash,
                config_key='groupInitUserList',
                init_name=tmp_name,
                init_value={'userId': tmp_pc_id, 'platform': tmp_pc_platform},
                save=False,
            )
            added_count += 1

    if added_count > 0:
        tmp_groupHash = OlivaDiceCore.userConfig.getUserHash(
            userId=tmp_hagID, userType='group', platform=tmp_pc_platform
        )
        OlivaDiceCore.userConfig.writeUserConfigByUserHash(userHash=tmp_groupHash)

    # 添加到结果列表 (批量显示)
    if result_values:
        dictTValue['tId'] = str(start_count)
        # 获取最后一个元素的字母后缀
        last_letter = get_letter_suffix(batch_count - 1)
        dictTValue['tSubName'] = f'{tmp_base_name}a_{last_letter}'
        dictTValue['tSubResult'] = f'{tmp_value_modifier}=({",".join(map(str, result_values))})'
        result_list.append(
            OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strPcInitShowNode'], dictTValue)
        )

    return added_count


def process_single_init(
    plugin_event,
    tmp_reast_str_list_this,
    tmp_pc_id,
    tmp_pc_platform,
    tmp_hagID,
    dictTValue,
    dictStrCustom,
    result_list,
    count,
):
    """处理单个先攻录入，返回是否成功添加"""
    tmp_value = '0'
    tmp_name = None
    flag_para_mode = '-'
    advantage_mode = None

    # 检查是否有优势/劣势关键词
    if tmp_reast_str_list_this.startswith('优势'):
        advantage_mode = 'advantage'
        tmp_reast_str_list_this = tmp_reast_str_list_this[2:].strip()
    elif tmp_reast_str_list_this.startswith('劣势'):
        advantage_mode = 'disadvantage'
        tmp_reast_str_list_this = tmp_reast_str_list_this[2:].strip()

    if len(tmp_reast_str_list_this) > 0:
        if len(tmp_reast_str_list_this) > 1 and tmp_reast_str_list_this[0] in ['+', '-', '*', '/', '^']:
            flag_para_mode = '1'
            tmp_value = '0'
            tmp_op = tmp_reast_str_list_this[0]
            [tmp_value, tmp_reast_str_list_this] = OlivaDiceCore.msgReply.getNumberPara(tmp_reast_str_list_this[1:])

            # 应用优势/劣势 - 使用 kh/kl
            if advantage_mode == 'advantage':
                tmp_value = '2D20kh%s%s' % (tmp_op, tmp_value)
            elif advantage_mode == 'disadvantage':
                tmp_value = '2D20kl%s%s' % (tmp_op, tmp_value)
            else:
                tmp_value = '1D20%s%s' % (tmp_op, tmp_value)

            tmp_reast_str_list_this = OlivaDiceCore.msgReply.skipSpaceStart(tmp_reast_str_list_this)
        elif len(tmp_reast_str_list_this) > 1 and tmp_reast_str_list_this[0] in ['=']:
            flag_para_mode = '2'
            [tmp_value, tmp_reast_str_list_this] = OlivaDiceCore.msgReply.getExpression(tmp_reast_str_list_this[1:])
            tmp_reast_str_list_this = OlivaDiceCore.msgReply.skipSpaceStart(tmp_reast_str_list_this)
        elif tmp_reast_str_list_this[0].isdigit():
            flag_para_mode = '3'
            tmp_value = '0'
            [tmp_value, tmp_reast_str_list_this] = OlivaDiceCore.msgReply.getNumberPara(tmp_reast_str_list_this)
            tmp_reast_str_list_this = OlivaDiceCore.msgReply.skipSpaceStart(tmp_reast_str_list_this)
        else:
            # 检查是否是 "名称+修正值" 或 "名称-修正值" 的格式（如: 龙+8）
            modifier_match = re.match(r'^(.+?)([+\-]\d+)$', tmp_reast_str_list_this)
            if modifier_match:
                # 提取名称和修正值
                tmp_name = modifier_match.group(1).strip()
                modifier = modifier_match.group(2)
                flag_para_mode = '4'  # NOQA: F841
                tmp_op = modifier[0]
                tmp_value = modifier[1:]

                # 应用优势/劣势
                if advantage_mode == 'advantage':
                    tmp_value = '2D20kh%s%s' % (tmp_op, tmp_value)
                elif advantage_mode == 'disadvantage':
                    tmp_value = '2D20kl%s%s' % (tmp_op, tmp_value)
                else:
                    tmp_value = '1D20%s%s' % (tmp_op, tmp_value)

                tmp_reast_str_list_this = ''  # 名称已经提取

        tmp_reast_str_list_this = tmp_reast_str_list_this.strip(' ')
        if tmp_reast_str_list_this == '':
            # 如果 tmp_name 还没有赋值（即 flag_para_mode != '4'），则使用角色卡
            if tmp_name is None:
                OlivaDiceCore.msgReplyModel.setPcNoteOrRecData(
                    plugin_event=plugin_event,
                    tmp_pc_id=tmp_pc_id,
                    tmp_pc_platform=tmp_pc_platform,
                    tmp_hagID=tmp_hagID,
                    dictTValue=dictTValue,
                    dictStrCustom=dictStrCustom,
                    keyName='mappingRecord',
                    tmp_key='先攻',
                    tmp_value=tmp_value,
                    flag_mode='rec',
                    enableFalse=False,
                )
                tmp_pcHash = OlivaDiceCore.pcCard.getPcHash(tmp_pc_id, tmp_pc_platform)
                tmp_pc_name = OlivaDiceCore.pcCard.pcCardDataGetSelectionKey(tmp_pcHash, tmp_hagID)
                tmp_name = tmp_pc_name
        else:
            tmp_name = tmp_reast_str_list_this
            tmp_name = OlivaDiceCore.pcCard.fixName(tmp_name)
            if not OlivaDiceCore.pcCard.checkPcName(tmp_name):
                tmp_name = None
    else:
        # 未提供表达式与名称：取当前选中人物卡记录的「先攻」值作为表达式
        tmp_value = None
        tmp_pcHash = OlivaDiceCore.pcCard.getPcHash(tmp_pc_id, tmp_pc_platform)
        tmp_pc_name = OlivaDiceCore.pcCard.pcCardDataGetSelectionKey(tmp_pcHash, tmp_hagID)
        if tmp_pc_name is not None:
            tmp_value_dict = OlivaDiceCore.pcCard.pcCardDataGetTemplateDataByKey(
                pcHash=tmp_pcHash,
                pcCardName=tmp_pc_name,
                dataKey='mappingRecord',
                resDefault={},
            )
            # 人物卡数据可能被手工改坏成非字典，此时按「没有记录」处理而不是抛异常
            if not isinstance(tmp_value_dict, dict):
                tmp_value_dict = {}
            if '先攻' in tmp_value_dict:
                tmp_value = tmp_value_dict['先攻']
                tmp_name = tmp_pc_name

    tmp_value_final = None
    display_detail = None

    if tmp_value:
        # 使用 onedice 直接处理 kh/kl
        tmp_value_rd = OlivaDiceCore.onedice.RD(tmp_value)
        tmp_value_rd.roll()
        if tmp_value_rd.resError is None:
            tmp_value_final = tmp_value_rd.resInt
            # 获取详细的投掷过程字符串
            if tmp_value_rd.resDetail is not None:
                display_detail = tmp_value_rd.resDetail

    if tmp_name is not None and tmp_value_final is not None:
        setUserConfigForInit(
            tmp_hagID=tmp_hagID,
            tmp_pc_platform=tmp_pc_platform,
            bot_hash=plugin_event.bot_info.hash,
            config_key='groupInitList',
            init_name=tmp_name,
            init_value=tmp_value_final,
        )
        setUserConfigForInit(
            tmp_hagID=tmp_hagID,
            tmp_pc_platform=tmp_pc_platform,
            bot_hash=plugin_event.bot_info.hash,
            config_key='groupInitParaList',
            init_name=tmp_name,
            init_value=tmp_value,
        )
        setUserConfigForInit(
            tmp_hagID=tmp_hagID,
            tmp_pc_platform=tmp_pc_platform,
            bot_hash=plugin_event.bot_info.hash,
            config_key='groupInitUserList',
            init_name=tmp_name,
            init_value={'userId': tmp_pc_id, 'platform': tmp_pc_platform},
        )

        # 格式化结果显示 - 使用 onedice 的详细结果
        if display_detail:
            display_value = f'{display_detail}={tmp_value_final}'
        else:
            display_value = f'{tmp_value}={tmp_value_final}'

        dictTValue['tId'] = str(count)
        dictTValue['tSubName'] = tmp_name
        dictTValue['tSubResult'] = display_value
        result_list.append(
            OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strPcInitShowNode'], dictTValue)
        )
        return True

    return False


def setUserConfigForInit(tmp_hagID, tmp_pc_platform, bot_hash, config_key, init_name, init_value, save=True):
    tmp_groupHash = OlivaDiceCore.userConfig.getUserHash(userId=tmp_hagID, userType='group', platform=tmp_pc_platform)
    with OlivaDiceCore.userConfig.gUserConfigLock:
        tmp_groupInitList_list = OlivaDiceCore.userConfig.getUserConfigByKey(
            userId=tmp_hagID, userType='group', platform=tmp_pc_platform, userConfigKey=config_key, botHash=bot_hash
        )
        tmp_groupInitList_list = dict(tmp_groupInitList_list) if isinstance(tmp_groupInitList_list, dict) else {}
        tmp_groupInitList_list[init_name] = init_value
        OlivaDiceCore.userConfig.setUserConfigByKey(
            userId=tmp_hagID,
            userType='group',
            platform=tmp_pc_platform,
            userConfigKey=config_key,
            userConfigValue=tmp_groupInitList_list,
            botHash=bot_hash,
        )
    if save:
        OlivaDiceCore.userConfig.writeUserConfigByUserHash(userHash=tmp_groupHash)


def getNoteFormat(data: str, pcHash: str, hagID):
    res = data
    tmp_pc_name = OlivaDiceCore.pcCard.pcCardDataGetSelectionKey(pcHash, hagID)
    if tmp_pc_name is not None:
        res = res.replace('{tName}', '%s' % tmp_pc_name)
    tmp_dict_pc_card = OlivaDiceCore.pcCard.pcCardDataGetByPcName(pcHash, hagId=hagID)
    for skill_name in tmp_dict_pc_card:
        res = res.replace('{%s}' % skill_name, '%d' % tmp_dict_pc_card[skill_name])
    tmp_value = 99
    if '克苏鲁神话' in tmp_dict_pc_card:
        tmp_value = 99 - tmp_dict_pc_card['克苏鲁神话']
    res = res.replace('{SANMAX}', '%d' % (tmp_value))
    return res


"""
team指令部分
"""


# Team成员信息格式化辅助函数
def format_team_member_display(user_name, pc_name, dictStrCustom, template_key='strTeamMemberFormat', **kwargs):
    """格式化团队成员显示信息的通用函数"""
    display_pc_name = pc_name if pc_name else user_name
    format_dict = {'tUserName': user_name, 'tPcName': display_pc_name, **kwargs}
    return OlivaDiceCore.msgCustomManager.formatReplySTR(
        dictStrCustom.get(template_key, '[{tUserName}] - [{tPcName}]'), format_dict
    )


def replyTEAM_command(plugin_event, Proc, valDict):
    tmp_reast_str = valDict['tmp_reast_str']
    flag_is_from_master = valDict['flag_is_from_master']
    flag_is_from_group_admin = valDict['flag_is_from_group_admin']
    tmp_hagID = valDict['tmp_hagID']
    dictTValue = valDict['dictTValue']
    dictStrCustom = valDict['dictStrCustom']
    tmp_reast_str = OlivaDiceCore.msgReply.getMatchWordStartRight(tmp_reast_str, 'team')
    tmp_reast_str = OlivaDiceCore.msgReply.skipSpaceStart(tmp_reast_str)
    # 解析 team 名字
    team_name = None
    team_config = OlivaDiceCore.userConfig.getUserConfigByKey(
        userId=tmp_hagID,
        userType='group',
        platform=plugin_event.platform['platform'],
        userConfigKey='teamConfig',
        botHash=plugin_event.bot_info.hash,
        default={},
    )
    # 按名称长度降序排序，优先匹配更长的名称
    sorted_team_names = sorted(team_config.keys(), key=lambda x: -len(x))
    for candidate in sorted_team_names:
        if tmp_reast_str.startswith(candidate):
            team_name = candidate
            tmp_reast_str = tmp_reast_str[len(candidate) :].strip()
            break
    if OlivaDiceCore.msgReply.isMatchWordStart(tmp_reast_str, 'show'):
        team_show(plugin_event, tmp_reast_str, tmp_hagID, dictTValue, dictStrCustom, team_name)
    elif OlivaDiceCore.msgReply.isMatchWordStart(tmp_reast_str, 'list'):
        team_list(plugin_event, tmp_hagID, dictTValue, dictStrCustom)
    elif OlivaDiceCore.msgReply.isMatchWordStart(tmp_reast_str, 'rm'):
        team_remove(
            plugin_event,
            tmp_reast_str,
            tmp_hagID,
            flag_is_from_group_admin,
            flag_is_from_master,
            dictTValue,
            dictStrCustom,
            team_name,
        )
    elif OlivaDiceCore.msgReply.isMatchWordStart(tmp_reast_str, 'del'):
        team_delete(
            plugin_event,
            tmp_reast_str,
            tmp_hagID,
            flag_is_from_group_admin,
            flag_is_from_master,
            dictTValue,
            dictStrCustom,
            team_name,
        )
    elif OlivaDiceCore.msgReply.isMatchWordStart(tmp_reast_str, ['clear', 'clr']):
        team_clear(
            plugin_event,
            tmp_reast_str,
            tmp_hagID,
            flag_is_from_group_admin,
            flag_is_from_master,
            dictTValue,
            dictStrCustom,
            team_name,
        )
    elif OlivaDiceCore.msgReply.isMatchWordStart(tmp_reast_str, ['at', 'call']):
        team_at(plugin_event, tmp_reast_str, tmp_hagID, dictTValue, dictStrCustom, team_name)
    elif OlivaDiceCore.msgReply.isMatchWordStart(tmp_reast_str, 'set'):
        team_set(plugin_event, tmp_reast_str, tmp_hagID, dictTValue, dictStrCustom, team_name)
    elif OlivaDiceCore.msgReply.isMatchWordStart(tmp_reast_str, ['sort', 'arr']):
        team_sort(plugin_event, tmp_reast_str, tmp_hagID, dictTValue, dictStrCustom, team_name)
    elif OlivaDiceCore.msgReply.isMatchWordStart(tmp_reast_str, 'rename'):
        team_rename(plugin_event, tmp_reast_str, tmp_hagID, dictTValue, dictStrCustom)
    elif OlivaDiceCore.msgReply.isMatchWordStart(tmp_reast_str, ['st', 'pc']):
        team_st(plugin_event, tmp_reast_str, tmp_hagID, dictTValue, dictStrCustom, team_name)
    elif OlivaDiceCore.msgReply.isMatchWordStart(tmp_reast_str, ['ra', 'rc']):
        team_ra(plugin_event, tmp_reast_str, tmp_hagID, dictTValue, dictStrCustom, team_name)
    elif OlivaDiceCore.msgReply.isMatchWordStart(tmp_reast_str, 'sc'):
        team_sc(plugin_event, tmp_reast_str, tmp_hagID, dictTValue, dictStrCustom, team_name)
    elif OlivaDiceCore.msgReply.isMatchWordStart(tmp_reast_str, 'r'):
        team_r(plugin_event, tmp_reast_str, tmp_hagID, dictTValue, dictStrCustom, team_name)
    elif OlivaDiceCore.msgReply.isMatchWordStart(tmp_reast_str, 'help', fullMatch=True):
        OlivaDiceCore.msgReply.replyMsgLazyHelpByEvent(plugin_event, 'team')
    else:
        # 主动入队语法: .team (小队名) (add) me (小队名)，未命中时回退为小队创建
        [flag_team_join_self, team_name] = parse_team_join_self(tmp_reast_str, team_name)
        if flag_team_join_self:
            team_add_me(plugin_event, tmp_reast_str, tmp_hagID, dictTValue, dictStrCustom, team_name)
        else:
            # 兼容 .team add [@成员……] 形式——剥离可选的 add 前缀后交给 team_create
            tmp_create_str = tmp_reast_str
            if OlivaDiceCore.msgReply.isMatchWordStart(tmp_create_str, 'add'):
                tmp_create_str = OlivaDiceCore.msgReply.getMatchWordStartRight(tmp_create_str, 'add')
                tmp_create_str = OlivaDiceCore.msgReply.skipSpaceStart(tmp_create_str)
            team_create(plugin_event, tmp_create_str, tmp_hagID, dictTValue, dictStrCustom, team_name)


def parse_team_join_self(tmp_reast_str, team_name):
    """
    解析 .team 主动入队语法: (add) me (小队名)
    小队名可由 replyTEAM_command 前置解析（已有小队），或放在 me 之后（支持新小队名）
    返回 [是否命中主动入队语法, 解析后的小队名(未指定时为None)]
    """
    res_flag = False
    res_team_name = team_name
    tmp_str = tmp_reast_str
    # 去掉可选的 add 前缀
    if OlivaDiceCore.msgReply.isMatchWordStart(tmp_str, 'add'):
        tmp_str = OlivaDiceCore.msgReply.getMatchWordStartRight(tmp_str, 'add')
        tmp_str = OlivaDiceCore.msgReply.skipSpaceStart(tmp_str)
    # 开头匹配 me（前缀匹配，与项目内其他子指令的 isMatchWordStart 用法一致）
    if OlivaDiceCore.msgReply.isMatchWordStart(tmp_str, 'me'):
        res_flag = True
        tmp_str = OlivaDiceCore.msgReply.getMatchWordStartRight(tmp_str, 'me')
        tmp_str = OlivaDiceCore.msgReply.skipSpaceStart(tmp_str)
        if res_team_name is None and tmp_str != '':
            res_team_name = tmp_str
    # 后缀形式: .team 新小队名 me / .team 新小队名 add me
    # me 在结尾，使用字符串处理（与 team_at/team_set 等子指令的 "动作 小队名" 风格一致）
    if not res_flag:
        tmp_str_strip = tmp_str.strip()
        if tmp_str_strip.lower() == 'me' or tmp_str_strip.lower().endswith(' me'):
            res_flag = True
            prefix = tmp_str_strip[:-3].strip() if tmp_str_strip.lower().endswith(' me') else ''
            if prefix != '':
                # 去掉末尾可能残留的 add（支持 .team 新小队名 add me 形式）
                if prefix.lower().endswith(' add') or prefix.lower() == 'add':
                    prefix = prefix[: -len('add')].strip()
                if res_team_name is None:
                    res_team_name = prefix
    return [res_flag, res_team_name]


def team_add_me(plugin_event, tmp_reast_str, tmp_hagID, dictTValue, dictStrCustom, team_name):
    # 用户主动加入小队: .team (小队名) (add) me (小队名)
    # 成员 id 与 at 解析结果保持一致，统一存为字符串
    tmp_member_id = str(plugin_event.data.user_id)
    team_config = OlivaDiceCore.userConfig.getUserConfigByKey(
        userId=tmp_hagID,
        userType='group',
        platform=plugin_event.platform['platform'],
        userConfigKey='teamConfig',
        botHash=plugin_event.bot_info.hash,
        default={},
    )
    active_team = OlivaDiceCore.userConfig.getUserConfigByKey(
        userId=tmp_hagID,
        userType='group',
        platform=plugin_event.platform['platform'],
        userConfigKey='activeTeam',
        botHash=plugin_event.bot_info.hash,
    )
    # 未指定小队时加入当前活跃小队；没有活跃小队时创建默认小队
    if team_name is None or team_name == '':
        if active_team is None:
            team_name = 'default'
        else:
            team_name = active_team
    # 小队不存在时创建小队并设为活跃小队，存在时仅更新成员
    if team_name not in team_config:
        team_config[team_name] = {'members': [tmp_member_id], 'created': int(time.time())}
        OlivaDiceCore.userConfig.setUserConfigByKey(
            userConfigKey='activeTeam',
            userConfigValue=team_name,
            botHash=plugin_event.bot_info.hash,
            userId=tmp_hagID,
            userType='group',
            platform=plugin_event.platform['platform'],
        )
    else:
        existing_members = set(team_config[team_name]['members'])
        existing_members.add(tmp_member_id)
        team_config[team_name]['members'] = list(existing_members)
    OlivaDiceCore.userConfig.setUserConfigByKey(
        userConfigKey='teamConfig',
        userConfigValue=team_config,
        botHash=plugin_event.bot_info.hash,
        userId=tmp_hagID,
        userType='group',
        platform=plugin_event.platform['platform'],
    )
    OlivaDiceCore.userConfig.writeUserConfigByUserHash(
        userHash=OlivaDiceCore.userConfig.getUserHash(
            userId=tmp_hagID, userType='group', platform=plugin_event.platform['platform']
        )
    )
    # 复用 team_create 的回复词与成员列表格式
    members = team_config[team_name]['members']
    member_info = []
    index = 1
    for member_id in members:
        # 获取用户名称
        user_name = get_user_name(plugin_event, member_id)
        # 获取当前人物卡
        pc_hash = OlivaDiceCore.pcCard.getPcHash(member_id, plugin_event.platform['platform'])
        pc_name = OlivaDiceCore.pcCard.pcCardDataGetSelectionKey(pc_hash, tmp_hagID)
        member_display = format_team_member_display(
            user_name, pc_name, dictStrCustom, 'strTeamMemberFormatWithIndex', tIndex=f'{index}'
        )
        member_info.append(member_display)
        index += 1
    dictTValue['tTeamName'] = team_name
    dictTValue['tMemberCount'] = str(len(members))
    dictTValue['tMembers'] = '\n'.join(member_info)
    OlivaDiceCore.msgReply.replyMsg(
        plugin_event, OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strTeamCreated'], dictTValue)
    )


def team_create(plugin_event, tmp_reast_str, tmp_hagID, dictTValue, dictStrCustom, team_name):
    tmp_reast_str_para = OlivOS.messageAPI.Message_templet('old_string', tmp_reast_str)
    members = []
    if not team_name:
        # 解析小队名称
        if len(tmp_reast_str_para.data) > 0 and isinstance(tmp_reast_str_para.data[0], OlivOS.messageAPI.PARA.text):
            team_name = tmp_reast_str_para.data[0].data['text'].strip()
            if team_name == '':
                team_name = None
    # 解析成员;@全体成员/无效 at 段静默忽略,不计入小队
    for part in tmp_reast_str_para.data:
        if isinstance(part, OlivOS.messageAPI.PARA.at):
            tmp_at_id = str(part.data.get('id', ''))
            if tmp_at_id in ['', 'all', 'everyone']:
                continue
            members.append(tmp_at_id)
    if team_name is None and not members:
        OlivaDiceCore.msgReply.replyMsgLazyHelpByEvent(plugin_event, 'team')
        return
    team_config = OlivaDiceCore.userConfig.getUserConfigByKey(
        userId=tmp_hagID,
        userType='group',
        platform=plugin_event.platform['platform'],
        userConfigKey='teamConfig',
        botHash=plugin_event.bot_info.hash,
        default={},
    )
    active_team = OlivaDiceCore.userConfig.getUserConfigByKey(
        userId=tmp_hagID,
        userType='group',
        platform=plugin_event.platform['platform'],
        userConfigKey='activeTeam',
        botHash=plugin_event.bot_info.hash,
    )
    # 处理默认小队名称
    if team_name is None:
        if active_team is None:
            team_name = 'default'
        else:
            team_name = active_team
    # 创建或更新小队
    if team_name not in team_config:
        team_config[team_name] = {'members': list(set(members)), 'created': int(time.time())}
        # 设置新小队为活跃小队
        OlivaDiceCore.userConfig.setUserConfigByKey(
            userConfigKey='activeTeam',
            userConfigValue=team_name,
            botHash=plugin_event.bot_info.hash,
            userId=tmp_hagID,
            userType='group',
            platform=plugin_event.platform['platform'],
        )
    else:
        # 更新现有小队
        existing_members = set(team_config[team_name]['members'])
        new_members = set(members)
        team_config[team_name]['members'] = list(existing_members | new_members)
    OlivaDiceCore.userConfig.setUserConfigByKey(
        userConfigKey='teamConfig',
        userConfigValue=team_config,
        botHash=plugin_event.bot_info.hash,
        userId=tmp_hagID,
        userType='group',
        platform=plugin_event.platform['platform'],
    )
    OlivaDiceCore.userConfig.writeUserConfigByUserHash(
        userHash=OlivaDiceCore.userConfig.getUserHash(
            userId=tmp_hagID, userType='group', platform=plugin_event.platform['platform']
        )
    )
    # 获取成员信息
    members = team_config[team_name]['members']
    member_info = []
    index = 1
    if not members:
        dictTValue['tTeamName'] = team_name
        tmp_empty_msg = OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strTeamEmpty'], dictTValue)
        member_info.append(tmp_empty_msg)
    else:
        for member_id in members:
            # 获取用户名称
            user_name = get_user_name(plugin_event, member_id)
            # 获取当前人物卡
            pc_hash = OlivaDiceCore.pcCard.getPcHash(member_id, plugin_event.platform['platform'])
            pc_name = OlivaDiceCore.pcCard.pcCardDataGetSelectionKey(pc_hash, tmp_hagID)
            member_display = format_team_member_display(
                user_name, pc_name, dictStrCustom, 'strTeamMemberFormatWithIndex', tIndex=f'{index}'
            )
            member_info.append(member_display)
            index += 1
    dictTValue['tTeamName'] = team_name
    dictTValue['tMemberCount'] = str(len(members))
    dictTValue['tMembers'] = '\n'.join(member_info)
    OlivaDiceCore.msgReply.replyMsg(
        plugin_event, OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strTeamCreated'], dictTValue)
    )


def team_show(plugin_event, tmp_reast_str, tmp_hagID, dictTValue, dictStrCustom, team_name):
    tmp_reast_str = OlivaDiceCore.msgReply.getMatchWordStartRight(tmp_reast_str, 'show')
    tmp_reast_str = OlivaDiceCore.msgReply.skipSpaceStart(tmp_reast_str)
    if not team_name:
        team_name = tmp_reast_str.strip()
    team_config = OlivaDiceCore.userConfig.getUserConfigByKey(
        userId=tmp_hagID,
        userType='group',
        platform=plugin_event.platform['platform'],
        userConfigKey='teamConfig',
        botHash=plugin_event.bot_info.hash,
        default={},
    )
    active_team = OlivaDiceCore.userConfig.getUserConfigByKey(
        userId=tmp_hagID,
        userType='group',
        platform=plugin_event.platform['platform'],
        userConfigKey='activeTeam',
        botHash=plugin_event.bot_info.hash,
    )
    if not team_name:
        if active_team is None:
            OlivaDiceCore.msgReply.replyMsg(
                plugin_event,
                OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strNoActiveTeam'], dictTValue),
            )
            return
        team_name = active_team
    # 检查小队是否存在
    if team_name not in team_config:
        dictTValue['tTeamName'] = team_name
        OlivaDiceCore.msgReply.replyMsg(
            plugin_event, OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strTeamNotFound'], dictTValue)
        )
        return
    # 获取成员信息
    members = team_config[team_name]['members']
    if not members:
        dictTValue['tTeamName'] = team_name
        OlivaDiceCore.msgReply.replyMsg(
            plugin_event, OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strTeamEmpty'], dictTValue)
        )
        return
    member_info = []
    index = 1
    for member_id in members:
        # 获取用户名称
        user_name = get_user_name(plugin_event, member_id)
        # 获取当前人物卡
        pc_hash = OlivaDiceCore.pcCard.getPcHash(member_id, plugin_event.platform['platform'])
        pc_name = OlivaDiceCore.pcCard.pcCardDataGetSelectionKey(pc_hash, tmp_hagID)
        member_display = format_team_member_display(
            user_name, pc_name, dictStrCustom, 'strTeamMemberFormatWithIndex', tIndex=f'{index}'
        )
        member_info.append(member_display)
        index += 1
    dictTValue['tTeamName'] = team_name
    dictTValue['tMemberCount'] = str(len(members))
    dictTValue['tMembers'] = '\n'.join(member_info)
    OlivaDiceCore.msgReply.replyMsg(
        plugin_event, OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strTeamShow'], dictTValue)
    )


def team_list(plugin_event, tmp_hagID, dictTValue, dictStrCustom):
    team_config = OlivaDiceCore.userConfig.getUserConfigByKey(
        userId=tmp_hagID,
        userType='group',
        platform=plugin_event.platform['platform'],
        userConfigKey='teamConfig',
        botHash=plugin_event.bot_info.hash,
        default={},
    )
    active_team = OlivaDiceCore.userConfig.getUserConfigByKey(
        userId=tmp_hagID,
        userType='group',
        platform=plugin_event.platform['platform'],
        userConfigKey='activeTeam',
        botHash=plugin_event.bot_info.hash,
    )
    # 构建小队列表
    team_list = []
    for team_name, team_data in team_config.items():
        member_count = len(team_data['members'])
        active_indicator = ' (活跃)' if team_name == active_team else ''
        team_list.append(f'{team_name}{active_indicator} - {member_count}名成员')
    if not team_list:
        OlivaDiceCore.msgReply.replyMsg(
            plugin_event, OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strNoTeams'], dictTValue)
        )
        return
    dictTValue['tTeamCount'] = str(len(team_list))
    dictTValue['tTeamList'] = '\n'.join(team_list)
    OlivaDiceCore.msgReply.replyMsg(
        plugin_event, OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strTeamList'], dictTValue)
    )


def team_remove(
    plugin_event,
    tmp_reast_str,
    tmp_hagID,
    flag_is_from_group_admin,
    flag_is_from_master,
    dictTValue,
    dictStrCustom,
    team_name,
):
    # if not (flag_is_from_group_admin or flag_is_from_master):
    #     OlivaDiceCore.msgReply.replyMsg(plugin_event, OlivaDiceCore.msgCustomManager.formatReplySTR(
    #         dictStrCustom['strNeedAdmin'], dictTValue
    #     ))
    #     return
    tmp_reast_str = OlivaDiceCore.msgReply.getMatchWordStartRight(tmp_reast_str, 'rm')
    tmp_reast_str = OlivaDiceCore.msgReply.skipSpaceStart(tmp_reast_str)
    tmp_reast_str_para = OlivOS.messageAPI.Message_templet('old_string', tmp_reast_str)
    members_to_remove = []
    if not team_name:
        # 解析小队名称
        if len(tmp_reast_str_para.data) > 0 and isinstance(tmp_reast_str_para.data[0], OlivOS.messageAPI.PARA.text):
            team_name = tmp_reast_str_para.data[0].data['text'].strip()
            if team_name == '':
                team_name = None
    # 解析要移除的成员;@全体成员/无效 at 段静默忽略
    for part in tmp_reast_str_para.data:
        if isinstance(part, OlivOS.messageAPI.PARA.at):
            tmp_at_id = str(part.data.get('id', ''))
            if tmp_at_id in ['', 'all', 'everyone']:
                continue
            members_to_remove.append(tmp_at_id)
    if team_name is None and not members_to_remove:
        OlivaDiceCore.msgReply.replyMsgLazyHelpByEvent(plugin_event, 'team')
        return
    team_config = OlivaDiceCore.userConfig.getUserConfigByKey(
        userId=tmp_hagID,
        userType='group',
        platform=plugin_event.platform['platform'],
        userConfigKey='teamConfig',
        botHash=plugin_event.bot_info.hash,
        default={},
    )
    active_team = OlivaDiceCore.userConfig.getUserConfigByKey(
        userId=tmp_hagID,
        userType='group',
        platform=plugin_event.platform['platform'],
        userConfigKey='activeTeam',
        botHash=plugin_event.bot_info.hash,
    )
    # 确定小队名称
    if team_name is None:
        if active_team is None:
            OlivaDiceCore.msgReply.replyMsg(
                plugin_event,
                OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strNoActiveTeam'], dictTValue),
            )
            return
        team_name = active_team
    if team_name not in team_config:
        dictTValue['tTeamName'] = team_name
        OlivaDiceCore.msgReply.replyMsg(
            plugin_event, OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strTeamNotFound'], dictTValue)
        )
        return
    # 移除成员
    current_members = set(team_config[team_name]['members'])
    removed_members = []
    if not current_members:
        dictTValue['tTeamName'] = team_name
        OlivaDiceCore.msgReply.replyMsg(
            plugin_event, OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strTeamEmpty'], dictTValue)
        )
        return
    for member_id in members_to_remove:
        if member_id in current_members:
            current_members.remove(member_id)
            removed_members.append(member_id)
    team_config[team_name]['members'] = list(current_members)
    OlivaDiceCore.userConfig.setUserConfigByKey(
        userConfigKey='teamConfig',
        userConfigValue=team_config,
        botHash=plugin_event.bot_info.hash,
        userId=tmp_hagID,
        userType='group',
        platform=plugin_event.platform['platform'],
    )
    OlivaDiceCore.userConfig.writeUserConfigByUserHash(
        userHash=OlivaDiceCore.userConfig.getUserHash(
            userId=tmp_hagID, userType='group', platform=plugin_event.platform['platform']
        )
    )
    if not removed_members:
        OlivaDiceCore.msgReply.replyMsg(
            plugin_event,
            OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strNoMembersRemoved'], dictTValue),
        )
        return
    removed_names = []
    for member_id in removed_members:
        # 获取用户名称
        user_name = get_user_name(plugin_event, member_id)
        # 获取人物卡名
        pc_hash = OlivaDiceCore.pcCard.getPcHash(member_id, plugin_event.platform['platform'])
        pc_name = OlivaDiceCore.pcCard.pcCardDataGetSelectionKey(pc_hash, tmp_hagID)
        display_name = (
            format_team_member_display(user_name, pc_name, dictStrCustom, 'strTeamSkillUpdateMemberFormat')
            .replace('->', '')
            .replace(':', '')
        )
        removed_names.append(display_name)
    # 获取成员信息
    members = team_config[team_name]['members']
    member_info = []
    index = 1
    if not members:
        dictTValue['tTeamName'] = team_name
        tmp_empty_msg = OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strTeamEmpty'], dictTValue)
        member_info.append(tmp_empty_msg)
    else:
        for member_id in members:
            # 获取用户名称
            user_name = get_user_name(plugin_event, member_id)
            # 获取当前人物卡
            pc_hash = OlivaDiceCore.pcCard.getPcHash(member_id, plugin_event.platform['platform'])
            pc_name = OlivaDiceCore.pcCard.pcCardDataGetSelectionKey(pc_hash, tmp_hagID)
            member_display = format_team_member_display(
                user_name, pc_name, dictStrCustom, 'strTeamMemberFormatWithIndex', tIndex=f'{index}'
            )
            member_info.append(member_display)
            index += 1
    dictTValue['tTeamName'] = team_name
    dictTValue['tRemovedCount'] = str(len(removed_members))
    dictTValue['tRemovedMembers'] = '\n'.join(removed_names)
    dictTValue['tMemberCount'] = str(len(members))
    dictTValue['tMembers'] = '\n'.join(member_info)
    OlivaDiceCore.msgReply.replyMsg(
        plugin_event, OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strMembersRemoved'], dictTValue)
    )


def team_delete(
    plugin_event,
    tmp_reast_str,
    tmp_hagID,
    flag_is_from_group_admin,
    flag_is_from_master,
    dictTValue,
    dictStrCustom,
    team_name,
):
    # if not (flag_is_from_group_admin or flag_is_from_master):
    #     OlivaDiceCore.msgReply.replyMsg(plugin_event, OlivaDiceCore.msgCustomManager.formatReplySTR(
    #         dictStrCustom['strNeedAdmin'], dictTValue
    #     ))
    #     return
    tmp_reast_str = OlivaDiceCore.msgReply.getMatchWordStartRight(tmp_reast_str, 'del')
    tmp_reast_str = OlivaDiceCore.msgReply.skipSpaceStart(tmp_reast_str)
    if not team_name:
        team_name = tmp_reast_str.strip()
    team_config = OlivaDiceCore.userConfig.getUserConfigByKey(
        userId=tmp_hagID,
        userType='group',
        platform=plugin_event.platform['platform'],
        userConfigKey='teamConfig',
        botHash=plugin_event.bot_info.hash,
        default={},
    )
    active_team = OlivaDiceCore.userConfig.getUserConfigByKey(
        userId=tmp_hagID,
        userType='group',
        platform=plugin_event.platform['platform'],
        userConfigKey='activeTeam',
        botHash=plugin_event.bot_info.hash,
    )
    # 确定小队名称
    if team_name == '':
        if active_team is None:
            OlivaDiceCore.msgReply.replyMsg(
                plugin_event,
                OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strNoActiveTeam'], dictTValue),
            )
            return
        team_name = active_team
    if team_name not in team_config:
        dictTValue['tTeamName'] = team_name
        OlivaDiceCore.msgReply.replyMsg(
            plugin_event, OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strTeamNotFound'], dictTValue)
        )
        return

    # 删除小队
    del team_config[team_name]
    # 处理活跃小队
    if active_team == team_name:
        if team_config:
            # 设置第一个小队为活跃小队
            new_active_team = list(team_config.keys())[0]
            OlivaDiceCore.userConfig.setUserConfigByKey(
                userConfigKey='activeTeam',
                userConfigValue=new_active_team,
                botHash=plugin_event.bot_info.hash,
                userId=tmp_hagID,
                userType='group',
                platform=plugin_event.platform['platform'],
            )
        else:
            # 没有其他小队，清除活跃小队
            OlivaDiceCore.userConfig.setUserConfigByKey(
                userConfigKey='activeTeam',
                userConfigValue=None,
                botHash=plugin_event.bot_info.hash,
                userId=tmp_hagID,
                userType='group',
                platform=plugin_event.platform['platform'],
            )
    # 保存配置
    OlivaDiceCore.userConfig.setUserConfigByKey(
        userConfigKey='teamConfig',
        userConfigValue=team_config,
        botHash=plugin_event.bot_info.hash,
        userId=tmp_hagID,
        userType='group',
        platform=plugin_event.platform['platform'],
    )
    OlivaDiceCore.userConfig.writeUserConfigByUserHash(
        userHash=OlivaDiceCore.userConfig.getUserHash(
            userId=tmp_hagID, userType='group', platform=plugin_event.platform['platform']
        )
    )
    dictTValue['tTeamName'] = team_name
    OlivaDiceCore.msgReply.replyMsg(
        plugin_event, OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strTeamDeleted'], dictTValue)
    )


def team_clear(
    plugin_event,
    tmp_reast_str,
    tmp_hagID,
    flag_is_from_group_admin,
    flag_is_from_master,
    dictTValue,
    dictStrCustom,
    team_name,
):
    # if not (flag_is_from_group_admin or flag_is_from_master):
    #     OlivaDiceCore.msgReply.replyMsg(plugin_event, OlivaDiceCore.msgCustomManager.formatReplySTR(
    #         dictStrCustom['strNeedAdmin'], dictTValue
    #     ))
    #     return
    tmp_reast_str = OlivaDiceCore.msgReply.getMatchWordStartRight(tmp_reast_str, ['clear', 'clr'])
    tmp_reast_str = OlivaDiceCore.msgReply.skipSpaceStart(tmp_reast_str)
    if not team_name:
        team_name = tmp_reast_str.strip()
    team_config = OlivaDiceCore.userConfig.getUserConfigByKey(
        userId=tmp_hagID,
        userType='group',
        platform=plugin_event.platform['platform'],
        userConfigKey='teamConfig',
        botHash=plugin_event.bot_info.hash,
        default={},
    )
    active_team = OlivaDiceCore.userConfig.getUserConfigByKey(
        userId=tmp_hagID,
        userType='group',
        platform=plugin_event.platform['platform'],
        userConfigKey='activeTeam',
        botHash=plugin_event.bot_info.hash,
    )
    # 确定小队名称
    if team_name == '':
        if active_team is None:
            OlivaDiceCore.msgReply.replyMsg(
                plugin_event,
                OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strNoActiveTeam'], dictTValue),
            )
            return
        team_name = active_team
    if team_name not in team_config:
        dictTValue['tTeamName'] = team_name
        OlivaDiceCore.msgReply.replyMsg(
            plugin_event, OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strTeamNotFound'], dictTValue)
        )
        return
    # 清除成员
    team_config[team_name]['members'] = []
    OlivaDiceCore.userConfig.setUserConfigByKey(
        userConfigKey='teamConfig',
        userConfigValue=team_config,
        botHash=plugin_event.bot_info.hash,
        userId=tmp_hagID,
        userType='group',
        platform=plugin_event.platform['platform'],
    )
    OlivaDiceCore.userConfig.writeUserConfigByUserHash(
        userHash=OlivaDiceCore.userConfig.getUserHash(
            userId=tmp_hagID, userType='group', platform=plugin_event.platform['platform']
        )
    )
    dictTValue['tTeamName'] = team_name
    OlivaDiceCore.msgReply.replyMsg(
        plugin_event, OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strTeamCleared'], dictTValue)
    )


def team_at(plugin_event, tmp_reast_str, tmp_hagID, dictTValue, dictStrCustom, team_name):
    tmp_reast_str = OlivaDiceCore.msgReply.getMatchWordStartRight(tmp_reast_str, ['at', 'call'])
    tmp_reast_str = OlivaDiceCore.msgReply.skipSpaceStart(tmp_reast_str)
    if not team_name:
        team_name = tmp_reast_str.strip()
    team_config = OlivaDiceCore.userConfig.getUserConfigByKey(
        userId=tmp_hagID,
        userType='group',
        platform=plugin_event.platform['platform'],
        userConfigKey='teamConfig',
        botHash=plugin_event.bot_info.hash,
        default={},
    )
    active_team = OlivaDiceCore.userConfig.getUserConfigByKey(
        userId=tmp_hagID,
        userType='group',
        platform=plugin_event.platform['platform'],
        userConfigKey='activeTeam',
        botHash=plugin_event.bot_info.hash,
    )

    # 确定小队名称
    if team_name == '':
        if active_team is None:
            OlivaDiceCore.msgReply.replyMsg(
                plugin_event,
                OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strNoActiveTeam'], dictTValue),
            )
            return
        team_name = active_team

    # 检查小队是否存在
    if team_name not in team_config:
        dictTValue['tTeamName'] = team_name
        OlivaDiceCore.msgReply.replyMsg(
            plugin_event, OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strTeamNotFound'], dictTValue)
        )
        return
    members = team_config[team_name]['members']
    if not members:
        dictTValue['tTeamName'] = team_name
        OlivaDiceCore.msgReply.replyMsg(
            plugin_event, OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strTeamEmpty'], dictTValue)
        )
        return

    # at 实现：使用标准 CQ 码 via replyMsg，replyMsg 内部会根据平台选择发送通路
    # 历史数据中可能混入 all/空 id 等无效成员,输出时静默跳过,避免 at 全体
    at_members_str = ''
    for member_id in members:
        if str(member_id) in ['', 'all', 'everyone']:
            continue
        at_para = OlivOS.messageAPI.PARA.at(str(member_id))
        at_str = at_para.get_string_by_key('CQ')
        at_members_str += at_str
    dictTValue['tTeamName'] = team_name
    dictTValue['tAtMembers'] = at_members_str
    reply_str = OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strTeamAt'], dictTValue)
    OlivaDiceCore.msgReply.replyMsg(plugin_event, reply_str)


def team_set(plugin_event, tmp_reast_str, tmp_hagID, dictTValue, dictStrCustom, team_name):
    tmp_reast_str = OlivaDiceCore.msgReply.getMatchWordStartRight(tmp_reast_str, 'set')
    tmp_reast_str = OlivaDiceCore.msgReply.skipSpaceStart(tmp_reast_str)
    if not team_name:
        team_name = tmp_reast_str.strip()
    team_config = OlivaDiceCore.userConfig.getUserConfigByKey(
        userId=tmp_hagID,
        userType='group',
        platform=plugin_event.platform['platform'],
        userConfigKey='teamConfig',
        botHash=plugin_event.bot_info.hash,
        default={},
    )

    # 首先尝试直接切换
    if team_name in team_config:
        # 设置活跃小队
        OlivaDiceCore.userConfig.setUserConfigByKey(
            userConfigKey='activeTeam',
            userConfigValue=team_name,
            botHash=plugin_event.bot_info.hash,
            userId=tmp_hagID,
            userType='group',
            platform=plugin_event.platform['platform'],
        )
        OlivaDiceCore.userConfig.writeUserConfigByUserHash(
            userHash=OlivaDiceCore.userConfig.getUserHash(
                userId=tmp_hagID, userType='group', platform=plugin_event.platform['platform']
            )
        )
        dictTValue['tTeamName'] = team_name
        OlivaDiceCore.msgReply.replyMsg(
            plugin_event, OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strTeamSetActive'], dictTValue)
        )
    else:
        # 如果直接切换失败，尝试模糊搜索
        team_list = list(team_config.keys())
        if len(team_list) > 0:
            dictTValue['tUserName'] = plugin_event.data.sender['name']
            dictTValue['tTeamName'] = team_name
            selected_team_name = OlivaDiceCore.helpDoc.fuzzySearchAndSelect(
                key_str=team_name,
                item_list=team_list,
                bot_hash=plugin_event.bot_info.hash,
                plugin_event=plugin_event,
                strRecommendKey='strTeamSetRecommend',
                strErrorKey='strTeamNotFound',
                dictStrCustom=dictStrCustom,
                dictTValue=dictTValue,
            )
            # 如果用户选择了某个小队，切换到该小队
            if selected_team_name is not None:
                OlivaDiceCore.userConfig.setUserConfigByKey(
                    userConfigKey='activeTeam',
                    userConfigValue=selected_team_name,
                    botHash=plugin_event.bot_info.hash,
                    userId=tmp_hagID,
                    userType='group',
                    platform=plugin_event.platform['platform'],
                )
                OlivaDiceCore.userConfig.writeUserConfigByUserHash(
                    userHash=OlivaDiceCore.userConfig.getUserHash(
                        userId=tmp_hagID, userType='group', platform=plugin_event.platform['platform']
                    )
                )
                dictTValue['tTeamName'] = selected_team_name
                OlivaDiceCore.msgReply.replyMsg(
                    plugin_event,
                    OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strTeamSetActive'], dictTValue),
                )
        else:
            # 如果没有任何小队，显示错误
            dictTValue['tTeamName'] = team_name
            OlivaDiceCore.msgReply.replyMsg(
                plugin_event,
                OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strTeamNotFound'], dictTValue),
            )


def team_sort(plugin_event, tmp_reast_str, tmp_hagID, dictTValue, dictStrCustom, team_name):
    tmp_reast_str = OlivaDiceCore.msgReply.getMatchWordStartRight(tmp_reast_str, ['sort', 'arr'])
    tmp_reast_str = OlivaDiceCore.msgReply.skipSpaceStart(tmp_reast_str)

    team_config = OlivaDiceCore.userConfig.getUserConfigByKey(
        userId=tmp_hagID,
        userType='group',
        platform=plugin_event.platform['platform'],
        userConfigKey='teamConfig',
        botHash=plugin_event.bot_info.hash,
        default={},
    )
    active_team = OlivaDiceCore.userConfig.getUserConfigByKey(
        userId=tmp_hagID,
        userType='group',
        platform=plugin_event.platform['platform'],
        userConfigKey='activeTeam',
        botHash=plugin_event.bot_info.hash,
    )
    skill_name = tmp_reast_str.strip()
    if not team_name:
        # 按名称长度降序排序，优先匹配更长的名称
        sorted_team_names = sorted(team_config.keys(), key=lambda x: -len(x))
        # 尝试匹配小队名称
        for candidate in sorted_team_names:
            if tmp_reast_str.startswith(candidate):
                team_name = candidate
                skill_name = tmp_reast_str[len(candidate) :].strip()
                break
    if team_name is None:
        if active_team is None:
            OlivaDiceCore.msgReply.replyMsg(
                plugin_event,
                OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strNoActiveTeam'], dictTValue),
            )
            return
        team_name = active_team
        skill_name = tmp_reast_str.strip()
    if not team_name and not skill_name:
        OlivaDiceCore.msgReply.replyMsgLazyHelpByEvent(plugin_event, 'team')
        return
    if not skill_name:
        OlivaDiceCore.msgReply.replyMsg(
            plugin_event,
            OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strTeamSortNeedSkill'], dictTValue),
        )
        return
    skill_name = skill_name.upper()
    members = team_config[team_name]['members']
    if not members:
        dictTValue['tTeamName'] = team_name
        OlivaDiceCore.msgReply.replyMsg(
            plugin_event, OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strTeamEmpty'], dictTValue)
        )
        return
    # 收集成员信息并获取技能值
    member_info_list = []
    for original_index, member_id in enumerate(members):
        user_name = get_user_name(plugin_event, member_id)

        pc_hash = OlivaDiceCore.pcCard.getPcHash(member_id, plugin_event.platform['platform'])
        pc_name = OlivaDiceCore.pcCard.pcCardDataGetSelectionKey(pc_hash, tmp_hagID)
        skill_value = 0
        if pc_name:
            skill_value = OlivaDiceCore.pcCard.pcCardDataGetBySkillName(pc_hash, skill_name, hagId=tmp_hagID)
            if skill_value is None:
                skill_value = 0
        member_info_list.append({
            'id': member_id,
            'name': user_name,
            'pc_name': pc_name,
            'skill_value': skill_value,
            'original_index': original_index,
        })
    # 按技能值降序排序
    member_info_list.sort(key=lambda x: (-x['skill_value'], x['original_index']))
    result_lines = []
    for index, member in enumerate(member_info_list, 1):
        line = format_team_member_display(
            member['name'],
            member['pc_name'],
            dictStrCustom,
            'strTeamSortMemberFormat',
            tIndex=index,
            tSkillName=skill_name,
            tSkillValue=member['skill_value'],
        )
        result_lines.append(line)
    dictTValue['tTeamName'] = team_name
    dictTValue['tSkillName'] = skill_name
    dictTValue['tSortResult'] = '\n'.join(result_lines)
    reply_str = OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strTeamSortResult'], dictTValue)
    OlivaDiceCore.msgReply.replyMsg(plugin_event, reply_str)


def team_rename(plugin_event, tmp_reast_str, tmp_hagID, dictTValue, dictStrCustom):
    tmp_reast_str = OlivaDiceCore.msgReply.getMatchWordStartRight(tmp_reast_str, 'rename')
    tmp_reast_str = OlivaDiceCore.msgReply.skipSpaceStart(tmp_reast_str)
    team_config = OlivaDiceCore.userConfig.getUserConfigByKey(
        userId=tmp_hagID,
        userType='group',
        platform=plugin_event.platform['platform'],
        userConfigKey='teamConfig',
        botHash=plugin_event.bot_info.hash,
        default={},
    )
    active_team = OlivaDiceCore.userConfig.getUserConfigByKey(
        userId=tmp_hagID,
        userType='group',
        platform=plugin_event.platform['platform'],
        userConfigKey='activeTeam',
        botHash=plugin_event.bot_info.hash,
    )
    old_name = None
    new_name = None
    # 检查是否包含 '/' 分隔符
    if '/' in tmp_reast_str:
        # 新名字/旧名字
        parts = tmp_reast_str.split('/', 1)
        new_name = parts[0].strip()
        old_name = parts[1].strip()
    else:
        # 新名字（重命名活跃小队）
        new_name = tmp_reast_str.strip()
        old_name = active_team
    if not new_name:
        OlivaDiceCore.msgReply.replyMsg(
            plugin_event,
            OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strTeamRenameNeedNewName'], dictTValue),
        )
        return
    if not old_name:
        OlivaDiceCore.msgReply.replyMsg(
            plugin_event, OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strNoActiveTeam'], dictTValue)
        )
        return
    # 检查旧小队是否存在
    if old_name not in team_config:
        dictTValue['tTeamName'] = old_name
        OlivaDiceCore.msgReply.replyMsg(
            plugin_event, OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strTeamNotFound'], dictTValue)
        )
        return
    # 检查新名称是否已存在
    if new_name in team_config:
        dictTValue['tTeamName'] = new_name
        OlivaDiceCore.msgReply.replyMsg(
            plugin_event, OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strTeamNameExists'], dictTValue)
        )
        return
    team_config[new_name] = team_config.pop(old_name)
    # 更新活跃小队
    if active_team == old_name:
        OlivaDiceCore.userConfig.setUserConfigByKey(
            userConfigKey='activeTeam',
            userConfigValue=new_name,
            botHash=plugin_event.bot_info.hash,
            userId=tmp_hagID,
            userType='group',
            platform=plugin_event.platform['platform'],
        )
    OlivaDiceCore.userConfig.setUserConfigByKey(
        userConfigKey='teamConfig',
        userConfigValue=team_config,
        botHash=plugin_event.bot_info.hash,
        userId=tmp_hagID,
        userType='group',
        platform=plugin_event.platform['platform'],
    )
    OlivaDiceCore.userConfig.writeUserConfigByUserHash(
        userHash=OlivaDiceCore.userConfig.getUserHash(
            userId=tmp_hagID, userType='group', platform=plugin_event.platform['platform']
        )
    )
    dictTValue['tOldTeamName'] = old_name
    dictTValue['tNewTeamName'] = new_name
    OlivaDiceCore.msgReply.replyMsg(
        plugin_event, OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strTeamRenamed'], dictTValue)
    )


def team_st(plugin_event, tmp_reast_str, tmp_hagID, dictTValue, dictStrCustom, team_name):
    tmp_reast_str = OlivaDiceCore.msgReply.getMatchWordStartRight(tmp_reast_str, ['st', 'pc'])
    tmp_reast_str = OlivaDiceCore.msgReply.skipSpaceStart(tmp_reast_str)
    team_config = OlivaDiceCore.userConfig.getUserConfigByKey(
        userId=tmp_hagID,
        userType='group',
        platform=plugin_event.platform['platform'],
        userConfigKey='teamConfig',
        botHash=plugin_event.bot_info.hash,
        default={},
    )
    active_team = OlivaDiceCore.userConfig.getUserConfigByKey(
        userId=tmp_hagID,
        userType='group',
        platform=plugin_event.platform['platform'],
        userConfigKey='activeTeam',
        botHash=plugin_event.bot_info.hash,
    )
    skill_name = tmp_reast_str.strip()
    if not team_name:
        # 按名称长度降序排序，优先匹配更长的名称
        sorted_team_names = sorted(team_config.keys(), key=lambda x: -len(x))
        # 尝试匹配小队名称
        for candidate in sorted_team_names:
            if tmp_reast_str.startswith(candidate):
                team_name = candidate
                skill_name = tmp_reast_str[len(candidate) :].strip()
                break
    if team_name is None:
        if active_team is None:
            OlivaDiceCore.msgReply.replyMsg(
                plugin_event,
                OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strNoActiveTeam'], dictTValue),
            )
            return
        team_name = active_team
        skill_name = tmp_reast_str.strip()
    if not skill_name:
        OlivaDiceCore.msgReply.replyMsgLazyHelpByEvent(plugin_event, 'team')
        return
    # 先抽出 &映射，剩余部分按普通技能解析
    skill_name, team_mapping_updates = OlivaDiceCore.msgReply.extract_st_mapping_updates(skill_name)
    skill_name = skill_name.strip()
    if not skill_name and not team_mapping_updates:
        OlivaDiceCore.msgReply.replyMsgLazyHelpByEvent(plugin_event, 'team')
        return
    if team_name not in team_config:
        dictTValue['tTeamName'] = team_name
        OlivaDiceCore.msgReply.replyMsg(
            plugin_event, OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strTeamNotFound'], dictTValue)
        )
        return
    # 获取所有成员的技能列表并去重
    all_pc_skill_names = set()
    for member_id in team_config[team_name]['members']:
        tmp_pcHash = OlivaDiceCore.pcCard.getPcHash(member_id, plugin_event.platform['platform'])
        pc_skills = OlivaDiceCore.pcCard.pcCardDataGetByPcName(tmp_pcHash, hagId=tmp_hagID)
        for tmp_skill_name in pc_skills:
            if not tmp_skill_name.startswith('__'):
                # 移除技能名中的数字
                clean_skill_name = re.sub(r'\d+', '', tmp_skill_name).upper()
                all_pc_skill_names.add(clean_skill_name)
    # 预处理字符串，在特定字母先查找技能名，找到技能名后添加空格
    processed_skill_ops = skill_name
    for start_char in OlivaDiceCore.pcCardData.arrPcCardLetterStart:
        i = 0
        while i < len(processed_skill_ops):
            if processed_skill_ops[i].lower() == start_char.lower():
                max_len = 0
                for skill in sorted(all_pc_skill_names, key=len, reverse=True):
                    if skill.startswith(start_char.upper()) and processed_skill_ops[i:].upper().startswith(skill):
                        # 特殊处理以d开头的技能名
                        if (
                            start_char.upper() == 'D'
                            and len(skill) == 1
                            and i + 1 < len(processed_skill_ops)
                            and processed_skill_ops[i + 1].isdigit()
                        ):
                            i += 1
                            break
                        if len(skill) > max_len:
                            max_len = len(skill)
                            break
                if max_len > 0:
                    # 在匹配的技能名前添加空格
                    processed_skill_ops = processed_skill_ops[:i] + ' ' + processed_skill_ops[i:]
                    i += max_len + 1
                else:
                    i += 1
            else:
                i += 1
    # 解析多项技能操作
    op_list = op_list_get()
    assignment_symbols = ['=', ':', '：']  # 赋值符号
    all_op_list = op_list + assignment_symbols  # 所有操作符
    skill_updates = []
    # 分割技能操作
    current_pos = 0
    while current_pos < len(processed_skill_ops):
        # 查找技能名结束位置（遇到操作符或数字）
        skill_end_pos = -1
        for i in range(current_pos, len(processed_skill_ops)):
            # 如果遇到操作符或数字
            if processed_skill_ops[i] in all_op_list or processed_skill_ops[i].isdigit():
                skill_end_pos = i
                break
        if skill_end_pos == -1:
            # 末尾技能名未接数字/表达式时，自动视为 0
            skill_name = processed_skill_ops[current_pos:].strip()
            if skill_name:
                skill_name = OlivaDiceCore.pcCard.fixName(skill_name, flagMode='skillName')
                clean_skill_name = re.sub(r'\d+', '', skill_name).upper()
                if clean_skill_name:
                    skill_updates.append((clean_skill_name, '', '0'))
            break

        # 处理技能名和表达式
        if processed_skill_ops[skill_end_pos].isdigit() or processed_skill_ops[skill_end_pos] in all_op_list:
            # 检查是否是d后面跟着数字的情况
            tmp_skill_name_part = processed_skill_ops[current_pos:skill_end_pos].strip()
            if (
                tmp_skill_name_part.upper() == 'D'
                and skill_end_pos < len(processed_skill_ops)
                and processed_skill_ops[skill_end_pos].isdigit()
            ):
                current_pos = skill_end_pos  # 跳过这个d，不视为技能名
                continue
            # 查找完整的表达式
            expr_end_pos = skill_end_pos
            in_dice_expr = False
            op = ''
            # 如果是赋值符号(= : ：)，记录并跳过它
            if processed_skill_ops[skill_end_pos] in assignment_symbols:
                op = ''
                expr_end_pos += 1
            elif processed_skill_ops[skill_end_pos] in op_list:
                op = processed_skill_ops[skill_end_pos]
                expr_end_pos += 1
            else:
                op = ''
            # 继续提取表达式的数值部分
            while expr_end_pos < len(processed_skill_ops):
                char = processed_skill_ops[expr_end_pos]
                if char.upper() == 'D':
                    in_dice_expr = True
                    expr_end_pos += 1
                    continue
                if char.isdigit() or (in_dice_expr and char in op_list) or char in op_list:
                    expr_end_pos += 1
                else:
                    break

            skill_name = processed_skill_ops[current_pos:skill_end_pos].strip()

            # 根据操作符确定表达式的起始位置
            if processed_skill_ops[skill_end_pos] in all_op_list:
                # 如果是操作符,表达式从操作符后面开始(已经在上面 expr_end_pos += 1 跳过了)
                expr_str = processed_skill_ops[skill_end_pos + 1 : expr_end_pos].strip()
            else:
                # 如果直接是数字,表达式从当前位置开始
                expr_str = processed_skill_ops[skill_end_pos:expr_end_pos].strip()

            if skill_name and expr_str:
                skill_name = OlivaDiceCore.pcCard.fixName(skill_name, flagMode='skillName')
                # 移除技能名中的数字
                clean_skill_name = re.sub(r'\d+', '', skill_name).upper()
                skill_updates.append((clean_skill_name, op, expr_str))
            current_pos = expr_end_pos
        else:
            current_pos = skill_end_pos + 1
    if not skill_updates and not team_mapping_updates:
        OlivaDiceCore.msgReply.replyMsgLazyHelpByEvent(plugin_event, 'team')
        return

    members = team_config[team_name]['members']
    results = []
    special_skills = []
    entry_count = 0
    # 处理每个成员
    for member_id in members:
        tmp_pc_id = member_id
        tmp_pc_platform = plugin_event.platform['platform']
        tmp_pcHash = OlivaDiceCore.pcCard.getPcHash(tmp_pc_id, tmp_pc_platform)
        tmp_pc_name = OlivaDiceCore.pcCard.pcCardDataGetSelectionKey(tmp_pcHash, tmp_hagID)
        if not tmp_pc_name:
            # 如果没有人物卡，使用默认名称
            tmp_pc_name = OlivaDiceCore.userConfig.getUserConfigByKey(
                userId=tmp_pc_id,
                userType='user',
                platform=tmp_pc_platform,
                userConfigKey='userName',
                botHash=plugin_event.bot_info.hash,
                default=f'用户{member_id}',
            )
        member_results = []
        # 批量写入映射
        if team_mapping_updates:
            tmp_mappingRecord = OlivaDiceCore.pcCard.pcCardDataGetTemplateDataByKey(
                pcHash=tmp_pcHash, pcCardName=tmp_pc_name, dataKey='mappingRecord', resDefault={}
            )
            mapping_count = 0
            for map_name, map_expr in team_mapping_updates:
                map_name_fix = OlivaDiceCore.pcCard.fixName(map_name)
                if not OlivaDiceCore.pcCard.checkPcName(map_name_fix):
                    continue
                tmp_mappingRecord[map_name_fix] = map_expr
                mapping_count += 1
                member_results.append(f'[映射{map_name_fix}]: {map_expr}')
            if OlivaDiceCore.pcCard.pcCardDataSetTemplateDataByKey(
                pcHash=tmp_pcHash, pcCardName=tmp_pc_name, dataKey='mappingRecord', dataContent=tmp_mappingRecord
            ):
                entry_count += mapping_count
        for skill_name, op, expr_str in skill_updates:
            # 获取当前技能值
            current_value = OlivaDiceCore.pcCard.pcCardDataGetBySkillName(tmp_pcHash, skill_name, hagId=tmp_hagID)
            if current_value is None:
                current_value = 0
            # 处理表达式
            # 如果 op 为空字符串（直接赋值），直接使用 expr_str；否则使用 current_value + op + expr_str
            if op == '':
                rd_para_str = expr_str
            else:
                rd_para_str = str(current_value) + op + expr_str
            tmp_template_name = OlivaDiceCore.pcCard.pcCardDataGetTemplateKey(tmp_pcHash, tmp_pc_name)
            tmp_template_customDefault = None
            if tmp_template_name:
                tmp_template = OlivaDiceCore.pcCard.pcCardDataGetTemplateByKey(tmp_template_name)
                if 'customDefault' in tmp_template:
                    tmp_template_customDefault = tmp_template['customDefault']
            rd_para = OlivaDiceCore.onedice.RD(rd_para_str, tmp_template_customDefault)
            rd_para.roll()
            if rd_para.resError is None:
                new_value = rd_para.resInt
                OlivaDiceCore.pcCard.pcCardDataSetBySkillName(
                    tmp_pcHash, skill_name, new_value, tmp_pc_name, hagId=tmp_hagID
                )
                entry_count += 1
                # 检查是否为特殊技能
                tmp_pcCardRule = 'default'
                if tmp_pc_name is not None:
                    tmp_pcCardRule_new = OlivaDiceCore.pcCard.pcCardDataGetTemplateKey(tmp_pcHash, tmp_pc_name)
                    if tmp_pcCardRule_new:
                        tmp_pcCardRule = tmp_pcCardRule_new
                if tmp_pcCardRule in OlivaDiceCore.pcCardData.dictPcCardMappingSpecial:
                    if skill_name in [
                        skill for skill in OlivaDiceCore.pcCardData.dictPcCardMappingSpecial[tmp_pcCardRule]
                    ]:
                        special_skills.append(skill_name)
                if op:
                    skill_update_detail = format_skill_update_roll(rd_para_str, rd_para)
                else:
                    skill_update_detail = f'{current_value} -> {new_value}'
                member_results.append(
                    OlivaDiceCore.msgCustomManager.formatReplySTR(
                        dictStrCustom.get('strTeamSkillUpdateResultFormat', '{tSkillName}: {tDetail}'),
                        {
                            'tSkillName': skill_name,
                            'tOldValue': current_value,
                            'tNewValue': new_value,
                            'tDetail': skill_update_detail,
                        },
                    )
                )
            else:
                member_results.append(f"{skill_name}: 表达式错误 '{op}{expr_str}'")
        # 检查是否修改了SAN或克苏鲁神话技能，如果是则更新神话淬炼状态
        modified_skills = [skill_name for skill_name, op, expr_str in skill_updates]
        if 'SAN' in modified_skills or '克苏鲁神话' in modified_skills:
            OlivaDiceCore.pcCard.checkMythicHardening(tmp_pcHash, tmp_pc_name, tmp_hagID)
        OlivaDiceCore.msgReply.trigger_auto_sn_update(plugin_event, tmp_pc_id, tmp_pc_platform, tmp_hagID, dictTValue)
        user_name = get_user_name(plugin_event, member_id)
        if member_results:
            member_header = format_team_member_display(
                user_name, tmp_pc_name, dictStrCustom, 'strTeamSkillUpdateMemberFormat'
            )
            results.append(member_header + ':\n' + '\n'.join(member_results))
    dictTValue['tTeamName'] = team_name
    dictTValue['tEntryCount'] = entry_count
    dictTValue['tResults'] = '\n'.join(results)
    # 特殊技能提示
    if special_skills:
        dictTValue['tSpecialSkills'] = '、'.join([f'[{skill}]' for skill in set(special_skills)])
        special_notice = OlivaDiceCore.msgCustomManager.formatReplySTR(
            dictStrCustom['strPcSetSpecialSkills'], dictTValue
        )
    else:
        special_notice = ''
    reply_msg = (
        OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strTeamSkillUpdate'], dictTValue) + special_notice
    )
    OlivaDiceCore.msgReply.replyMsg(
        plugin_event, reply_msg, markdown_code=dictTValue.get('tResults')
    )


def team_ra(plugin_event, tmp_reast_str, tmp_hagID, dictTValue, dictStrCustom, team_name):
    tmp_reast_str = OlivaDiceCore.msgReply.getMatchWordStartRight(tmp_reast_str, ['ra', 'rc'])
    tmp_reast_str = OlivaDiceCore.msgReply.skipSpaceStart(tmp_reast_str)
    team_config = OlivaDiceCore.userConfig.getUserConfigByKey(
        userId=tmp_hagID,
        userType='group',
        platform=plugin_event.platform['platform'],
        userConfigKey='teamConfig',
        botHash=plugin_event.bot_info.hash,
        default={},
    )
    active_team = OlivaDiceCore.userConfig.getUserConfigByKey(
        userId=tmp_hagID,
        userType='group',
        platform=plugin_event.platform['platform'],
        userConfigKey='activeTeam',
        botHash=plugin_event.bot_info.hash,
    )
    skill_expr = tmp_reast_str
    if not team_name:
        # 按名称长度降序排序，优先匹配更长的名称
        sorted_team_names = sorted(team_config.keys(), key=lambda x: -len(x))
        for candidate in sorted_team_names:
            if tmp_reast_str.startswith(candidate):
                team_name = candidate
                skill_expr = tmp_reast_str[len(candidate) :].strip()
                break
    # 如果没有匹配到小队名称，使用活跃小队
    if team_name is None:
        if active_team is None:
            OlivaDiceCore.msgReply.replyMsg(
                plugin_event,
                OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strNoActiveTeam'], dictTValue),
            )
            return
        team_name = active_team
    if team_name not in team_config:
        dictTValue['tTeamName'] = team_name
        OlivaDiceCore.msgReply.replyMsg(
            plugin_event, OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strTeamNotFound'], dictTValue)
        )
        return
    skill_name = None
    difficulty = None
    bp_type = 0  # 0:无, 1:奖励骰, 2:惩罚骰
    bp_count = None
    # 处理奖励/惩罚骰
    if skill_expr.startswith(('b', 'B')):
        bp_type = 1
        skill_expr = skill_expr[1:]
        bp_digits = ''
        while skill_expr and skill_expr[0].isdigit():
            bp_digits += skill_expr[0]
            skill_expr = skill_expr[1:]
        bp_count = int(bp_digits) if bp_digits else 1
    elif skill_expr.startswith(('p', 'P')):
        bp_type = 2
        skill_expr = skill_expr[1:]
        bp_digits = ''
        while skill_expr and skill_expr[0].isdigit():
            bp_digits += skill_expr[0]
            skill_expr = skill_expr[1:]
        bp_count = int(bp_digits) if bp_digits else 1
    skill_expr = OlivaDiceCore.msgReply.skipSpaceStart(skill_expr)
    forced_roll, skill_expr = parse_forced_roll_prefix(skill_expr)
    # 检查是否没有指定技能
    if skill_expr == '' or skill_expr is None:
        OlivaDiceCore.msgReply.replyMsg(
            plugin_event,
            OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strTeamCheckResultNone'], dictTValue),
        )
        return
    # 解析难度前缀
    difficulty, skill_expr = difficulty_analyze(skill_expr)
    skill_expr, check_reason = split_check_reason(skill_expr)
    set_check_reason(dictTValue, check_reason)
    flag_groupTemplate = OlivaDiceCore.userConfig.getUserConfigByKey(
        userId=tmp_hagID,
        userType='group',
        platform=plugin_event.platform['platform'],
        userConfigKey='groupTemplate',
        botHash=plugin_event.bot_info.hash,
    )
    flag_groupTemplateRule = OlivaDiceCore.userConfig.getUserConfigByKey(
        userId=tmp_hagID,
        userType='group',
        platform=plugin_event.platform['platform'],
        userConfigKey='groupTemplateRule',
        botHash=plugin_event.bot_info.hash,
    )
    # 获取小队成员
    members = team_config[team_name]['members']
    if not members:
        dictTValue['tTeamName'] = team_name
        OlivaDiceCore.msgReply.replyMsg(
            plugin_event, OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strTeamEmpty'], dictTValue)
        )
        return
    # 为每个成员进行检定
    results = []
    for member_id in members:
        user_name = get_user_name(plugin_event, member_id)
        pc_hash = OlivaDiceCore.pcCard.getPcHash(member_id, plugin_event.platform['platform'])
        pc_name = OlivaDiceCore.pcCard.pcCardDataGetSelectionKey(pc_hash, tmp_hagID)
        display_name = format_team_member_display(user_name, pc_name, dictStrCustom, 'strTeamMemberFormat')
        # 构建骰子表达式
        rd_para_str = '1D100'
        if bp_type == 1:
            rd_para_str = 'B'
        elif bp_type == 2:
            rd_para_str = 'P'
        if bp_count is not None:
            rd_para_str += str(bp_count)
        # 模板与规则来源：群房规 > 人物卡设置 > 默认
        template_name = None
        template_rule_name = None
        if pc_name is not None:
            template_name = OlivaDiceCore.pcCard.pcCardDataGetTemplateKey(pc_hash, pc_name)
            template_rule_name = OlivaDiceCore.pcCard.pcCardDataGetTemplateRuleKey(pc_hash, pc_name)
        if flag_groupTemplate is not None:
            template_name = flag_groupTemplate
        if flag_groupTemplateRule is not None:
            template_rule_name = flag_groupTemplateRule
        template_name = template_name or 'default'
        template_rule_name = template_rule_name or 'default'
        template = OlivaDiceCore.pcCard.pcCardDataGetTemplateByKey(template_name)
        custom_default = None
        if template and 'customDefault' in template:
            custom_default = template['customDefault']
        skill_name, current_skill_value, expr_result_str, target_error = evaluate_check_target(
            skill_expr, pc_hash, tmp_hagID, custom_default, template_name, plugin_event.bot_info.hash
        )
        if target_error is not None:
            dictTValue['tRollPara'] = skill_expr
            error_reply = get_SkillCheckError(target_error, dictStrCustom, dictTValue)
            error_reply += OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strRollErrorHelp'], dictTValue)
            results.append({
                'name': display_name,
                'result_str': f'{display_name}: {error_reply}',
                'success_level': -1,
                'roll_value': 0,
                'skill_value': 0,
            })
            continue
        rd_para, roll_value, rd_para_str = roll_check_die(rd_para_str, forced_roll, custom_default)
        if rd_para is not None and rd_para.resError is not None:
            result_str = get_SkillCheckError(rd_para.resError, dictStrCustom, dictTValue)
            results.append({
                'name': display_name,
                'result_str': result_str,
                'success_level': -1,
                'roll_value': 0,
                'skill_value': 0,
            })
            continue
        roll_detail = check_roll_detail(rd_para) if rd_para is not None else ''
        skill_check_data = {'roll': roll_value, 'skill': current_skill_value}
        skill_check_type, skill_threshold = OlivaDiceCore.skillCheck.getSkillCheckByTemplate(
            skill_check_data, template, template_rule_name, difficulty
        )
        # 构建骰子详情
        dice_detail = f'{rd_para_str}={roll_value}'
        if roll_detail:
            dice_detail = f'{rd_para_str}={roll_detail}={roll_value}'
        skill_value_str = expr_result_str
        if difficulty:
            skill_value_str = f'{skill_threshold}({expr_result_str})'

        # 使用模板构造结果字符串
        skill_check_result = get_SkillCheckResult(
            skill_check_type,
            dictStrCustom,
            dictTValue,
            pc_hash,
            pc_name,
            user_id=member_id,
            skill_name=skill_name,
            platform=plugin_event.platform['platform'],
            botHash=plugin_event.bot_info.hash,
            hagId=tmp_hagID,
        )
        if skill_name:
            result_str = OlivaDiceCore.msgCustomManager.formatReplySTR(
                dictStrCustom.get(
                    'strTeamCheckMemberFormat',
                    '{tDisplayName}({tSkillName}: {tSkillValue}): {tDiceDetail}/{tSkillValue} {tResult}',
                ),
                {
                    'tDisplayName': display_name,
                    'tSkillName': skill_name,
                    'tSkillValue': skill_value_str,
                    'tDiceDetail': dice_detail,
                    'tResult': skill_check_result,
                },
            )
        else:
            result_str = OlivaDiceCore.msgCustomManager.formatReplySTR(
                dictStrCustom.get(
                    'strTeamCheckMemberFormatNoSkill', '{tDisplayName}: {tDiceDetail}/{tSkillValue} {tResult}'
                ),
                {
                    'tDisplayName': display_name,
                    'tSkillValue': skill_value_str,
                    'tDiceDetail': dice_detail,
                    'tResult': skill_check_result,
                },
            )
        # 处理enhanceList
        if skill_check_type in [
            OlivaDiceCore.skillCheck.resultType.SKILLCHECK_SUCCESS,
            OlivaDiceCore.skillCheck.resultType.SKILLCHECK_HARD_SUCCESS,
            OlivaDiceCore.skillCheck.resultType.SKILLCHECK_EXTREME_HARD_SUCCESS,
            OlivaDiceCore.skillCheck.resultType.SKILLCHECK_GREAT_SUCCESS,
        ]:
            if pc_name and skill_name and bp_type != 1:
                tmp_pcHash = OlivaDiceCore.pcCard.getPcHash(member_id, plugin_event.platform['platform'])
                tmp_enhanceList = OlivaDiceCore.pcCard.pcCardDataGetTemplateDataByKey(
                    tmp_pcHash, pc_name, 'enhanceList', []
                )
                tmp_skipEnhance_list = []
                if template_name:
                    tmp_template = OlivaDiceCore.pcCard.pcCardDataGetTemplateByKey(template_name)
                    if 'skillConfig' in tmp_template and 'skipEnhance' in tmp_template['skillConfig']:
                        if isinstance(tmp_template['skillConfig']['skipEnhance'], list):
                            tmp_skipEnhance_list = tmp_template['skillConfig']['skipEnhance']
                tmp_skill_name_core = OlivaDiceCore.pcCard.pcCardDataSkillNameMapper(
                    tmp_pcHash, skill_name, hagId=tmp_hagID
                )
                if tmp_skill_name_core not in tmp_enhanceList and tmp_skill_name_core not in tmp_skipEnhance_list:
                    tmp_enhanceList.append(tmp_skill_name_core)
                    OlivaDiceCore.pcCard.pcCardDataSetTemplateDataByKey(
                        tmp_pcHash, pc_name, 'enhanceList', tmp_enhanceList
                    )
        # 记录结果
        success_level = 0
        if skill_check_type in [
            OlivaDiceCore.skillCheck.resultType.SKILLCHECK_GREAT_SUCCESS,
            OlivaDiceCore.skillCheck.resultType.SKILLCHECK_EXTREME_HARD_SUCCESS,
            OlivaDiceCore.skillCheck.resultType.SKILLCHECK_HARD_SUCCESS,
            OlivaDiceCore.skillCheck.resultType.SKILLCHECK_SUCCESS,
        ]:
            success_level = 1
        results.append({
            'name': display_name,
            'result_str': result_str,
            'success_level': success_level,
            'roll_value': roll_value,
            'skill_value': current_skill_value,
        })
    # 没有结果
    if not results:
        reply_str = OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strTeamEmpty'], dictTValue)
        OlivaDiceCore.msgReply.replyMsg(plugin_event, reply_str)
        return
    # 排序结果：先按成功等级(成功在上)，再按roll值(小在上)，最后按技能值(大在上)
    results.sort(
        key=lambda x: (
            -x['success_level'],  # 成功在上
            x['roll_value'],  # roll值小在上
            -x['skill_value'],  # 技能值大在上
        )
    )
    if not dictTValue['tSkillName']:
        if skill_name:
            dictTValue['tSkillName'] = skill_name
        else:
            dictTValue['tSkillName'] = skill_expr
    # 构建最终输出
    result_lines = []
    for i, result in enumerate(results, 1):
        result_lines.append(f'{i}. {result["result_str"]}')
    dictTValue['tTeamName'] = team_name
    dictTValue['tResult'] = '\n'.join(result_lines)
    reply_str = OlivaDiceCore.msgCustomManager.formatReplySTR(
        OlivaDiceCore.msgReplyModel.skill_check_custom(dictStrCustom, 'strTeamCheckResult', dictTValue),
        dictTValue,
    )
    OlivaDiceCore.msgReply.replyMsg(plugin_event, reply_str)


def team_sc(plugin_event, tmp_reast_str, tmp_hagID, dictTValue, dictStrCustom, team_name):
    tmp_reast_str = OlivaDiceCore.msgReply.getMatchWordStartRight(tmp_reast_str, 'sc')
    tmp_reast_str = OlivaDiceCore.msgReply.skipSpaceStart(tmp_reast_str)
    # 处理奖励骰和惩罚骰
    flag_bp_type = 0  # 0:无 1:奖励骰 2:惩罚骰
    flag_bp_count = 1  # 骰子数量
    if OlivaDiceCore.msgReply.isMatchWordStart(tmp_reast_str, 'b'):
        flag_bp_type = 1
        tmp_reast_str = OlivaDiceCore.msgReply.getMatchWordStartRight(tmp_reast_str, 'b')
        # 检查是否有数字指定骰子数量
        bp_digits = ''
        while len(tmp_reast_str) > 0 and tmp_reast_str[0].isdigit():
            bp_digits += tmp_reast_str[0]
            tmp_reast_str = tmp_reast_str[1:]
        if bp_digits:
            flag_bp_count = int(bp_digits)
    elif OlivaDiceCore.msgReply.isMatchWordStart(tmp_reast_str, 'p'):
        flag_bp_type = 2
        tmp_reast_str = OlivaDiceCore.msgReply.getMatchWordStartRight(tmp_reast_str, 'p')
        # 检查是否有数字指定骰子数量
        bp_digits = ''
        while len(tmp_reast_str) > 0 and tmp_reast_str[0].isdigit():
            bp_digits += tmp_reast_str[0]
            tmp_reast_str = tmp_reast_str[1:]
        if bp_digits:
            flag_bp_count = int(bp_digits)
    tmp_reast_str = OlivaDiceCore.msgReply.skipSpaceStart(tmp_reast_str)
    team_config = OlivaDiceCore.userConfig.getUserConfigByKey(
        userId=tmp_hagID,
        userType='group',
        platform=plugin_event.platform['platform'],
        userConfigKey='teamConfig',
        botHash=plugin_event.bot_info.hash,
        default={},
    )
    active_team = OlivaDiceCore.userConfig.getUserConfigByKey(
        userId=tmp_hagID,
        userType='group',
        platform=plugin_event.platform['platform'],
        userConfigKey='activeTeam',
        botHash=plugin_event.bot_info.hash,
    )
    # 解析小队名称
    if not team_name:
        # 按名称长度降序排序，优先匹配更长的名称
        sorted_team_names = sorted(team_config.keys(), key=lambda x: -len(x))
        for candidate in sorted_team_names:
            if tmp_reast_str.startswith(candidate):
                team_name = candidate
                tmp_reast_str = tmp_reast_str[len(candidate) :].strip()
                break
    # 如果没有匹配到小队名称，使用活跃小队
    if team_name is None:
        if active_team is None:
            OlivaDiceCore.msgReply.replyMsg(
                plugin_event,
                OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strNoActiveTeam'], dictTValue),
            )
            return
        team_name = active_team
    # 检查小队是否存在
    if team_name not in team_config:
        dictTValue['tTeamName'] = team_name
        OlivaDiceCore.msgReply.replyMsg(
            plugin_event, OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strTeamNotFound'], dictTValue)
        )
        return
    forced_roll, tmp_reast_str = parse_forced_roll_prefix(tmp_reast_str)
    san_success, san_fail, parse_error = split_san_loss(tmp_reast_str)
    if parse_error is not None:
        dictTValue['tRollPara'] = tmp_reast_str
        error_reply = get_SkillCheckError(parse_error, dictStrCustom, dictTValue)
        error_reply += OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strRollErrorHelp'], dictTValue)
        OlivaDiceCore.msgReply.replyMsg(plugin_event, error_reply)
        return
    san_success = san_success or '0'
    san_fail = san_fail or '0'
    flag_groupTemplate = OlivaDiceCore.userConfig.getUserConfigByKey(
        userId=tmp_hagID,
        userType='group',
        platform=plugin_event.platform['platform'],
        userConfigKey='groupTemplate',
        botHash=plugin_event.bot_info.hash,
    )
    flag_groupTemplateRule = OlivaDiceCore.userConfig.getUserConfigByKey(
        userId=tmp_hagID,
        userType='group',
        platform=plugin_event.platform['platform'],
        userConfigKey='groupTemplateRule',
        botHash=plugin_event.bot_info.hash,
    )
    # 获取小队成员
    members = team_config[team_name]['members']
    if not members:
        dictTValue['tTeamName'] = team_name
        OlivaDiceCore.msgReply.replyMsg(
            plugin_event, OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strTeamEmpty'], dictTValue)
        )
        return
    # 构建骰子表达式
    rd_para_str = '1D100'
    if flag_bp_type == 1:
        rd_para_str = f'B{flag_bp_count}'
    elif flag_bp_type == 2:
        rd_para_str = f'P{flag_bp_count}'
    # 为每个成员进行sc检定
    results = []
    for member_id in members:
        tmp_pc_platform = plugin_event.platform['platform']
        # 获取用户信息
        user_name = get_user_name(plugin_event, member_id)
        pc_hash = OlivaDiceCore.pcCard.getPcHash(member_id, plugin_event.platform['platform'])
        pc_name = OlivaDiceCore.pcCard.pcCardDataGetSelectionKey(pc_hash, tmp_hagID)
        # 构建显示名称
        display_name = format_team_member_display(user_name, pc_name, dictStrCustom, 'strTeamMemberFormat')
        current_san = OlivaDiceCore.pcCard.pcCardDataGetBySkillName(pc_hash, 'SAN', hagId=tmp_hagID)
        if current_san is None:
            current_san = 0
        rd_para, roll_value, display_expression = roll_check_die(rd_para_str, forced_roll)
        dice_detail = f'{display_expression}={roll_value}'
        if rd_para is not None and rd_para.resDetail:
            dice_detail = f'{display_expression}={rd_para.resDetail}={roll_value}'
        if rd_para is not None and rd_para.resError is not None:
            # 检定出错
            dictTValue['tRollPara'] = rd_para_str
            result_str = get_SkillCheckError(rd_para.resError, dictStrCustom, dictTValue)
            result_str += OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strRollErrorHelp'], dictTValue)
            results.append({
                'name': display_name,
                'result_str': result_str,
                'success_level': -1,
                'roll_value': 0,
                'san_value': current_san,
                'san_loss': 0,
                'new_san': current_san,
            })
            continue
        skill_check_data = {'roll': roll_value, 'skill': current_san}
        # 获取检定结果
        # 模板与规则来源：群房规 > 人物卡设置 > 默认
        template_name = None
        template_rule_name = None
        if pc_name is not None:
            template_name = OlivaDiceCore.pcCard.pcCardDataGetTemplateKey(pc_hash, pc_name)
            template_rule_name = OlivaDiceCore.pcCard.pcCardDataGetTemplateRuleKey(pc_hash, pc_name)
        if flag_groupTemplate is not None:
            template_name = flag_groupTemplate
        if flag_groupTemplateRule is not None:
            template_rule_name = flag_groupTemplateRule
        template_name = template_name or 'COC7'
        template_rule_name = template_rule_name or 'default'
        template = OlivaDiceCore.pcCard.pcCardDataGetTemplateByKey(template_name)
        skill_check_type, _ = OlivaDiceCore.skillCheck.getSkillCheckByTemplate(
            skill_check_data, template, template_rule_name
        )
        if skill_check_type in [
            OlivaDiceCore.skillCheck.resultType.SKILLCHECK_EXTREME_HARD_SUCCESS,
            OlivaDiceCore.skillCheck.resultType.SKILLCHECK_HARD_SUCCESS,
        ]:
            skill_check_type = OlivaDiceCore.skillCheck.resultType.SKILLCHECK_SUCCESS
        success = skill_check_type in [
            OlivaDiceCore.skillCheck.resultType.SKILLCHECK_GREAT_SUCCESS,
            OlivaDiceCore.skillCheck.resultType.SKILLCHECK_SUCCESS,
        ]
        no_result = skill_check_type == OlivaDiceCore.skillCheck.resultType.SKILLCHECK_NOPE
        san_loss_expr = ''
        loss_rd = None
        if not no_result:
            san_loss_expr = san_success if success else san_fail
            loss_rd = OlivaDiceCore.onedice.RD(san_loss_expr)
            loss_rd.roll()
        if loss_rd is not None and loss_rd.resError is not None:
            dictTValue['tRollPara'] = san_loss_expr
            error_str = get_SkillCheckError(loss_rd.resError, dictStrCustom, dictTValue)
            error_str += OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strRollErrorHelp'], dictTValue)
            results.append({
                'name': display_name,
                'result_str': f'{display_name}(SAN:{current_san}): {dice_detail}/{current_san}\n{error_str}',
                'success_level': -1,
                'roll_value': roll_value,
                'san_value': current_san,
                'san_loss': 0,
                'new_san': current_san,
            })
            continue
        great_failed_infinite = (
            skill_check_type == OlivaDiceCore.skillCheck.resultType.SKILLCHECK_GREAT_FAIL
            and loss_rd.resIntMaxType == OlivaDiceCore.onedice.RD.resExtremeType.INT_POSITIVE_INFINITE
        )
        san_loss = 0
        if success or skill_check_type == OlivaDiceCore.skillCheck.resultType.SKILLCHECK_FAIL:
            san_loss = loss_rd.resInt
        elif skill_check_type == OlivaDiceCore.skillCheck.resultType.SKILLCHECK_GREAT_FAIL:
            san_loss = current_san if great_failed_infinite else loss_rd.resIntMax
        # 保存原始损失值
        original_san_loss = san_loss
        # 检查神话淬炼状态
        is_mh_enabled = OlivaDiceCore.userConfig.getUserConfigByKey(
            userId=tmp_hagID,
            userType='group',
            platform=plugin_event.platform['platform'],
            userConfigKey='mythicHardeningEnable',
            botHash=plugin_event.bot_info.hash,
        )
        is_mythic_hardened = False
        if not no_result:
            OlivaDiceCore.pcCard.checkMythicHardening(pc_hash, pc_name, tmp_hagID)
            is_mythic_hardened = OlivaDiceCore.pcCard.getMythicHardeningStatus(pc_hash, pc_name)
        if is_mh_enabled and is_mythic_hardened and san_loss > 0 and not great_failed_infinite:
            san_loss = math.ceil(san_loss / 2.0)
        # 更新SAN值
        new_san = max(0, current_san - san_loss)
        if not no_result:
            OlivaDiceCore.pcCard.pcCardDataSetBySkillName(pc_hash, 'SAN', new_san, pc_name, hagId=tmp_hagID)
            OlivaDiceCore.msgReply.trigger_auto_sn_update(
                plugin_event, member_id, tmp_pc_platform, tmp_hagID, dictTValue
            )
        skill_check_result = get_SkillCheckResult(
            skill_check_type,
            dictStrCustom,
            dictTValue,
            pc_hash,
            pc_name,
            user_id=member_id,
            skill_name='SAN',
            platform=tmp_pc_platform,
            botHash=plugin_event.bot_info.hash,
            hagId=tmp_hagID,
        )

        # 使用模板构造结果字符串
        result_str = (
            OlivaDiceCore.msgCustomManager.formatReplySTR(
                dictStrCustom.get(
                    'strTeamSCMemberFormat',
                    '{tDisplayName}(SAN:{tCurrentSan}): {tDiceDetail}/{tCurrentSan}'
                    '\nSAN: {tCurrentSan} -> {tNewSan}(损失{tSanLoss}点)',
                ),
                {
                    'tDisplayName': display_name,
                    'tCurrentSan': current_san,
                    'tDiceDetail': dice_detail,
                    'tNewSan': new_san,
                    'tSanLoss': san_loss,
                    'tSanLossExpr': san_loss_expr,
                },
            )
            + skill_check_result
        )
        # 添加神话淬炼提示
        if is_mh_enabled and is_mythic_hardened and original_san_loss > 0 and san_loss != original_san_loss:
            mh_dict = {'tOriginalLoss': str(original_san_loss), 'tActualLoss': str(san_loss)}
            result_str += OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strMHEffect'], mh_dict)
        success_level = 0
        if skill_check_type in [
            OlivaDiceCore.skillCheck.resultType.SKILLCHECK_GREAT_SUCCESS,
            OlivaDiceCore.skillCheck.resultType.SKILLCHECK_SUCCESS,
        ]:
            success_level = 1
        results.append({
            'name': display_name,
            'result_str': result_str,
            'success_level': success_level,
            'roll_value': roll_value,
            'san_value': current_san,
            'san_loss': san_loss,
            'new_san': new_san,
        })
    # 排序结果：先按成功等级(成功在上)，再按roll值(小在上)，最后按SAN值(大在上)
    results.sort(
        key=lambda x: (
            -x['success_level'],  # 成功在上
            x['roll_value'],  # roll值小在上
            -x['san_value'],  # SAN值大在上
        )
    )
    result_lines = []
    for i, result in enumerate(results, 1):
        result_lines.append(f'{i}. {result["result_str"]}')
    dictTValue['tTeamName'] = team_name
    dictTValue['tResult'] = '\n'.join(result_lines)
    reply_str = OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strTeamSCResult'], dictTValue)
    OlivaDiceCore.msgReply.replyMsg(plugin_event, reply_str)


def team_r(plugin_event, tmp_reast_str, tmp_hagID, dictTValue, dictStrCustom, team_name):
    tmp_reast_str = OlivaDiceCore.msgReply.getMatchWordStartRight(tmp_reast_str, 'r')
    tmp_reast_str = OlivaDiceCore.msgReply.skipSpaceStart(tmp_reast_str)
    # 获取团队配置
    team_config = OlivaDiceCore.userConfig.getUserConfigByKey(
        userId=tmp_hagID,
        userType='group',
        platform=plugin_event.platform['platform'],
        userConfigKey='teamConfig',
        botHash=plugin_event.bot_info.hash,
        default={},
    )
    active_team = OlivaDiceCore.userConfig.getUserConfigByKey(
        userId=tmp_hagID,
        userType='group',
        platform=plugin_event.platform['platform'],
        userConfigKey='activeTeam',
        botHash=plugin_event.bot_info.hash,
    )
    # 解析团队名称
    if not team_name:
        sorted_team_names = sorted(team_config.keys(), key=lambda x: -len(x))
        for candidate in sorted_team_names:
            if tmp_reast_str.startswith(candidate):
                team_name = candidate
                tmp_reast_str = tmp_reast_str[len(candidate) :].strip()
                break
    # 如果没有匹配到团队名称，使用活跃团队
    if team_name is None:
        if active_team is None:
            OlivaDiceCore.msgReply.replyMsg(
                plugin_event,
                OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strNoActiveTeam'], dictTValue),
            )
            return
        team_name = active_team
    # 检查团队是否存在
    if team_name not in team_config:
        dictTValue['tTeamName'] = team_name
        OlivaDiceCore.msgReply.replyMsg(
            plugin_event, OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strTeamNotFound'], dictTValue)
        )
        return
    # 获取团队成员
    members = team_config[team_name]['members']
    if not members:
        dictTValue['tTeamName'] = team_name
        OlivaDiceCore.msgReply.replyMsg(
            plugin_event, OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strTeamEmpty'], dictTValue)
        )
        return
    # 获取模板配置
    flag_groupTemplate = OlivaDiceCore.userConfig.getUserConfigByKey(
        userId=tmp_hagID,
        userType='group',
        platform=plugin_event.platform['platform'],
        userConfigKey='groupTemplate',
        botHash=plugin_event.bot_info.hash,
    )
    rd_reason_str = None
    tmp_reast_str = tmp_reast_str.upper()
    # 为每个团队成员执行骰
    roll_results = []
    for member_id in members:
        user_name = get_user_name(plugin_event, member_id)
        # 获取角色卡信息
        pc_hash = OlivaDiceCore.pcCard.getPcHash(member_id, plugin_event.platform['platform'])
        pc_name = OlivaDiceCore.pcCard.pcCardDataGetSelectionKey(pc_hash, tmp_hagID)
        display_name = format_team_member_display(user_name, pc_name, dictStrCustom, 'strTeamMemberFormat')
        skill_valueTable = OlivaDiceCore.pcCard.pcCardDataGetByPcName(pc_hash, hagId=tmp_hagID).copy()
        if pc_name is not None:
            skill_valueTable.update(
                OlivaDiceCore.pcCard.pcCardDataGetTemplateDataByKey(
                    pcHash=pc_hash, pcCardName=pc_name, dataKey='mappingRecord', resDefault={}
                )
            )
        rd_para_str = '1D100'
        tmp_rd_para_str = None
        tmp_rd_para_str_show = None
        if len(tmp_reast_str) > 0:
            # 获取角色卡规则
            tmp_pcCardRule = 'default'
            if pc_name is not None:
                tmp_pcCardRule = OlivaDiceCore.pcCard.pcCardDataGetTemplateKey(pc_hash, pc_name) or 'default'
            # 解析表达式
            [tmp_rd_para_str, tmp_reast_str_remain] = OlivaDiceCore.msgReply.getExpression(
                tmp_reast_str,
                valueTable=skill_valueTable,
                pcCardRule=tmp_pcCardRule,
                flagDynamic=True,
                ruleMode='default',
            )
            [tmp_rd_para_str_show, _] = OlivaDiceCore.msgReply.getExpression(
                tmp_reast_str,
                valueTable=skill_valueTable,
                pcCardRule=tmp_pcCardRule,
                flagDynamic=None,
                ruleMode='default',
            )
            if tmp_rd_para_str is not None and tmp_rd_para_str != '':
                rd_para_str = tmp_rd_para_str
            # 剩余部分作为原因
            tmp_reast_str_remain = OlivaDiceCore.msgReply.skipSpaceStart(tmp_reast_str_remain)
            if len(tmp_reast_str_remain) > 0:
                rd_reason_str = tmp_reast_str_remain
        # 使用解析后的骰子表达式
        current_rd_para_str = rd_para_str
        current_rd_para_str_show = tmp_rd_para_str_show if not tmp_rd_para_str_show else rd_para_str
        tmp_template_customDefault = None
        if flag_groupTemplate is not None:
            tmp_template = OlivaDiceCore.pcCard.pcCardDataGetTemplateByKey(flag_groupTemplate)
            if 'customDefault' in tmp_template:
                tmp_template_customDefault = tmp_template['customDefault']
            if 'mainDice' in tmp_template and tmp_rd_para_str is None:
                current_rd_para_str = tmp_template['mainDice']
                current_rd_para_str_show = current_rd_para_str
        # 获取群组主骰配置
        rd_para_main_str = OlivaDiceCore.userConfig.getUserConfigByKey(
            userId=tmp_hagID,
            userType='group',
            platform=plugin_event.platform['platform'],
            userConfigKey='groupMainDice',
            botHash=plugin_event.bot_info.hash,
        )
        rd_para_main_D_right = OlivaDiceCore.userConfig.getUserConfigByKey(
            userId=tmp_hagID,
            userType='group',
            platform=plugin_event.platform['platform'],
            userConfigKey='groupMainDiceDRight',
            botHash=plugin_event.bot_info.hash,
        )
        if rd_para_main_str is not None and tmp_rd_para_str is None:
            current_rd_para_str = rd_para_main_str
            current_rd_para_str_show = current_rd_para_str
        tmp_template_customDefault = copy.deepcopy(tmp_template_customDefault)
        if isinstance(rd_para_main_D_right, int):
            if not isinstance(tmp_template_customDefault, dict):
                tmp_template_customDefault = {}
                if 'd' not in tmp_template_customDefault:
                    tmp_template_customDefault['d'] = {}
            tmp_template_customDefault['d']['rightD'] = rd_para_main_D_right
        # 掷骰
        rd_para = OlivaDiceCore.onedice.RD(current_rd_para_str, tmp_template_customDefault, valueTable=skill_valueTable)
        rd_para.ruleMode = 'default'
        rd_para.roll()
        OlivaDiceCore.onediceOverride.saveRDDataUser(
            data=rd_para,
            botHash=plugin_event.bot_info.hash,
            userId=member_id,
            platform=plugin_event.platform['platform'],
        )
        if rd_para.resError is None:
            if not current_rd_para_str_show:
                current_rd_para_str_show = current_rd_para_str
            if not any(
                op in current_rd_para_str_show for op in ['+', '-', '*', '/', '^']
            ) and current_rd_para_str.endswith('D'):
                current_rd_para_str_show += str(rd_para_main_D_right)
            tmp_resDetail_str = OlivaDiceCore.onediceOverride.RDDataFormat(data=rd_para.resDetailData, mode='default')
            tmp_resInt_str = str(rd_para.resInt)
            if tmp_resDetail_str is None or tmp_resDetail_str == tmp_resInt_str:
                tmp_resDetail_str = ''
            if len(tmp_resDetail_str) == 0 or len(tmp_resDetail_str) > 150:
                if rd_para.resMetaTupleEnable and len(rd_para.resMetaTuple) > 1:
                    roll_result = f'{current_rd_para_str_show}=' + ', '.join(
                        OlivaDiceCore.onediceOverride.getRDResultFromList(rd_para.resMetaTuple)
                    )
                elif len(tmp_resInt_str) > 100:
                    roll_result = f'{current_rd_para_str_show}={tmp_resInt_str[:50]}...的天文数字'
                else:
                    roll_result = f'{current_rd_para_str_show}={tmp_resInt_str}'
            else:
                if rd_para.resMetaTupleEnable and len(rd_para.resMetaTuple) > 1:
                    roll_result = f'{current_rd_para_str_show}={tmp_resDetail_str}=' + ', '.join(
                        OlivaDiceCore.onediceOverride.getRDResultFromList(rd_para.resMetaTuple)
                    )
                elif len(tmp_resInt_str) > 50:
                    roll_result = f'{current_rd_para_str_show}={tmp_resDetail_str}={tmp_resInt_str[:50]}...的天文数字'
                else:
                    roll_result = f'{current_rd_para_str_show}={tmp_resDetail_str}={tmp_resInt_str}'
            roll_results.append({
                'display_name': display_name,
                'user_name': user_name,
                'pc_name': pc_name,
                'roll_result': roll_result,
                'roll_value': rd_para.resInt,
            })
        else:
            dictTValue['tResult'] = str(rd_para.resError)
            dictTValue['tRollPara'] = str(current_rd_para_str_show)
            roll_result = OlivaDiceCore.msgReplyModel.get_SkillCheckError(rd_para.resError, dictStrCustom, dictTValue)
            roll_result += OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strRollErrorHelp'], dictTValue)
            roll_results.append({
                'display_name': display_name,
                'user_name': user_name,
                'pc_name': pc_name,
                'roll_result': roll_result,
                'roll_value': 'ERROR',
            })
    # 排序结果
    roll_results.sort(
        key=lambda x: (
            1 if isinstance(x['roll_value'], str) else 0,
            -x['roll_value'] if not isinstance(x['roll_value'], str) else 0,
        )
    )
    sorted_results = []
    for i, result in enumerate(roll_results, 1):
        member_roll_str = OlivaDiceCore.msgCustomManager.formatReplySTR(
            dictStrCustom.get('strTeamRollMemberFormat', '[{tUserName}] - [{tPcName}]: {tRollResult}'),
            {
                'tUserName': result['user_name'],
                'tPcName': result['pc_name'] if result['pc_name'] else result['user_name'],
                'tRollResult': result['roll_result'],
                'tRollDetail': result['roll_result'].split('=')[0]
                if '=' in result['roll_result']
                else result['roll_result'],
            },
        )
        sorted_results.append(f'{i}. {member_roll_str}')
    dictTValue['tTeamName'] = team_name
    dictTValue['tRollResult'] = '\n'.join(sorted_results)
    if rd_reason_str:
        dictTValue['tReason'] = rd_reason_str
        reply_str = OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strTeamRollWithReason'], dictTValue)
    else:
        reply_str = OlivaDiceCore.msgCustomManager.formatReplySTR(dictStrCustom['strTeamRoll'], dictTValue)
    OlivaDiceCore.msgReply.replyMsg(plugin_event, reply_str)
