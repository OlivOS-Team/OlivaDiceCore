# -*- encoding: utf-8 -*-
r"""
_______________________    _________________________________________
__  __ \__  /____  _/_ |  / /__    |__  __ \___  _/_  ____/__  ____/
_  / / /_  /  __  / __ | / /__  /| |_  / / /__  / _  /    __  __/
/ /_/ /_  /____/ /  __ |/ / _  ___ |  /_/ /__/ /  / /___  _  /___
\____/ /_____/___/  _____/  /_/  |_/_____/ /___/  \____/  /_____/

@File      :   skillCheck.py
@Author    :   lunzhiPenxil仑质
@Contact   :   lunzhipenxil@gmail.com
@License   :   AGPL
@Copyright :   (C) 2020-2026, OlivOS-Team
@Desc      :   None
"""

import OlivaDiceCore

from enum import Enum


class resultType(Enum):
    SKILLCHECK_NOPE = 0
    SKILLCHECK_SUCCESS = 1
    SKILLCHECK_FAIL = 2
    SKILLCHECK_GREAT_SUCCESS = 3
    SKILLCHECK_GREAT_FAIL = 4
    SKILLCHECK_HARD_SUCCESS = 5
    SKILLCHECK_EXTREME_HARD_SUCCESS = 6
    SKILLCHECK_FATE_01 = 7
    SKILLCHECK_FATE_02 = 8
    SKILLCHECK_FATE_03 = 9
    SKILLCHECK_FATE_04 = 10
    SKILLCHECK_FATE_05 = 11
    SKILLCHECK_FATE_06 = 12
    SKILLCHECK_FATE_07 = 13
    SKILLCHECK_FATE_08 = 14
    SKILLCHECK_FATE_09 = 15
    SKILLCHECK_FATE_10 = 16
    SKILLCHECK_FATE_11 = 17


dictSkillCheckResultRouter = {
    'success': resultType.SKILLCHECK_SUCCESS,
    'fail': resultType.SKILLCHECK_FAIL,
    'greatSuccess': resultType.SKILLCHECK_GREAT_SUCCESS,
    'greatFail': resultType.SKILLCHECK_GREAT_FAIL,
    'hardSuccess': resultType.SKILLCHECK_HARD_SUCCESS,
    'extremeHardSuccess': resultType.SKILLCHECK_EXTREME_HARD_SUCCESS,
    'fate01': resultType.SKILLCHECK_FATE_01,
    'fate02': resultType.SKILLCHECK_FATE_02,
    'fate03': resultType.SKILLCHECK_FATE_03,
    'fate04': resultType.SKILLCHECK_FATE_04,
    'fate05': resultType.SKILLCHECK_FATE_05,
    'fate06': resultType.SKILLCHECK_FATE_06,
    'fate07': resultType.SKILLCHECK_FATE_07,
    'fate08': resultType.SKILLCHECK_FATE_08,
    'fate09': resultType.SKILLCHECK_FATE_09,
    'fate10': resultType.SKILLCHECK_FATE_10,
    'fate11': resultType.SKILLCHECK_FATE_11,
}


class ErrorType(Enum):
    UNKNOWN_ERROR = -1
    TEMPLATE_ERROR = -2


dictSkillCheckTemp = {'roll': 0, 'skill': 0}


