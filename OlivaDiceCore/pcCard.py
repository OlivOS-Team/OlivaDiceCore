# -*- encoding: utf-8 -*-
r"""
_______________________    _________________________________________
__  __ \__  /____  _/_ |  / /__    |__  __ \___  _/_  ____/__  ____/
_  / / /_  /  __  / __ | / /__  /| |_  / / /__  / _  /    __  __/
/ /_/ /_  /____/ /  __ |/ / _  ___ |  /_/ /__/ /  / /___  _  /___
\____/ /_____/___/  _____/  /_/  |_/_____/ /___/  \____/  /_____/

@File      :   pcCard.py
@Author    :   lunzhiPenxil仑质
@Contact   :   lunzhipenxil@gmail.com
@License   :   AGPL
@Copyright :   (C) 2020-2026, OlivOS-Team
@Desc      :   None
"""

import OlivaDiceCore

import hashlib
import json
import os
from contextlib import contextmanager
from functools import partial

from . import dataWatch, lazyDataStore as storage

dictPcCardData = {'unity': {}}

dictPcCardSelection = {'unity': {}}

dictPcCardTemplate = {'unity': {}}

dictPcCardTemplateDefault = {'unity': OlivaDiceCore.pcCardData.dictPcCardTemplateDefault.copy()}

dictPcCardHiy = {'unity': {}}

dictPcCardMH = {'unity': {}}


def releaseDir(dir_path):
    if not os.path.exists(dir_path):
        os.makedirs(dir_path)


def dataPcCardTemplateDefaultInit():
    OlivaDiceCore.resourceCache.initTemplates()


def dataPcCardTemplateInit():
    OlivaDiceCore.resourceCache.normalizeTemplates(OlivaDiceCore.pcCardData.dictPcCardTemplateDefault)
    dictPcCardTemplateDefault['unity'] = OlivaDiceCore.pcCardData.dictPcCardTemplateDefault.copy()


cardTypes = ('data', 'selection', 'template', 'hiy', 'mh')
_lazy = False
# 原地修改不会经过 Mapping.__setitem__。只为已加载的值保留上次读写的文件状态和内容指纹。
_baselines = {}
_invalid = set()
_pendingSave = set()
_baselineRoot = None


def _bindRoot():
    global _baselineRoot
    root = OlivaDiceCore.data.dataDirRoot
    if _baselineRoot != root:
        _baselines.clear()
        _invalid.clear()
        _pendingSave.clear()
        _baselineRoot = root


def cardStore(kind):
    if kind == 'data':
        return dictPcCardData
    if kind == 'selection':
        return dictPcCardSelection
    if kind == 'template':
        return dictPcCardTemplate
    if kind == 'hiy':
        return dictPcCardHiy
    if kind == 'mh':
        return dictPcCardMH
    raise KeyError(kind)


def _validatePathPart(part, allowEmpty=False):
    if allowEmpty and part == '':
        return
    if not isinstance(part, str) or not part.strip(' .') or '..' in part or any(ch in part for ch in '/\\:\0'):
        raise ValueError(f'人物卡路径无效：{part!r}')


def _path(host, kind, name):
    _validatePathPart(host)
    _validatePathPart(kind)
    _validatePathPart(name, allowEmpty=True)
    return os.path.join(OlivaDiceCore.data.dataDirRoot, host, 'pcCard', kind, name)


def _signature(value):
    return hash(json.dumps(value, ensure_ascii=False, separators=(',', ':')))


def _remember(key, value, stamp):
    _baselines[key] = stamp, _signature(value)
    _invalid.discard(key)
    dataWatch.track(_path(*key), stamp)


def _readCard(host, kind, name, verify=False):
    key = host, kind, name
    path = _path(*key)
    stamp = storage.fileStamp(path)
    try:
        value = storage.readRecord(path, '人物卡', f'{host}/{kind}/{name}') if stamp else None
    except ValueError:
        _invalid.add(key)
        raise
    if verify and storage.fileStamp(path) != stamp:
        raise OSError('读取期间人物卡发生变化')
    if value is None:
        value = {}
        stamp = None
    _remember(key, value, stamp)
    return value


def _coldCard(host, kind, name):
    try:
        return _readCard(host, kind, name)
    except ValueError:
        return {}


def _newStore(host, kind, names):
    if _lazy:
        return storage.LazyStore(names, partial(_coldCard, host, kind), lock=storage.ioLock)
    return {}


def _loaded(store, name):
    return store.isLoaded(name) if isinstance(store, storage.LazyStore) else name in store


def _changed(key, value):
    base = _baselines.get(key)
    return bool(value) if base is None else base[1] != _signature(value)


def dataPcCardTotalCount():
    return sum(map(len, dictPcCardData.values()))


@storage.serialized
def dataPcCardSave(hostKey, pcHash, dataTypes=None):
    _bindRoot()
    for kind in cardTypes if dataTypes is None else dataTypes:
        if kind not in cardTypes:
            continue
        store = cardStore(kind).get(hostKey)
        if store is None or pcHash not in store:
            continue
        key = hostKey, kind, pcHash
        path = _path(*key)
        # 先取值再写。五类一并保存时，尚未访问的附属文件不能被截断或用空字典覆盖。
        value = store[pcHash]
        if key in _invalid:
            # 首次加载即损坏的卡（无有效基线）不允许用空壳挂起覆盖写盘，待磁盘文件修复后自动重读。
            if key in _baselines and _changed(key, value):
                _pendingSave.add(key)
            storage.warn(f'跳过损坏的人物卡文件：{hostKey}/{kind}/{pcHash}')
            continue
        base = _baselines.get(key)
        stamp = storage.fileStamp(path)
        if stamp is None and not value:
            _pendingSave.discard(key)
            continue
        if stamp != (base[0] if base else None):
            if base and not _changed(key, value):
                refreshCardFile(*key)
                continue
            if stamp is not None:
                try:
                    storage.readRecord(path, '人物卡', f'{hostKey}/{kind}/{pcHash}')
                except ValueError:
                    _invalid.add(key)
                    _pendingSave.add(key)
                    continue
            storage.preserveConflict(path)
        signature = _signature(value)
        if base and stamp and base[1] == signature:
            _pendingSave.discard(key)
            continue
        _pendingSave.add(key)
        storage.atomicWrite(path, value)
        stamp = storage.fileStamp(path)
        _pendingSave.discard(key)
        _baselines[key] = stamp, signature
        dataWatch.track(path, stamp)


@storage.serialized
def flushCardWrites():
    for host, kind, name in tuple(_pendingSave):
        if (host, kind, name) in _invalid:
            refreshCardFile(host, kind, name)
        else:
            dataPcCardSave(host, name, (kind,))
    if _pendingSave:
        raise OSError('仍有人物卡因原文件损坏无法保存，请修复后再重载')


@storage.serialized
def dataPcCardLoad(hostKey, pcHash):
    _bindRoot()
    for kind in cardTypes:
        hosts = cardStore(kind)
        if hostKey not in hosts:
            hosts[hostKey] = _newStore(hostKey, kind, ())
        store = hosts[hostKey]
        if pcHash in store and not os.path.isfile(_path(hostKey, kind, pcHash)):
            continue
        try:
            store[pcHash] = _readCard(hostKey, kind, pcHash)
        except ValueError:
            if pcHash not in store:
                store[pcHash] = {}


def _indexHost(host, snapshot=None):
    directory = _path(host, 'data', '')
    os.makedirs(directory, exist_ok=True)
    if snapshot is not None:
        names, entries = OlivaDiceCore.dataLoadCache.scanDir(directory)
        names = [n for n in names if OlivaDiceCore.dataLoadCache.getScanEntry(entries, n)]
    else:
        names = []
        with os.scandir(directory) as files:
            for entry in files:
                if not entry.name.endswith('.tmp') and entry.is_file():
                    names.append(entry.name)
                    if not dataWatch.nativeActive():
                        dataWatch.track(entry.path, OlivaDiceCore.dataLoadCache.getEntryKey(entry))
    for kind in cardTypes:
        cardStore(kind)[host] = _newStore(host, kind, names)
    if snapshot is not None and names:
        dataPcCardLoadHost(snapshot, host, names, entries)
    elif not _lazy:
        for name in names:
            dataPcCardLoad(host, name)


@storage.serialized
def dataPcCardLoadAll():
    global _lazy
    _bindRoot()
    _lazy = OlivaDiceCore.console.getConsoleSwitchByHash('initLazyLoad', 'unity') == 1
    root = OlivaDiceCore.data.dataDirRoot
    os.makedirs(os.path.join(root, 'unity'), exist_ok=True)
    for kind in cardTypes:
        cardStore(kind).clear()
    _baselines.clear()
    _invalid.clear()
    _pendingSave.clear()
    snapshot = None if _lazy else OlivaDiceCore.dataLoadCache.DataLoadSnapshot('pcCard', '人物卡')
    with OlivaDiceCore.dataLoadCache.pauseGC(), os.scandir(root) as hosts:
        for host in hosts:
            if host.is_dir():
                _indexHost(host.name, snapshot)
    if snapshot is not None:
        snapshot.finish()


def dataPcCardLoadHost(snapshot, hostKey, pcHashList, dataEntries):
    targets = []
    for kind in cardTypes:
        directory = _path(hostKey, kind, '')
        os.makedirs(directory, exist_ok=True)
        entries = dataEntries if kind == 'data' else OlivaDiceCore.dataLoadCache.scanDir(directory)[1]
        targets.append((kind, cardStore(kind).setdefault(hostKey, {}), entries))
    # 快照以卡为主序流式读取。切回全量时不能打乱已有快照的条目顺序。
    for name in pcHashList:
        for kind, store, entries in targets:
            stamp = OlivaDiceCore.dataLoadCache.getScanEntry(entries, name)
            key = hostKey, kind, name
            if not stamp:
                store[name] = {}
                continue
            path = _path(*key)
            value = snapshot.load(path.replace(os.sep, '/'), stamp, f'{hostKey}/{name}')
            if not isinstance(value, dict) or snapshot.lastInvalid:
                _invalid.add(key)
                store[name] = {}
                continue
            store[name] = value
            _remember(key, value, stamp)


@contextmanager
def replaceHost(host):
    old = {kind: cardStore(kind).get(host) for kind in cardTypes}
    previous = {key: value for key, value in _baselines.items() if key[0] == host}
    invalid = {key for key in _invalid if key[0] == host}
    for key in previous:
        del _baselines[key]
    _invalid.difference_update(invalid)
    try:
        _indexHost(host)
        yield
    except BaseException:
        for kind, store in old.items():
            if store is None:
                cardStore(kind).pop(host, None)
            else:
                cardStore(kind)[host] = store
        for key in [k for k in _baselines if k[0] == host]:
            del _baselines[key]
        _baselines.update(previous)
        _invalid.difference_update([key for key in _invalid if key[0] == host])
        _invalid.update(invalid)
        raise


def collectCardFileStates():
    """冷卡仅需主文件键；热卡分批快照，目录枚举不占用业务锁。"""
    states = {}
    with storage.ioLock:
        hosts = tuple(dictPcCardData)
    for host in hosts:
        with storage.ioLock:
            store = dictPcCardData.get(host, ())
            names = iter(store) if isinstance(store, storage.LazyStore) else tuple(store)
        states[host, 'data'] = dict.fromkeys(names)
        yield
    with storage.ioLock:
        keys = tuple(_baselines)
    for offset in range(0, len(keys), 256):
        with storage.ioLock:
            for key in keys[offset:offset + 256]:
                base = _baselines.get(key)
                if base and base[0] is not None:
                    host, kind, name = key
                    states.setdefault((host, kind), {})[name] = base[0]
        yield
    # None 只表示不必读取正文的冷卡。首次加载就损坏的热卡可能根本没有有效基线。
    with storage.ioLock:
        invalid = tuple(_invalid)
    for host, kind, name in invalid:
        states.setdefault((host, kind), {})[name] = False
        yield
    return states


@storage.serialized
def refreshCardFile(host, kind, name):
    key = host, kind, name
    path = _path(*key)
    stamp = storage.fileStamp(path)
    store = cardStore(kind).get(host)
    if store is None:
        if stamp is None:
            return
        for category in cardTypes:
            if host not in cardStore(category):
                cardStore(category)[host] = _newStore(host, category, ())
        store = cardStore(kind)[host]
    if kind == 'data' and stamp is None:
        for category in cardTypes:
            sibling = cardStore(category).get(host, {})
            if _loaded(sibling, name) and _changed((host, category, name), sibling[name]):
                storage.preserveConflict(path)
                return
        for category in cardTypes:
            sibling = cardStore(category).get(host, {})
            if name in sibling:
                del sibling[name]
            _baselines.pop((host, category, name), None)
            _invalid.discard((host, category, name))
            _pendingSave.discard((host, category, name))
        return
    if name not in store:
        if kind != 'data' and name not in dictPcCardData.get(host, {}):
            return
        for category in cardTypes if kind == 'data' else (kind,):
            sibling = cardStore(category)[host]
            if name not in sibling:
                if isinstance(sibling, storage.LazyStore):
                    sibling.invalidate(name)
                else:
                    sibling[name] = _coldCard(host, category, name)
        return
    if not _loaded(store, name):
        return
    base = _baselines.get(key)
    if base and base[0] == stamp and key not in _invalid:
        return
    if key in _invalid and base is None:
        # 原本加载失败产生的空壳在磁盘文件修复后不得覆盖已修复的磁盘内容，直接重载磁盘版本。
        try:
            value = _readCard(*key, verify=True)
        except ValueError:
            return
        store[name] = value
        _pendingSave.discard(key)
        storage.warn(f'损坏的人物卡已修复，已从磁盘重新加载：{host}/{kind}/{name}')
        return
    if _changed(key, store[name]):
        if stamp is not None:
            try:
                storage.readRecord(path, '人物卡', f'{host}/{kind}/{name}')
            except ValueError:
                _invalid.add(key)
                return
        storage.preserveConflict(path)
        _invalid.discard(key)
        _baselines[key] = stamp, base[1] if base else None
        if key in _pendingSave:
            dataPcCardSave(host, name, (kind,))
        return
    try:
        value = _readCard(*key, verify=True)
    except ValueError:
        return
    store[name] = value
    _pendingSave.discard(key)


def pcCardTemplateDisplayName(templateName):
    '''按模板自带的 displayName 取显示名；无该键则原样返回模板名。'''
    if not templateName:
        return templateName
    name = str(templateName)
    template = OlivaDiceCore.pcCardData.dictPcCardTemplateDefault.get(name)
    if isinstance(template, dict):
        shown = template.get('displayName')
        if isinstance(shown, str) and shown.strip():
            return shown.strip()
    return name


@storage.serialized
def pcCardRebase(pcHash, pcCardName, hagId=None):
    lockList_key = 'lockList'
    if pcHash not in dictPcCardSelection['unity']:
        dictPcCardSelection['unity'][pcHash] = {}
    pcCardNameOld = pcCardDataGetSelectionKey(pcHash, hagId)
    # 获取全局selection的旧名字
    pcCardNameOldGlobal = pcCardDataGetSelectionKey(pcHash)
    # 如果全局selection和当前selection的旧名字相同，也更新全局selection
    if pcCardNameOldGlobal == pcCardNameOld:
        pcCardDataSetSelectionKey(pcHash, pcCardName, forceSwitch=True)
    # 更新lockList中所有匹配旧名字的条目
    if lockList_key in dictPcCardSelection['unity'][pcHash]:
        for hagId_this in dictPcCardSelection['unity'][pcHash][lockList_key]:
            if pcCardNameOld == dictPcCardSelection['unity'][pcHash][lockList_key][hagId_this]:
                dictPcCardSelection['unity'][pcHash][lockList_key][hagId_this] = pcCardName
    # 选择文件可能独立于数据文件被移除。没有选中项不等于没有卡，不能重建整个用户。
    for store in (dictPcCardData, dictPcCardTemplate, dictPcCardHiy, dictPcCardMH):
        records = store['unity'].setdefault(pcHash, {})
        if pcCardNameOld in records and pcCardNameOld != pcCardName:
            records[pcCardName] = records.pop(pcCardNameOld)
        elif pcCardName not in records:
            records[pcCardName] = {}
    dataPcCardSave('unity', pcHash)
    return True