def getSkillCheckByTemplate(data, template=None, ruleKey='default', difficulty_prefix=None):
    selection_key = 'checkRules'
    tmp_data = dictSkillCheckTemp.copy()
    tmp_template_dict = None
    tmp_template_rule_dict = None
    # 处理人物卡模板规则
    if template is None:
        tmp_template_dict = OlivaDiceCore.pcCardData.dictPcCardTemplateDefault['default'].copy()
    else:
        tmp_template_dict = template.copy()
    if selection_key in tmp_template_dict:
        if ruleKey in tmp_template_dict[selection_key]:
            if 'default' in tmp_template_dict[selection_key]:
                tmp_template_rule_dict = tmp_template_dict[selection_key]['default'].copy()
            else:
                tmp_template_rule_dict = {}
            tmp_template_rule_dict.update(tmp_template_dict[selection_key][ruleKey])
    # 处理临时参数
    tmp_data.update(data)
    difficulty_mapping = {'困难': 'hardSuccess', '极难': 'extremeHardSuccess', '大成功': 'greatSuccess'}

    difficulty_order = ['greatSuccess', 'extremeHardSuccess', 'hardSuccess', 'success']

    current_difficulty_key = difficulty_mapping.get(difficulty_prefix)
    threshold_value = None
    special_text = None

    temp_result_enum = resultType.SKILLCHECK_NOPE
    if type(tmp_template_rule_dict) is dict:
        original_check_list = tmp_template_rule_dict.get('checkList', [])
        modified_check_list = original_check_list.copy()
        if difficulty_prefix:
            if difficulty_prefix == '困难':
                modified_check_list = [x for x in modified_check_list if x not in ['success']]
            elif difficulty_prefix == '极难':
                modified_check_list = [x for x in modified_check_list if x not in ['success', 'hardSuccess']]
            elif difficulty_prefix == '大成功':
                modified_check_list = [
                    x for x in modified_check_list if x not in ['success', 'hardSuccess', 'extremeHardSuccess']
                ]

        # DeltaGreen规则的特殊处理
        if ruleKey == 'DeltaGreen' and difficulty_prefix in ['困难', '极难', '大成功']:
            special_text = '结果为1或小于技巧两骰相同'

        if not special_text and current_difficulty_key and current_difficulty_key in tmp_template_rule_dict:
            threshold_value = calculateThreshold(tmp_template_rule_dict[current_difficulty_key], tmp_data)
            if threshold_value == 0:
                if difficulty_prefix == '困难':
                    if 'extremeHardSuccess' in tmp_template_rule_dict:
                        threshold_value = calculateThreshold(tmp_template_rule_dict['extremeHardSuccess'], tmp_data)
                    if threshold_value == 0 and 'greatSuccess' in tmp_template_rule_dict:
                        threshold_value = calculateThreshold(tmp_template_rule_dict['greatSuccess'], tmp_data)
                elif difficulty_prefix == '极难':
                    if 'greatSuccess' in tmp_template_rule_dict:
                        threshold_value = calculateThreshold(tmp_template_rule_dict['greatSuccess'], tmp_data)

        if 'greatFail' in tmp_template_rule_dict:
            great_fail_result = culRule('.node', tmp_template_rule_dict['greatFail'], tmp_data)
            if great_fail_result is True:
                if special_text and difficulty_prefix == '大成功':
                    threshold_value = special_text
                return resultType.SKILLCHECK_GREAT_FAIL, threshold_value

        for difficulty in difficulty_order:
            if difficulty in modified_check_list and difficulty in tmp_template_rule_dict:
                temp_result = culRule('.node', tmp_template_rule_dict[difficulty], tmp_data)
                if temp_result is True:
                    temp_result_enum = dictSkillCheckResultRouter[difficulty]
                    break

        if temp_result_enum == resultType.SKILLCHECK_NOPE:
            if 'fail' in tmp_template_rule_dict:
                fail_result = culRule('.node', tmp_template_rule_dict['fail'], tmp_data)
                if fail_result is True:
                    temp_result_enum = resultType.SKILLCHECK_FAIL

        if temp_result_enum == resultType.SKILLCHECK_NOPE:
            for difficulty in original_check_list:
                if difficulty in tmp_template_rule_dict:
                    temp_result = culRule('.node', tmp_template_rule_dict[difficulty], tmp_data)
                    if temp_result is True:
                        temp_result_enum = resultType.SKILLCHECK_FAIL
                        break

        if special_text:
            threshold_value = special_text

    return temp_result_enum, threshold_value


_MAX_THRESHOLD_AST_NODES = 256
_MAX_THRESHOLD_CANDIDATES = 512
_MAX_THRESHOLD_MOD = 256
_MAX_THRESHOLD_EVALS = 1024


def _nodeHasRoll(nodeData, budget):
    if budget[0] <= 0:
        return True
    budget[0] -= 1
    if nodeData == '$roll':
        return True
    if type(nodeData) is dict:
        return any(_nodeHasRoll(v, budget) for v in nodeData.values())
    if type(nodeData) is list:
        return any(_nodeHasRoll(v, budget) for v in nodeData)
    return False


def _evalConstNode(nodeData, tempData):
    if _nodeHasRoll(nodeData, [_MAX_THRESHOLD_AST_NODES]):
        return None
    try:
        val = culRule('.node', nodeData, tempData)
    except Exception:
        return None
    return val if type(val) is int else None