def pcCardDataSkillNameMapper(pcHash, skillName, flagShow=False, hagId=None):
    pcCardName = pcCardDataGetSelectionKey(pcHash, hagId)
    pcCardSynonyms_hit = str(skillName)
    res = str(skillName)
    pcCardTemplateName = 'default'
    tmp_pcCardSynonyms = {}
    if pcCardName is not None:
        pcCardTemplateName = pcCardDataGetTemplateDataByKey(pcHash, pcCardName, 'template', 'default')
    # 解析模板映射
    pcCardTemplateName = pcCardDataResolveTemplateMapping(pcCardTemplateName)
    tmp_template = None
    if pcCardTemplateName is not None:
        tmp_template = OlivaDiceCore.pcCardData.dictPcCardTemplateDefault.get(pcCardTemplateName)
        if tmp_template is None:
            tmp_template = dictPcCardTemplateDefault.get('unity', {}).get(pcCardTemplateName)
    if not isinstance(tmp_template, dict):
        return res
    if 'synonyms' in tmp_template and isinstance(tmp_template['synonyms'], dict):
        tmp_pcCardSynonyms = tmp_template['synonyms']
    for tmp_pcCardSynonyms_this in tmp_pcCardSynonyms:
        if str(skillName) in tmp_pcCardSynonyms[tmp_pcCardSynonyms_this]:
            pcCardSynonyms_hit = tmp_pcCardSynonyms_this
    res = pcCardSynonyms_hit
    if flagShow:
        if 'showName' in tmp_template and type(tmp_template['showName']) is dict:
            if pcCardSynonyms_hit in tmp_template['showName']:
                res = tmp_template['showName'][pcCardSynonyms_hit]
    return res


@storage.serialized
def pcCardDataSetBySkillName(
    pcHash, skillName, skillValue, pcCardName='default', hitList=None, forceMapping=False, hagId=None, save=True
):
    if skillName == '':
        return
    tmp_hitList = hitList
    is_top_level = tmp_hitList is None
    if is_top_level:
        tmp_hitList = []
    tmp_pc_card_name_key = pcCardName
    tmp_card_dict = dictPcCardData['unity'].setdefault(pcHash, {})
    tmp_skill_dict = tmp_card_dict.setdefault(tmp_pc_card_name_key, {})
    # 仅在顶层调用时更新 selection/lock，避免递归 mapping 重复处理与重复写盘
    selection_changed = False
    if is_top_level:
        locked_pc = pcCardDataGetSelectionKeyLock(pcHash, hagId)
        if locked_pc is not None:
            # 如果有锁定的人物卡,只更新lockList中的人物卡,不修改全局selection
            if pcCardName != locked_pc:
                pcCardDataSetSelectionKeyLock(pcHash, tmp_pc_card_name_key, hagId, save=False)
                selection_changed = True
        else:
            # 如果没有锁定的人物卡,按原逻辑修改全局selection
            if dictPcCardSelection['unity'].get(pcHash, {}).get('selection') != tmp_pc_card_name_key:
                pcCardDataSetSelectionKey(pcHash, tmp_pc_card_name_key, forceSwitch=True, save=False)
                selection_changed = True
    tmp_pc_card_synonyms = {}
    tmp_pc_card_mapping = {}
    tmp_pc_card_forceMapping = []
    tmp_pc_card_template_name = pcCardDataGetTemplateDataByKey(pcHash, pcCardName, 'template', 'default')
    tmp_pc_card_template = pcCardDataGetTemplateByKey(tmp_pc_card_template_name)
    if isinstance(tmp_pc_card_template, dict):
        if 'synonyms' in tmp_pc_card_template:
            tmp_pc_card_synonyms = tmp_pc_card_template['synonyms']
        if 'mapping' in tmp_pc_card_template:
            tmp_pc_card_mapping = tmp_pc_card_template['mapping']
        if (
            'skillConfig' in tmp_pc_card_template
            and 'forceMapping' in tmp_pc_card_template['skillConfig']
            and type(tmp_pc_card_template['skillConfig']['forceMapping']) is list
        ):
            tmp_pc_card_forceMapping = tmp_pc_card_template['skillConfig']['forceMapping']
    tmp_pc_card_synonyms_hit = [str(skillName)]
    for tmp_pc_card_synonyms_this in tmp_pc_card_synonyms:
        if str(skillName) in tmp_pc_card_synonyms[tmp_pc_card_synonyms_this]:
            tmp_pc_card_synonyms_hit = tmp_pc_card_synonyms[tmp_pc_card_synonyms_this]
    for tmp_pc_card_synonyms_hit_this in tmp_pc_card_synonyms_hit:
        if tmp_pc_card_synonyms_hit_this not in tmp_hitList:
            tmp_skill_dict[tmp_pc_card_synonyms_hit_this] = skillValue
            tmp_hitList.append(tmp_pc_card_synonyms_hit_this)
    for tmp_pc_card_mapping_hit_this in tmp_pc_card_mapping:
        if tmp_pc_card_mapping_hit_this not in tmp_hitList:
            tmp_forceMapping = False
            if tmp_pc_card_mapping_hit_this in tmp_pc_card_forceMapping:
                tmp_forceMapping = True
            if (
                tmp_forceMapping
                or forceMapping
                or tmp_pc_card_mapping_hit_this not in dictPcCardData['unity'][pcHash][tmp_pc_card_name_key]
            ):
                if type(tmp_pc_card_mapping[tmp_pc_card_mapping_hit_this]) is str:
                    tmp_template_customDefault = None
                    tmp_template_name = pcCardDataGetTemplateKey(pcHash, pcCardName)
                    if tmp_template_name is not None:
                        tmp_template = pcCardDataGetTemplateByKey(tmp_template_name)
                        if isinstance(tmp_template, dict) and 'customDefault' in tmp_template:
                            tmp_template_customDefault = tmp_template['customDefault']
                    tmp_skill_rd = OlivaDiceCore.onedice.RD(
                        tmp_pc_card_mapping[tmp_pc_card_mapping_hit_this],
                        tmp_template_customDefault,
                        valueTable=tmp_skill_dict.copy(),
                    )
                    tmp_skill_rd.roll()
                    if tmp_skill_rd.resError is None:
                        pcCardDataSetBySkillName(
                            pcHash,
                            tmp_pc_card_mapping_hit_this,
                            tmp_skill_rd.resInt,
                            tmp_pc_card_name_key,
                            hitList=tmp_hitList,
                            forceMapping=forceMapping,
                            hagId=hagId,
                            save=False,
                        )
    if is_top_level and save:
        save_types = ('data', 'selection') if selection_changed else ('data',)
        dataPcCardSave('unity', pcHash, dataTypes=save_types)


@storage.serialized
def pcCardDataDelBySkillName(pcHash, skillName, pcCardName='default', save=True):
    tmp_pc_card_name_key = pcCardName
    if pcHash in dictPcCardData['unity']:
        pass
    else:
        dictPcCardData['unity'][pcHash] = {}
    if tmp_pc_card_name_key not in dictPcCardData['unity'][pcHash]:
        dictPcCardData['unity'][pcHash][tmp_pc_card_name_key] = {}
    tmp_pc_card_synonyms = {}
    tmp_pc_card_synonyms_name = pcCardDataGetTemplateDataByKey(pcHash, pcCardName, 'template', 'default')
    tmp_pc_card_template = pcCardDataGetTemplateByKey(tmp_pc_card_synonyms_name)
    if isinstance(tmp_pc_card_template, dict) and 'synonyms' in tmp_pc_card_template:
        tmp_pc_card_synonyms = tmp_pc_card_template['synonyms']
    tmp_pc_card_synonyms_hit = [str(skillName)]
    for tmp_pc_card_synonyms_this in tmp_pc_card_synonyms:
        if str(skillName) in tmp_pc_card_synonyms[tmp_pc_card_synonyms_this]:
            tmp_pc_card_synonyms_hit = tmp_pc_card_synonyms[tmp_pc_card_synonyms_this]
    for tmp_pc_card_synonyms_hit_this in tmp_pc_card_synonyms_hit:
        if tmp_pc_card_synonyms_hit_this in dictPcCardData['unity'][pcHash][tmp_pc_card_name_key]:
            dictPcCardData['unity'][pcHash][tmp_pc_card_name_key].pop(tmp_pc_card_synonyms_hit_this)
    if save:
        dataPcCardSave('unity', pcHash, dataTypes=('data',))


# 获取用户当前人物卡某技能
@storage.serialized
def pcCardDataGetBySkillName(pcHash, skillName, hagId=None):
    tmp_skill_value = 0
    skillName_src = pcCardDataSkillNameMapper(pcHash, skillName, flagShow=False, hagId=hagId)
    tmp_pc_card_name_key = 'default'
    tmp_pc_card_name_key_1 = pcCardDataGetSelectionKey(pcHash, hagId)
    if tmp_pc_card_name_key_1 is not None:
        tmp_pc_card_name_key = tmp_pc_card_name_key_1
    else:
        return tmp_skill_value
    tmp_template_name = pcCardDataGetTemplateKey(pcHash, tmp_pc_card_name_key)
    tmp_template_defaultSkillValue = None
    tmp_template = None
    if tmp_template_name is None:
        tmp_template_name = 'default'
    if tmp_template_name is not None:
        tmp_template = pcCardDataGetTemplateByKey(tmp_template_name)
        if tmp_template is not None:
            if 'defaultSkillValue' in tmp_template:
                tmp_template_defaultSkillValue = tmp_template['defaultSkillValue']
    if type(tmp_template_defaultSkillValue) is dict:
        if (
            skillName_src in tmp_template_defaultSkillValue
            and type(tmp_template_defaultSkillValue[skillName_src]) is int
        ):
            tmp_skill_value = tmp_template_defaultSkillValue[skillName_src]
    if pcHash not in dictPcCardData['unity']:
        return tmp_skill_value
    if tmp_pc_card_name_key not in dictPcCardData['unity'][pcHash]:
        return tmp_skill_value
    card_skills = dictPcCardData['unity'][pcHash][tmp_pc_card_name_key]
    skill_key = str(skillName)
    if skill_key in card_skills:
        return card_skills[skill_key]
    if skillName_src in card_skills:
        return card_skills[skillName_src]
    if isinstance(tmp_template, dict) and isinstance(tmp_template.get('synonyms'), dict):
        aliases = tmp_template['synonyms'].get(skillName_src)
        if isinstance(aliases, (list, tuple)):
            for alias in aliases:
                if alias in card_skills:
                    return card_skills[alias]
    return tmp_skill_value


@storage.serialized
def pcCardDataGetSelectionKey(pcHash, hagId=None):
    selection_key = 'selection'
    lockList_key = 'lockList'
    tmp_pc_card_name_key = None
    if pcHash not in dictPcCardSelection['unity']:
        return tmp_pc_card_name_key
    if selection_key not in dictPcCardSelection['unity'][pcHash]:
        return tmp_pc_card_name_key
    else:
        tmp_pc_card_name_key = dictPcCardSelection['unity'][pcHash][selection_key]
    if lockList_key in dictPcCardSelection['unity'][pcHash]:
        if hagId is not None:
            if hagId in dictPcCardSelection['unity'][pcHash][lockList_key]:
                tmp_pc_card_name_key = dictPcCardSelection['unity'][pcHash][lockList_key][hagId]
    return tmp_pc_card_name_key


@storage.serialized
def pcCardDataSetSelectionKey(pcHash, pcCardName, forceSwitch=False, save=True):
    selection_key = 'selection'
    tmp_pc_card_name_key = pcCardName
    tmp_card_dict = {}
    if pcHash in dictPcCardData['unity']:
        tmp_card_dict = dictPcCardData['unity'][pcHash]
    if forceSwitch or tmp_pc_card_name_key in tmp_card_dict:
        if pcHash not in dictPcCardSelection['unity']:
            dictPcCardSelection['unity'][pcHash] = {}
        changed = dictPcCardSelection['unity'][pcHash].get(selection_key) != tmp_pc_card_name_key
        dictPcCardSelection['unity'][pcHash][selection_key] = tmp_pc_card_name_key
        if save and changed:
            dataPcCardSave('unity', pcHash, dataTypes=('selection',))
        return True
    else:
        return False


@storage.serialized
def pcCardDataDelSelectionKey(pcHash, pcCardName, skipDel=False):
    selection_key = 'selection'
    lockList_key = 'lockList'
    tmp_pc_card_name_key = pcCardName
    tmp_card_dict = {}
    tmp_card_dict_2 = {}
    tmp_card_dict_3 = {}
    if pcHash in dictPcCardData['unity']:
        tmp_card_dict = dictPcCardData['unity'][pcHash]
    else:
        dictPcCardData['unity'][pcHash] = {}
    if pcHash in dictPcCardTemplate['unity']:
        tmp_card_dict_2 = dictPcCardTemplate['unity'][pcHash]
    else:
        dictPcCardTemplate['unity'][pcHash] = {}
    if pcHash in dictPcCardHiy['unity']:
        tmp_card_dict_3 = dictPcCardHiy['unity'][pcHash]
    else:
        dictPcCardHiy['unity'][pcHash] = {}
    tmp_card_dict_4 = dictPcCardMH['unity'][pcHash] if pcHash in dictPcCardMH['unity'] else {}
    if tmp_pc_card_name_key in tmp_card_dict:
        dictPcCardData['unity'][pcHash].pop(tmp_pc_card_name_key)
        if tmp_pc_card_name_key in tmp_card_dict_2:
            dictPcCardTemplate['unity'][pcHash].pop(tmp_pc_card_name_key)
        if tmp_pc_card_name_key in tmp_card_dict_3:
            dictPcCardHiy['unity'][pcHash].pop(tmp_pc_card_name_key)
        if tmp_pc_card_name_key in tmp_card_dict_4:
            dictPcCardMH['unity'][pcHash].pop(tmp_pc_card_name_key)
        if pcHash not in dictPcCardSelection['unity']:
            dictPcCardSelection['unity'][pcHash] = {}
        if not skipDel:
            if selection_key in dictPcCardSelection['unity'][pcHash]:
                if tmp_pc_card_name_key == dictPcCardSelection['unity'][pcHash][selection_key]:
                    dictPcCardSelection['unity'][pcHash].pop(selection_key)
                    if len(dictPcCardData['unity'][pcHash].keys()) > 0:
                        tmp_card_dict_keys = list(dictPcCardData['unity'][pcHash].keys())
                        dictPcCardSelection['unity'][pcHash][selection_key] = tmp_card_dict_keys[0]
        if not skipDel:
            # 处理lockList: 如果被删除的卡被某个群锁定,则切换到其他卡但保持锁定状态
            if lockList_key in dictPcCardSelection['unity'][pcHash]:
                lockList_updates = {}
                lockList_deletes = []
                for hagId_this in dictPcCardSelection['unity'][pcHash][lockList_key]:
                    if pcCardName == dictPcCardSelection['unity'][pcHash][lockList_key][hagId_this]:
                        # 该群锁定的是被删除的卡,需要切换到其他卡
                        if len(dictPcCardData['unity'][pcHash].keys()) > 0:
                            # 还有其他人物卡,切换到第一个并保持锁定
                            tmp_card_dict_keys = list(dictPcCardData['unity'][pcHash].keys())
                            lockList_updates[hagId_this] = tmp_card_dict_keys[0]
                        else:
                            # 没有其他人物卡了,删除该群的锁定
                            lockList_deletes.append(hagId_this)
                # 应用更新
                for hagId_this, new_card in lockList_updates.items():
                    dictPcCardSelection['unity'][pcHash][lockList_key][hagId_this] = new_card
                # 应用删除
                for hagId_this in lockList_deletes:
                    dictPcCardSelection['unity'][pcHash][lockList_key].pop(hagId_this)
        dataPcCardSave('unity', pcHash)
        return True
    else:
        return False


@storage.serialized
def pcCardDataSetSelectionKeyLock(pcHash, pcCardName, hagID, save=True):
    lockList_key = 'lockList'
    tmp_pc_card_name_key = pcCardName
    tmp_card_dict = {}
    if pcHash in dictPcCardData['unity']:
        tmp_card_dict = dictPcCardData['unity'][pcHash]
    if tmp_pc_card_name_key in tmp_card_dict:
        if pcHash not in dictPcCardSelection['unity']:
            dictPcCardSelection['unity'][pcHash] = {}
        if lockList_key not in dictPcCardSelection['unity'][pcHash]:
            dictPcCardSelection['unity'][pcHash][lockList_key] = {}
        changed = dictPcCardSelection['unity'][pcHash][lockList_key].get(hagID) != tmp_pc_card_name_key
        dictPcCardSelection['unity'][pcHash][lockList_key][hagID] = tmp_pc_card_name_key
        if save and changed:
            dataPcCardSave('unity', pcHash, dataTypes=('selection',))
        return True
    else:
        return False


@storage.serialized
def pcCardDataGetSelectionKeyLock(pcHash, hagID):
    lockList_key = 'lockList'
    tmp_pc_card_name_key = None
    if pcHash in dictPcCardSelection['unity']:
        if lockList_key in dictPcCardSelection['unity'][pcHash]:
            if hagID in dictPcCardSelection['unity'][pcHash][lockList_key]:
                tmp_pc_card_name_key = dictPcCardSelection['unity'][pcHash][lockList_key][hagID]
    return tmp_pc_card_name_key