def _collectRollRelationCandidates(exprNode, targetVal, tempData, candidates, mods):
    if exprNode == '$roll':
        candidates.update((targetVal - 1, targetVal, targetVal + 1))
        return
    if type(exprNode) is not dict or len(exprNode) != 1:
        return
    op, args = next(iter(exprNode.items()))
    if type(args) is not list or len(args) < 2:
        return
    left, right = args[0], args[1]
    left_const = _evalConstNode(left, tempData)
    right_const = _evalConstNode(right, tempData)
    if op == '.+':
        if right_const is not None:
            _collectRollRelationCandidates(left, targetVal - right_const, tempData, candidates, mods)
        elif left_const is not None:
            _collectRollRelationCandidates(right, targetVal - left_const, tempData, candidates, mods)
    elif op == '.-':
        if right_const is not None:
            _collectRollRelationCandidates(left, targetVal + right_const, tempData, candidates, mods)
        elif left_const is not None:
            _collectRollRelationCandidates(right, left_const - targetVal, tempData, candidates, mods)
    elif op == '.*':
        factor = right_const if right_const is not None else left_const
        sub = left if right_const is not None else right
        if factor is not None and factor != 0:
            q = int(targetVal / factor)
            for cand in (q - 1, q, q + 1):
                _collectRollRelationCandidates(sub, cand, tempData, candidates, mods)
    elif op == './':
        if right_const is not None and right_const != 0:
            step = abs(right_const)
            base = targetVal * right_const
            for cand in (base - step, base - 1, base, base + step - 1, base + step):
                _collectRollRelationCandidates(left, cand, tempData, candidates, mods)
    elif op == '.%':
        if right_const is not None and 1 <= abs(right_const) <= _MAX_THRESHOLD_MOD:
            mods.add(abs(right_const))


def _collectRuleCandidates(nodeKey, nodeData, tempData, candidates, mods, budget):
    if budget[0] <= 0 or len(candidates) >= _MAX_THRESHOLD_CANDIDATES:
        return
    budget[0] -= 1
    if type(nodeData) is dict:
        for k, v in nodeData.items():
            _collectRuleCandidates(k, v, tempData, candidates, mods, budget)
    elif type(nodeData) is list:
        if nodeKey in ('.==', '.>', '.<', '.>=', '.<=') and len(nodeData) >= 2:
            left, right = nodeData[0], nodeData[1]
            left_const = _evalConstNode(left, tempData)
            right_const = _evalConstNode(right, tempData)
            if right_const is not None:
                _collectRollRelationCandidates(left, right_const, tempData, candidates, mods)
            elif left_const is not None:
                _collectRollRelationCandidates(right, left_const, tempData, candidates, mods)
        elif nodeKey == '.%' and len(nodeData) >= 2:
            right_const = _evalConstNode(nodeData[1], tempData)
            if right_const is not None and 1 <= abs(right_const) <= _MAX_THRESHOLD_MOD:
                mods.add(abs(right_const))
        for item in nodeData:
            _collectRuleCandidates('.node', item, tempData, candidates, mods, budget)


def calculateThreshold(ruleNode, tmp_data):
    threshold_data = tmp_data.copy()
    skill_value = tmp_data['skill']
    threshold_a = 0
    threshold_b = 0
    if isinstance(skill_value, int) and skill_value > 0:
        threshold_data['roll'] = skill_value
        if culRule('.node', ruleNode, threshold_data):
            threshold_a = skill_value
        elif skill_value <= 2000:
            for i in range(skill_value - 1, 0, -1):
                threshold_data['roll'] = i
                if culRule('.node', ruleNode, threshold_data):
                    threshold_a = i
                    break
        else:
            # 大技能值下结合规则 AST 临界点提取、单调二分与高低端窗口有界实测，
            # 既避免 O(skill_value) 线性挂死，也能准确覆盖非单调自定义规则。
            candidates = set()
            mods = set()
            _collectRuleCandidates('.node', ruleNode, threshold_data, candidates, mods, [_MAX_THRESHOLD_AST_NODES])
            threshold_data['roll'] = 1
            if culRule('.node', ruleNode, threshold_data):
                lo, hi = 1, skill_value - 1
                while lo < hi:
                    mid = (lo + hi + 1) // 2
                    threshold_data['roll'] = mid
                    if culRule('.node', ruleNode, threshold_data):
                        lo = mid
                    else:
                        hi = mid - 1
                candidates.add(lo)
            if mods:
                anchors = [skill_value - 1] + sorted(
                    (c for c in candidates if 1 <= c < skill_value), reverse=True
                )[:16]
                for mod in sorted(mods)[:4]:
                    for anchor in anchors:
                        start = max(1, anchor - mod)
                        candidates.update(range(start, min(anchor + 1, skill_value)))
            candidates.update(range(1, min(101, skill_value)))
            candidates.update(range(max(1, skill_value - 100), skill_value))
            ordered = sorted((c for c in candidates if 1 <= c < skill_value), reverse=True)
            for i in ordered[:_MAX_THRESHOLD_EVALS]:
                threshold_data['roll'] = i
                if culRule('.node', ruleNode, threshold_data):
                    threshold_a = i
                    break
    # dnd大成功显示兼1-5大成功显示
    for i in range(20, 0, -1):
        threshold_data['roll'] = i
        if culRule('.node', ruleNode, threshold_data):
            threshold_b = i
            break
    threshold = max(threshold_a, threshold_b)
    return threshold