@storage.serialized
def pcCardDataDelSelectionKeyLock(pcHash, hagID):
    lockList_key = 'lockList'
    if pcHash in dictPcCardSelection['unity']:
        if lockList_key in dictPcCardSelection['unity'][pcHash]:
            if hagID in dictPcCardSelection['unity'][pcHash][lockList_key]:
                dictPcCardSelection['unity'][pcHash][lockList_key].pop(hagID)
                dataPcCardSave('unity', pcHash, dataTypes=('selection',))


def pcCardDataResolveTemplateMapping(templateName):
    """
    解析模板映射,处理 tempMapping 字段的重定向
    注意: 此函数要求 templateName 参数必须是精确的模板名
    调用前应先通过 getKeyWithUpper 获取正确的模板名
    """
    if templateName not in dictPcCardTemplateDefault['unity']:
        return None
    tmp_template = dictPcCardTemplateDefault['unity'][templateName]
    # 如果没有 tempMapping 字段，直接返回原名称
    if not tmp_template or 'tempMapping' not in tmp_template:
        return templateName
    # 有 tempMapping 字段，进行重定向解析
    redirect_count = 0
    max_redirects = 100
    visited_templates = set()
    current_name = templateName
    while tmp_template and 'tempMapping' in tmp_template:
        redirect_count += 1
        # 检查是否超过最大重定向次数
        if redirect_count > max_redirects:
            return None
        mapping_target = tmp_template['tempMapping']
        # 检测循环引用
        if mapping_target in visited_templates:
            return None
        # 记录已访问的模板
        visited_templates.add(current_name)
        # 检查目标模板是否存在
        mapping_target_matched = getKeyWithUpper(data=dictPcCardTemplateDefault['unity'], key=mapping_target)
        if mapping_target_matched is None:
            return None
        # 切换到目标模板
        current_name = mapping_target_matched
        tmp_template = dictPcCardTemplateDefault['unity'][mapping_target_matched]
    return current_name


def pcCardDataGetTemplateByKey(templateName):
    # 先进行大小写不敏感匹配
    templateName_matched = getKeyWithUpper(data=dictPcCardTemplateDefault['unity'], key=templateName)
    if templateName_matched is None:
        return None
    # 再解析模板映射
    resolved_name = pcCardDataResolveTemplateMapping(templateName_matched)
    if resolved_name in dictPcCardTemplateDefault['unity']:
        return dictPcCardTemplateDefault['unity'][resolved_name]
    else:
        return None


@storage.serialized
def pcCardDataGetTemplateKey(pcHash, pcCardName):
    selection_key = 'template'
    tmp_pc_template_name_key = None
    if pcHash not in dictPcCardTemplate['unity']:
        return tmp_pc_template_name_key
    if pcCardName not in dictPcCardTemplate['unity'][pcHash]:
        return tmp_pc_template_name_key
    if selection_key not in dictPcCardTemplate['unity'][pcHash][pcCardName]:
        return tmp_pc_template_name_key
    else:
        tmp_pc_template_name_key = dictPcCardTemplate['unity'][pcHash][pcCardName][selection_key]
    templateName_resolved = pcCardDataResolveTemplateMapping(tmp_pc_template_name_key)
    return templateName_resolved


@storage.serialized
def pcCardDataGetTemplateRuleKey(pcHash, pcCardName):
    selection_key = 'checkRules'
    tmp_pc_template_name_key = None
    if pcHash not in dictPcCardTemplate['unity']:
        return tmp_pc_template_name_key
    if pcCardName not in dictPcCardTemplate['unity'][pcHash]:
        return tmp_pc_template_name_key
    if selection_key not in dictPcCardTemplate['unity'][pcHash][pcCardName]:
        return tmp_pc_template_name_key
    else:
        tmp_pc_template_name_key = dictPcCardTemplate['unity'][pcHash][pcCardName][selection_key]
    return tmp_pc_template_name_key


def _normalizeTemplateSynonyms(template):
    """将模板 synonyms 规范为 {PRIMARY_UPPER: [PRIMARY_UPPER, ALIAS_UPPER, ...]}（保序去重）。"""
    res = {}
    if not isinstance(template, dict):
        return res
    synonyms = template.get('synonyms')
    if not isinstance(synonyms, dict):
        return res
    for primary, aliases in synonyms.items():
        p_up = str(primary).upper()
        group = [p_up]
        if isinstance(aliases, (list, tuple)):
            for alias in aliases:
                a_up = str(alias).upper()
                if a_up not in group:
                    group.append(a_up)
        res[p_up] = group
    return res


def pcCardTemplateSynMap(template):
    """alias -> primary (全部大写化，兼容未初始化模板)。"""
    syn = {}
    for primary, aliases in _normalizeTemplateSynonyms(template).items():
        for alias in aliases:
            syn[alias] = primary
        syn[primary] = primary
    return syn


def pcCardCanonicalizeSkills(skills, template):
    """同义词组归并为主名条目 + 去掉与模板默认值相等的条目（保持原卡键首次出现顺序）。"""
    if not isinstance(skills, dict):
        return {}
    syn = pcCardTemplateSynMap(template)
    defaults = template.get('defaultSkillValue') if isinstance(template, dict) else None
    if not isinstance(defaults, dict):
        defaults = {}
    groups = {}
    slots = []
    seen_groups = set()
    for k, v in skills.items():
        p = syn.get(k)
        if p is None:
            slots.append(('literal', k))
        else:
            if p not in seen_groups:
                seen_groups.add(p)
                slots.append(('group', p))
            groups.setdefault(p, {})[k] = v
    canon = {}
    for slot_type, key in slots:
        if slot_type == 'literal':
            canon[key] = skills[key]
        else:
            kv = groups[key]
            vals = set(kv.values())
            if len(vals) == 1:
                canon[key] = next(iter(vals))
            else:
                # 组内值不一致的历史卡: 逐键字面保留
                for raw_k, raw_v in kv.items():
                    canon[raw_k] = raw_v
    defaults_up = {str(dk).upper(): dv for dk, dv in defaults.items()}
    res = {}
    for k, v in canon.items():
        if k in defaults and defaults[k] == v:
            continue
        if k in syn and k in defaults_up and defaults_up[k] == v:
            continue
        res[k] = v
    return res


def pcCardExpandSkills(canon, template):
    """按模板同义词组展开主键条目（显式条目优先，与 .st 回放行为一致）。"""
    if not isinstance(canon, dict):
        return {}
    synonyms = _normalizeTemplateSynonyms(template)
    out = dict(canon)
    for k, v in canon.items():
        if k in synonyms:
            for alias in synonyms[k]:
                if alias not in out:
                    out[alias] = v
    return out


def _buildTemplateTargetIndex(template):
    """构建新模板全量名称索引: NAME_UPPER -> canonical_primary。"""
    index = {}
    if not isinstance(template, dict):
        return index
    for primary, aliases in _normalizeTemplateSynonyms(template).items():
        for alias in aliases:
            index[alias] = primary
        index[primary] = primary
    for section in ('defaultSkillValue', 'mapping', 'showName'):
        mapping = template.get(section)
        if isinstance(mapping, dict):
            for key in mapping.keys():
                k_up = str(key).upper()
                if k_up not in index:
                    index[k_up] = str(key)
    return index


def _matchOldSkillToNewPrimaries(old_key, old_syns, new_index):
    """基于新旧模板同义词组交集，返回旧键命中的新模板主键列表（保序去重）。"""
    old_k_up = str(old_key).upper()
    if old_k_up in old_syns:
        old_group = old_syns[old_k_up]
    else:
        old_group = [old_k_up]
    hits = []
    for name in old_group:
        target = new_index.get(name)
        if target is not None and target not in hits:
            hits.append(target)
    return hits


def pcCardMigrateSkillsByTemplate(raw_skills, old_template, new_template):
    """跨模板切换时对卡内技能执行原位清洗与交集迁移。"""
    if not isinstance(raw_skills, dict):
        return {}
    preserved = {}
    work_skills = {}
    for k, v in raw_skills.items():
        if not isinstance(k, str) or k.startswith('__') or type(v) is not int:
            preserved[k] = v
        else:
            work_skills[k] = v
    if not work_skills:
        return dict(preserved)
    old_canon = pcCardCanonicalizeSkills(work_skills, old_template)
    old_syns = _normalizeTemplateSynonyms(old_template)
    new_index = _buildTemplateTargetIndex(new_template)
    candidates = {}
    orphan_skills = {}
    for old_k, val in old_canon.items():
        hits = _matchOldSkillToNewPrimaries(old_k, old_syns, new_index)
        if not hits:
            orphan_skills[old_k] = val
        else:
            for new_p in hits:
                candidates.setdefault(new_p, []).append((old_k, val))
    migrated_canon = {}
    for new_p, items in candidates.items():
        new_p_up = str(new_p).upper()
        migrated_canon[new_p] = next(
            (val for old_k, val in items if str(old_k).upper() == new_p_up),
            items[0][1],
        )
    expanded_new = pcCardExpandSkills(migrated_canon, new_template)
    result = dict(preserved)
    result.update(expanded_new)
    for k, v in orphan_skills.items():
        if k not in result:
            result[k] = v
    return result


def pcCardMigrateEnhanceList(enhance_list, old_template, new_template):
    """按跨模板交集映射同步更新成长标记列表（保序去重）。"""
    if not isinstance(enhance_list, list) or not enhance_list:
        return enhance_list
    old_syn_map = pcCardTemplateSynMap(old_template)
    old_syns = _normalizeTemplateSynonyms(old_template)
    new_index = _buildTemplateTargetIndex(new_template)
    migrated = []
    seen = set()
    for item in enhance_list:
        raw_name = str(item)
        old_k = old_syn_map.get(raw_name.upper(), raw_name)
        hits = _matchOldSkillToNewPrimaries(old_k, old_syns, new_index)
        targets = hits if hits else [old_k]
        for target in targets:
            if target not in seen:
                seen.add(target)
                migrated.append(target)
    return migrated


def _resolveOldCardTemplate(card_tpl_entry, selection_key='template'):
    """解析切换前人物卡的实际模板名和模板定义，缺失或已删除的自定义模板安全回落。"""
    old_template_raw = card_tpl_entry.get(selection_key) if isinstance(card_tpl_entry, dict) else None
    templates = dictPcCardTemplateDefault['unity']
    if not old_template_raw:
        default_matched = getKeyWithUpper(data=templates, key='default')
        old_core = pcCardDataResolveTemplateMapping(default_matched) if default_matched is not None else 'default'
        return old_core, templates.get(old_core, {})
    old_matched = getKeyWithUpper(data=templates, key=old_template_raw)
    old_resolved = pcCardDataResolveTemplateMapping(old_matched) if old_matched is not None else None
    if old_resolved is not None:
        return old_resolved, templates.get(old_resolved, {})
    return old_template_raw, {}


@storage.serialized
def pcCardDataSetTemplateKey(pcHash, pcCardName, templateName='default', ruleName='default'):
    selection_key = 'template'
    selection_key_2 = 'checkRules'
    tmp_pc_card_name_key = pcCardName
    templateName_core = None
    ruleName_core = None
    # 先进行大小写不敏感匹配,获取正确的模板名称
    templateName_matched = getKeyWithUpper(data=dictPcCardTemplateDefault['unity'], key=templateName)
    if templateName_matched is None:
        return False
    # 再解析模板映射
    templateName_resolved = pcCardDataResolveTemplateMapping(templateName_matched)
    if templateName_resolved is None:
        return False
    templateName_core = templateName_resolved
    if selection_key_2 not in dictPcCardTemplateDefault['unity'][templateName_core]:
        return False
    ruleName_core = getKeyWithUpper(
        data=dictPcCardTemplateDefault['unity'][templateName_core][selection_key_2], key=ruleName
    )
    if ruleName_core is None:
        return False
    tmp_card_dict = {}
    if pcHash in dictPcCardData['unity']:
        tmp_card_dict = dictPcCardData['unity'][pcHash]
    if tmp_pc_card_name_key in tmp_card_dict:
        if pcHash not in dictPcCardTemplate['unity']:
            dictPcCardTemplate['unity'][pcHash] = {}
        if not isinstance(dictPcCardTemplate['unity'][pcHash].get(tmp_pc_card_name_key), dict):
            dictPcCardTemplate['unity'][pcHash][tmp_pc_card_name_key] = {}
        card_tpl_entry = dictPcCardTemplate['unity'][pcHash][tmp_pc_card_name_key]
        old_template_core, old_template = _resolveOldCardTemplate(card_tpl_entry, selection_key)
        migrated_skills = False
        if old_template_core != templateName_core:
            new_template = dictPcCardTemplateDefault['unity'].get(templateName_core, {})
            if isinstance(tmp_card_dict[tmp_pc_card_name_key], dict) and tmp_card_dict[tmp_pc_card_name_key]:
                tmp_card_dict[tmp_pc_card_name_key] = pcCardMigrateSkillsByTemplate(
                    tmp_card_dict[tmp_pc_card_name_key],
                    old_template,
                    new_template,
                )
                migrated_skills = True
            if isinstance(card_tpl_entry.get('enhanceList'), list) and card_tpl_entry['enhanceList']:
                card_tpl_entry['enhanceList'] = pcCardMigrateEnhanceList(
                    card_tpl_entry['enhanceList'],
                    old_template,
                    new_template,
                )
        card_tpl_entry[selection_key] = templateName_core
        card_tpl_entry[selection_key_2] = ruleName_core
        dataPcCardSave('unity', pcHash, dataTypes=('data', 'template') if migrated_skills else ('template',))
        return True
    else:
        return False


def pcCardDataCheckTemplateKey(templateName='default', ruleName='default', resMode='flag'):
    res = None
    if resMode == 'flag':
        res = False
    elif resMode == 'temp':
        res = None
    elif resMode == 'rule':
        res = None
    selection_key = 'template'  # NOQA: F841
    selection_key_2 = 'checkRules'
    # 先进行大小写不敏感匹配
    templateName_matched = getKeyWithUpper(data=dictPcCardTemplateDefault['unity'], key=templateName)
    if templateName_matched is None:
        return res
    # 再解析模板映射
    templateName_resolved = pcCardDataResolveTemplateMapping(templateName_matched)
    if templateName_resolved is None:
        return res
    templateName_core = templateName_resolved
    if templateName_core not in dictPcCardTemplateDefault['unity']:
        return res
    if selection_key_2 not in dictPcCardTemplateDefault['unity'][templateName_core]:
        return res
    ruleName_core = getKeyWithUpper(
        data=dictPcCardTemplateDefault['unity'][templateName_core][selection_key_2], key=ruleName
    )
    if ruleName_core is None:
        return res
    res = True
    if resMode == 'flag':
        res = True
    elif resMode == 'temp':
        res = templateName_core
    elif resMode == 'rule':
        res = ruleName_core
    return res


def setPcTemplateByGroupRule(plugin_event, tmp_pc_id=None, tmp_pc_name=None, set_flag=True):
    """
    根据传入参数设置人物卡模板
    """
    if not set_flag:
        return
    # 获取当前群规的模板
    group_template, group_rule = getGroupTemplateRule(plugin_event)
    if not group_template:
        return
    if not tmp_pc_id:
        tmp_pc_id = plugin_event.data.user_id
    tmp_pc_platform = plugin_event.platform['platform']
    tmp_hagID = getHagIDFromMsg(plugin_event, OlivaDiceCore.data.global_Proc)
    tmp_pcHash = OlivaDiceCore.pcCard.getPcHash(tmp_pc_id, tmp_pc_platform)
    if not tmp_pc_name:
        tmp_pc_name = OlivaDiceCore.pcCard.pcCardDataGetSelectionKey(tmp_pcHash, tmp_hagID)
    if tmp_pc_name:
        # 设置人物卡模板
        OlivaDiceCore.pcCard.pcCardDataSetTemplateKey(tmp_pcHash, tmp_pc_name, group_template, group_rule)


def isNewPcCard(plugin_event, tmp_pc_id=None, external_flag=None):
    """
    判断人物卡是否为新卡
    """
    # 如果外部传入了标志，直接返回外部值
    if external_flag is not None:
        return external_flag
    # 获取当前用户和群组信息
    if not tmp_pc_id:
        tmp_pc_id = plugin_event.data.user_id
    tmp_pc_platform = plugin_event.platform['platform']
    tmp_hagID = getHagIDFromMsg(plugin_event, OlivaDiceCore.data.global_Proc)
    tmp_pcHash = OlivaDiceCore.pcCard.getPcHash(tmp_pc_id, tmp_pc_platform)
    # 直接访问原始数据，避免自动填充模板默认值
    tmp_pc_card_name_key = pcCardDataGetSelectionKey(tmp_pcHash, tmp_hagID)
    # 如果没有选中的卡片，认为是新卡
    if tmp_pc_card_name_key is None:
        return True
    pc_skills = {}
    if tmp_pcHash in dictPcCardData['unity']:
        if tmp_pc_card_name_key in dictPcCardData['unity'][tmp_pcHash]:
            pc_skills = dictPcCardData['unity'][tmp_pcHash][tmp_pc_card_name_key].copy()
    # 过滤掉系统字段，检查是否为空
    valid_skills = {k: v for k, v in pc_skills.items() if not k.startswith('__') and k != 'template'}
    # 如果没有任何有效技能，则为新卡
    return len(valid_skills) == 0