def culRule(nodeKey, nodeData, tempData):
    temp_result = False
    if nodeData is None:
        temp_result = False
    elif type(nodeData) is int:
        temp_result = nodeData
    elif type(nodeData) is str:
        if len(nodeData) > 1:
            if nodeData[0] == '$':
                if nodeData[1:] in tempData:
                    temp_result = tempData[nodeData[1:]]
    elif type(nodeData) is dict:
        if nodeKey == '.node':
            for nodeData_this in nodeData:
                temp_result = culRule(nodeData_this, nodeData[nodeData_this], tempData)
        elif nodeKey == '.and':
            temp_result_1 = True
            for nodeData_this in nodeData:
                temp_result_2 = culRule(nodeData_this, nodeData[nodeData_this], tempData)
                if temp_result_2 is False:
                    temp_result_1 = False
            temp_result = temp_result_1
        elif nodeKey == '.or':
            temp_result_1 = False
            for nodeData_this in nodeData:
                temp_result_2 = culRule(nodeData_this, nodeData[nodeData_this], tempData)
                if temp_result_2 is True:
                    temp_result_1 = True
            temp_result = temp_result_1
    elif type(nodeData) is list:
        if nodeKey == '.node':
            for nodeData_this in nodeData:
                temp_result = culRule('.node', nodeData_this, tempData)
        elif nodeKey == '.and':
            temp_result_1 = True
            for nodeData_this in nodeData:
                temp_result_2 = culRule('.node', nodeData_this, tempData)
                if temp_result_2 is False:
                    temp_result_1 = False
            temp_result = temp_result_1
        elif nodeKey == '.or':
            temp_result_1 = False
            for nodeData_this in nodeData:
                temp_result_2 = culRule('.node', nodeData_this, tempData)
                if temp_result_2 is True:
                    temp_result_1 = True
            temp_result = temp_result_1
        elif nodeKey == '.==':
            temp_result_1 = False
            if len(nodeData) >= 2:
                temp_result_2_1 = culRule('.node', nodeData[0], tempData)
                temp_result_2_2 = culRule('.node', nodeData[1], tempData)
                if temp_result_2_1 == temp_result_2_2:
                    temp_result_1 = True
            temp_result = temp_result_1
        elif nodeKey == '.>':
            temp_result_1 = False
            if len(nodeData) >= 2:
                temp_result_2_1 = culRule('.node', nodeData[0], tempData)
                temp_result_2_2 = culRule('.node', nodeData[1], tempData)
                if temp_result_2_1 > temp_result_2_2:
                    temp_result_1 = True
            temp_result = temp_result_1
        elif nodeKey == '.<':
            temp_result_1 = False
            if len(nodeData) >= 2:
                temp_result_2_1 = culRule('.node', nodeData[0], tempData)
                temp_result_2_2 = culRule('.node', nodeData[1], tempData)
                if temp_result_2_1 < temp_result_2_2:
                    temp_result_1 = True
            temp_result = temp_result_1
        elif nodeKey == '.>=':
            temp_result_1 = False
            if len(nodeData) >= 2:
                temp_result_2_1 = culRule('.node', nodeData[0], tempData)
                temp_result_2_2 = culRule('.node', nodeData[1], tempData)
                if temp_result_2_1 >= temp_result_2_2:
                    temp_result_1 = True
            temp_result = temp_result_1
        elif nodeKey == '.<=':
            temp_result_1 = False
            if len(nodeData) >= 2:
                temp_result_2_1 = culRule('.node', nodeData[0], tempData)
                temp_result_2_2 = culRule('.node', nodeData[1], tempData)
                if temp_result_2_1 <= temp_result_2_2:
                    temp_result_1 = True
            temp_result = temp_result_1
        elif nodeKey == '.+':
            temp_result_1 = False
            if len(nodeData) >= 2:
                temp_result_2_1 = culRule('.node', nodeData[0], tempData)
                temp_result_2_2 = culRule('.node', nodeData[1], tempData)
                temp_result_1 = int(temp_result_2_1 + temp_result_2_2)
            temp_result = temp_result_1
        elif nodeKey == '.-':
            temp_result_1 = False
            if len(nodeData) >= 2:
                temp_result_2_1 = culRule('.node', nodeData[0], tempData)
                temp_result_2_2 = culRule('.node', nodeData[1], tempData)
                temp_result_1 = int(temp_result_2_1 - temp_result_2_2)
            temp_result = temp_result_1
        elif nodeKey == '.*':
            temp_result_1 = False
            if len(nodeData) >= 2:
                temp_result_2_1 = culRule('.node', nodeData[0], tempData)
                temp_result_2_2 = culRule('.node', nodeData[1], tempData)
                temp_result_1 = int(temp_result_2_1 * temp_result_2_2)
            temp_result = temp_result_1
        elif nodeKey == './':
            temp_result_1 = False
            if len(nodeData) >= 2:
                temp_result_2_1 = culRule('.node', nodeData[0], tempData)
                temp_result_2_2 = culRule('.node', nodeData[1], tempData)
                temp_result_1 = int(temp_result_2_1 / temp_result_2_2)
            temp_result = temp_result_1
        elif nodeKey == '.%':
            temp_result_1 = False
            if len(nodeData) >= 2:
                temp_result_2_1 = culRule('.node', nodeData[0], tempData)
                temp_result_2_2 = culRule('.node', nodeData[1], tempData)
                temp_result_1 = int(temp_result_2_1 % temp_result_2_2)
            temp_result = temp_result_1
    return temp_result


def isSpecialSkill(skillName: str, pcCardRule: str):
    res = False
    if (
        pcCardRule in OlivaDiceCore.pcCardData.dictPcCardMappingSpecial
        and skillName in OlivaDiceCore.pcCardData.dictPcCardMappingSpecial[pcCardRule]
    ):
        res = True
    return res


def getSpecialSkillReplace(srcPara: str, pcCardRule: str, pcCardData: dict):
    res = srcPara
    if pcCardRule in OlivaDiceCore.pcCardData.dictPcCardMappingSpecial:
        for skill_this in OlivaDiceCore.pcCardData.dictPcCardMappingSpecial[pcCardRule]:
            res_this = getSpecialSkill(skill_this, pcCardRule, pcCardData)
            if type(res_this) is str:
                res = res.replace('{%s}' % skill_this, skill_this)
                res = res.replace('%s' % skill_this, res_this)
    return res


def getSpecialSkill(skillName: str, pcCardRule: str, pcCardData: dict):
    res = None
    if isSpecialSkill(skillName, pcCardRule):
        if skillName == '体格':
            if type(pcCardData) is dict and 'STR' in pcCardData and 'SIZ' in pcCardData:
                try:
                    tmp_sum = int(pcCardData['STR']) + int(pcCardData['SIZ'])
                    if tmp_sum <= 64:
                        res = -2
                    elif tmp_sum <= 84:
                        res = -1
                    elif tmp_sum <= 124:
                        res = 0
                    elif tmp_sum <= 164:
                        res = 1
                    elif tmp_sum <= 204:
                        res = 2
                    else:
                        res = (tmp_sum - 205) // 80 + 3
                except Exception:
                    res = None
            else:
                res = 0
        elif skillName == 'DB':
            """
            根据COC7th规则计算DB
            如果缺少任何属性或计算失败，返回0

            COC7th规则:
            STR+SIZ的和为左侧，DB为右侧
            2-64: -2
            65-84: -1
            85-124: 0
            125-164: +1d4
            165-204: +1d6
            205-284: +2d6
            285-364: +3d6
            365-444: +4d6
            之后每超过80，再加1d6
            """
            if type(pcCardData) is dict and 'STR' in pcCardData and 'SIZ' in pcCardData:
                try:
                    tmp_sum = int(pcCardData['STR']) + int(pcCardData['SIZ'])
                    if tmp_sum <= 64:
                        res = -2
                    elif tmp_sum <= 84:
                        res = -1
                    elif tmp_sum <= 124:
                        res = 0
                    elif tmp_sum <= 164:
                        res = '1D4'
                    elif tmp_sum <= 204:
                        res = '1D6'
                    else:
                        res = '%dD6' % ((tmp_sum - 205) // 80 + 2)
                except Exception:
                    res = None
            else:
                res = 0
    res = f'({res})' if type(res) in (int,) and res < 0 else res
    res = res if res is None else str(res)
    return res