def getGroupTemplateRule(plugin_event):
    """
    获取当前群聊的房规模板
    """
    tmp_hagID = getHagIDFromMsg(plugin_event, OlivaDiceCore.data.global_Proc)
    tmp_user_platform = plugin_event.platform['platform']

    if not tmp_hagID:
        return (None, None)

    # 获取群模板和规则
    group_template = OlivaDiceCore.userConfig.getUserConfigByKey(
        userConfigKey='groupTemplate',
        botHash=plugin_event.bot_info.hash,
        userId=tmp_hagID,
        userType='group',
        platform=tmp_user_platform,
    )

    group_rule = OlivaDiceCore.userConfig.getUserConfigByKey(
        userConfigKey='groupTemplateRule',
        botHash=plugin_event.bot_info.hash,
        userId=tmp_hagID,
        userType='group',
        platform=tmp_user_platform,
    )

    return (group_template, group_rule)


def getHagIDFromMsg(plugin_event, Proc):
    """
    从消息中获取群组/频道ID
    """
    tmp_hagID = None
    flag_is_from_host = False
    flag_is_from_group = False

    if plugin_event.plugin_info['func_type'] == 'group_message':
        if plugin_event.data.host_id is not None:
            flag_is_from_host = True
        flag_is_from_group = True
    elif plugin_event.plugin_info['func_type'] == 'private_message':
        flag_is_from_group = False

    if flag_is_from_host and flag_is_from_group:
        tmp_hagID = f'{plugin_event.data.host_id}|{plugin_event.data.group_id}'
    elif flag_is_from_group:
        tmp_hagID = str(plugin_event.data.group_id)

    return tmp_hagID


@storage.serialized
def pcCardDataSetHiyKey(pcHash, pcCardName, hiyKey, value):
    """
    设置人物卡骰点统计数据
    """
    hostKey = 'unity'
    # 检查人物卡是否存在,只有存在时才记录hiy统计数据
    if hostKey not in dictPcCardData:
        return
    if pcHash not in dictPcCardData[hostKey]:
        return
    if pcCardName not in dictPcCardData[hostKey][pcHash]:
        return
    if hostKey not in dictPcCardHiy:
        dictPcCardHiy[hostKey] = {}
    if pcHash not in dictPcCardHiy[hostKey]:
        dictPcCardHiy[hostKey][pcHash] = {}
    if pcCardName not in dictPcCardHiy[hostKey][pcHash]:
        dictPcCardHiy[hostKey][pcHash][pcCardName] = {}
    if hiyKey not in dictPcCardHiy[hostKey][pcHash][pcCardName]:
        dictPcCardHiy[hostKey][pcHash][pcCardName][hiyKey] = 0

    dictPcCardHiy[hostKey][pcHash][pcCardName][hiyKey] += value
    dataPcCardSave(hostKey, pcHash, dataTypes=('hiy',))


@storage.serialized
def pcCardDataGetHiyKey(pcHash, pcCardName, hiyKey):
    """
    获取人物卡骰点统计数据
    """
    hostKey = 'unity'

    if hostKey not in dictPcCardHiy:
        return 0
    if pcHash not in dictPcCardHiy[hostKey]:
        return 0
    if pcCardName not in dictPcCardHiy[hostKey][pcHash]:
        return 0
    if hiyKey not in dictPcCardHiy[hostKey][pcHash][pcCardName]:
        return 0

    return dictPcCardHiy[hostKey][pcHash][pcCardName][hiyKey]


@storage.serialized
def pcCardDataGetAllHiyKeys(pcHash, pcCardName):
    """
    获取人物卡所有骰点统计数据
    """
    hostKey = 'unity'

    if hostKey not in dictPcCardHiy:
        return {}
    if pcHash not in dictPcCardHiy[hostKey]:
        return {}
    if pcCardName not in dictPcCardHiy[hostKey][pcHash]:
        return {}

    return dictPcCardHiy[hostKey][pcHash][pcCardName].copy()


# 神话淬炼相关函数
@storage.serialized
def checkMythicHardening(pcHash, pcName, hagId=None):
    """
    检查人物卡是否符合神话淬炼条件（克苏鲁神话技能点数 > 理智值）
    同时自动记录状态
    """
    cthulhu_myth = pcCardDataGetBySkillName(pcHash, '克苏鲁神话', hagId)
    if cthulhu_myth is None:
        cthulhu_myth = 0
    san = pcCardDataGetBySkillName(pcHash, 'SAN', hagId)
    if san is None:
        san = 0
    is_hardened = cthulhu_myth > san
    if 'unity' not in dictPcCardMH:
        dictPcCardMH['unity'] = {}
    if pcHash not in dictPcCardMH['unity']:
        dictPcCardMH['unity'][pcHash] = {}
    if pcName not in dictPcCardMH['unity'][pcHash]:
        dictPcCardMH['unity'][pcHash][pcName] = {'status': False}
    dictPcCardMH['unity'][pcHash][pcName]['status'] = is_hardened
    dataPcCardSave('unity', pcHash, dataTypes=('mh',))
    return is_hardened


def getMythicHardeningStatus(pcHash, pcName):
    """
    获取人物卡的神话淬炼状态
    """
    if 'unity' in dictPcCardMH:
        if pcHash in dictPcCardMH['unity']:
            if pcName in dictPcCardMH['unity'][pcHash]:
                return dictPcCardMH['unity'][pcHash][pcName].get('status', False)
    return False


@storage.serialized
def setMythicHardeningStatus(pcHash, pcName, status):
    """
    手动设置人物卡的神话淬炼状态
    """
    if 'unity' not in dictPcCardMH:
        dictPcCardMH['unity'] = {}
    if pcHash not in dictPcCardMH['unity']:
        dictPcCardMH['unity'][pcHash] = {}
    dictPcCardMH['unity'][pcHash][pcName] = {'status': status}
    dataPcCardSave('unity', pcHash, dataTypes=('mh',))


@storage.serialized
def delMythicHardeningStatus(pcHash, pcName):
    """
    删除人物卡的神话淬炼状态
    """
    if 'unity' in dictPcCardMH:
        if pcHash in dictPcCardMH['unity']:
            if pcName in dictPcCardMH['unity'][pcHash]:
                dictPcCardMH['unity'][pcHash].pop(pcName)
                dataPcCardSave('unity', pcHash, dataTypes=('mh',))
                return True
    return False


@storage.serialized
def clearMythicHardeningStatus(pcHash):
    """
    清空某个用户的所有神话淬炼状态
    """
    if 'unity' in dictPcCardMH:
        if pcHash in dictPcCardMH['unity']:
            dictPcCardMH['unity'][pcHash] = {}
            dataPcCardSave('unity', pcHash, dataTypes=('mh',))
            return True
    return False


@storage.serialized
def getAllMythicHardeningCards(pcHash):
    """
    获取某个用户所有处于神话淬炼状态的人物卡
    """
    result = []
    if 'unity' in dictPcCardMH:
        if pcHash in dictPcCardMH['unity']:
            for pcName, data in dictPcCardMH['unity'][pcHash].items():
                if data.get('status', False):
                    result.append({'name': pcName})
    return result


# 更通用的接口


@storage.serialized
def pcCardDataGetTemplateDataByKey(pcHash, pcCardName, dataKey, resDefault=None):
    selection_key = dataKey
    tmp_pc_template_name_key = resDefault
    if pcHash not in dictPcCardTemplate['unity']:
        return tmp_pc_template_name_key
    if pcCardName not in dictPcCardTemplate['unity'][pcHash]:
        return tmp_pc_template_name_key
    if selection_key not in dictPcCardTemplate['unity'][pcHash][pcCardName]:
        return tmp_pc_template_name_key
    else:
        tmp_pc_template_name_key = dictPcCardTemplate['unity'][pcHash][pcCardName][selection_key]
    return tmp_pc_template_name_key


@storage.serialized
def pcCardDataSetTemplateDataByKey(pcHash, pcCardName, dataKey, dataContent):
    selection_key = dataKey
    tmp_pc_card_name_key = pcCardName
    tmp_card_dict = {}
    if pcHash in dictPcCardData['unity']:
        tmp_card_dict = dictPcCardData['unity'][pcHash]
    if tmp_pc_card_name_key in tmp_card_dict:
        if pcHash not in dictPcCardTemplate['unity']:
            dictPcCardTemplate['unity'][pcHash] = {}
        if tmp_pc_card_name_key not in dictPcCardTemplate['unity'][pcHash]:
            dictPcCardTemplate['unity'][pcHash][tmp_pc_card_name_key] = {}
        dictPcCardTemplate['unity'][pcHash][tmp_pc_card_name_key][selection_key] = dataContent
        dataPcCardSave('unity', pcHash, dataTypes=('template',))
        return True
    else:
        return False


@storage.serialized
def pcCardDataGetUserAll(pcHash):
    tmp_card_dict = {}
    if pcHash in dictPcCardData['unity']:
        tmp_card_dict = dictPcCardData['unity'][pcHash]
    return tmp_card_dict


# 获取某用户当前人物卡技能表
@storage.serialized
def pcCardDataGetByPcName(pcHash, hagId=None):
    tmp_skill_list = {}
    tmp_pc_card_name_key = 'default'
    tmp_pc_card_name_key_1 = pcCardDataGetSelectionKey(pcHash, hagId)
    if tmp_pc_card_name_key_1 is not None:
        tmp_pc_card_name_key = tmp_pc_card_name_key_1
    else:
        return tmp_skill_list
    tmp_card_dict = dictPcCardData['unity'].get(pcHash, {})
    if tmp_pc_card_name_key in tmp_card_dict:
        tmp_skill_list = tmp_card_dict[tmp_pc_card_name_key]
    elif tmp_card_dict:
        # 选中的卡已经不在了(删卡后残留),回落到现有第一张,并把选中项和锁定项改过来
        tmp_pc_card_name_key = list(tmp_card_dict.keys())[0]
        tmp_skill_list = tmp_card_dict[tmp_pc_card_name_key]
        pcCardDataSetSelectionKey(pcHash, tmp_pc_card_name_key, forceSwitch=True)
        if hagId is not None:
            pcCardDataSetSelectionKeyLock(pcHash, tmp_pc_card_name_key, hagId)
    tmp_template_name = pcCardDataGetTemplateKey(pcHash, tmp_pc_card_name_key)
    tmp_template_defaultSkillValue = None
    if tmp_template_name is None:
        tmp_template_name = 'default'
    if tmp_template_name is not None:
        tmp_template = pcCardDataGetTemplateByKey(tmp_template_name)
        if tmp_template is not None:
            if 'defaultSkillValue' in tmp_template:
                tmp_template_defaultSkillValue = tmp_template['defaultSkillValue']
    if type(tmp_template_defaultSkillValue) is dict:
        filled_defaults = False
        for skillName_src in tmp_template_defaultSkillValue:
            if type(tmp_template_defaultSkillValue[skillName_src]) is int:
                if skillName_src not in tmp_skill_list:
                    tmp_skill_value = tmp_template_defaultSkillValue[skillName_src]
                    pcCardDataSetBySkillName(
                        pcHash=pcHash,
                        skillName=skillName_src,
                        skillValue=tmp_skill_value,
                        pcCardName=tmp_pc_card_name_key,
                        hagId=hagId,
                        save=False,
                    )
                    filled_defaults = True
        if filled_defaults:
            dataPcCardSave('unity', pcHash, dataTypes=('data', 'selection'))
    return tmp_skill_list


def fixName(data: str, flagMode='default'):
    res = data
    list_origin = [
        '!',
        '@',
        '#',
        '$',
        '%',
        '^',
        '&',
        '*',
        '(',
        ')',
        '{',
        '}',
        '[',
        ']',
        '-',
        '=',
        '+',
        '/',
        '\\',
        '*',
        ':',
        ';',
        "'",
        '"',
        ',',
        '.',
        '?',
        '~',
        '`',
        '|',
        ' ',
        '\r\n',
        '\r',
        '\n',
    ]
    for list_origin_this in list_origin:
        res = res.replace(list_origin_this, '_')
    return res


def checkPcName(data):
    res = True
    if len(data) > 50:
        res = False
    if '\n' in data:
        res = False
    return res


def getPcHash(pcId, platform):
    hash_tmp = hashlib.new('md5')
    hash_tmp.update(str(pcId).encode(encoding='UTF-8'))
    hash_tmp.update(str(platform).encode(encoding='UTF-8'))
    return hash_tmp.hexdigest()


def getKeyWithUpper(data, key):
    res = None
    if key is None:
        return res
    for key_this in data:
        if key.upper() == key_this.upper():
            res = key_this
            break
    return res


# 外部调用接口


def getPcSkillAPI(pcHash, skillName, hagId, defaultName='人物卡'):
    res = None
    if getPcNameAPI(pcHash, hagId, defaultName) is not None:
        res = pcCardDataGetBySkillName(pcHash, skillName, hagId)
    return res


def setPcSkillAPI(pcHash, skillName, skillValue, hagId, defaultName='人物卡'):
    res = False
    tmp_pcCardNameKey = getPcNameAPI(pcHash, hagId, defaultName)
    if tmp_pcCardNameKey is not None:
        res = pcCardDataSetBySkillName(
            pcHash=pcHash,
            skillName=skillName,
            skillValue=skillValue,
            pcCardName=tmp_pcCardNameKey,
            hitList=None,
            forceMapping=False,
            hagId=hagId,
        )
    return res


# 保证至少有一个目标人物卡
def getPcNameAPI(pcHash, hagId, defaultName='人物卡'):
    res = None
    tmp_pcCardNameKey = pcCardDataGetSelectionKey(pcHash, hagId)
    if tmp_pcCardNameKey is None:
        tmp_pcCardNameKey = defaultName
        tmp_pcCardNameKey = OlivaDiceCore.pcCard.fixName(tmp_pcCardNameKey)
        if not OlivaDiceCore.pcCard.checkPcName(tmp_pcCardNameKey):
            tmp_pcCardNameKey = '人物卡'
        if not OlivaDiceCore.pcCard.pcCardRebase(pcHash, tmp_pcCardNameKey, hagId):
            return res
    res = tmp_pcCardNameKey
    return res


# 保证指定的目标人物卡一定存在
def getPcNameForceAPI(pcHash, hagId, pcName='人物卡'):
    res = None
    tmp_pcCardNameKey = pcCardDataGetSelectionKey(pcHash, hagId)
    if tmp_pcCardNameKey != pcName:
        tmp_pcCardNameKey = pcName
        tmp_pcCardNameKey = OlivaDiceCore.pcCard.fixName(tmp_pcCardNameKey)
        if not OlivaDiceCore.pcCard.checkPcName(tmp_pcCardNameKey):
            tmp_pcCardNameKey = '人物卡'
        OlivaDiceCore.pcCard.pcCardDataSetBySkillName(pcHash, '__new', 0, tmp_pcCardNameKey, hagId=hagId)
        OlivaDiceCore.pcCard.pcCardDataDelBySkillName(pcHash, '__new', tmp_pcCardNameKey)
    res = tmp_pcCardNameKey
    return res


def setPcSwitchAPI(pcHash, hagId, switchName='人物卡'):
    res = False
    if getPcNameForceAPI(pcHash, hagId, switchName) is not None:
        # 检查是否有锁定的人物卡
        if OlivaDiceCore.pcCard.pcCardDataGetSelectionKeyLock(pcHash, hagId) is None:
            # 没有锁定,修改全局selection
            res = OlivaDiceCore.pcCard.pcCardDataSetSelectionKey(pcHash, switchName)
        else:
            # 有锁定,只修改lockList中的人物卡
            res = OlivaDiceCore.pcCard.pcCardDataSetSelectionKeyLock(pcHash, switchName, hagId)
        res = True
    return res


def setPcLockAPI(pcHash, hagId, setFlag: bool, pcName='人物卡'):
    res = False
    tmp_pcName = getPcNameAPI(pcHash, hagId, pcName)
    if tmp_pcName is not None:
        if OlivaDiceCore.pcCard.pcCardDataGetSelectionKeyLock(pcHash, hagId) is None:
            if setFlag is True:
                OlivaDiceCore.pcCard.pcCardDataSetSelectionKeyLock(pcHash, tmp_pcName, hagId)
        else:
            if setFlag is False:
                OlivaDiceCore.pcCard.pcCardDataDelSelectionKeyLock(pcHash, hagId)
        res = True
    return res
