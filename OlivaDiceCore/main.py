# -*- encoding: utf-8 -*-
r"""
_______________________    _________________________________________
__  __ \__  /____  _/_ |  / /__    |__  __ \___  _/_  ____/__  ____/
_  / / /_  /  __  / __ | / /__  /| |_  / / /__  / _  /    __  __/
/ /_/ /_  /____/ /  __ |/ / _  ___ |  /_/ /__/ /  / /___  _  /___
\____/ /_____/___/  _____/  /_/  |_/_____/ /___/  \____/  /_____/

@File      :   main.py
@Author    :   lunzhiPenxil仑质
@Contact   :   lunzhipenxil@gmail.com
@License   :   AGPL
@Copyright :   (C) 2020-2026, OlivOS-Team
@Desc      :   None
"""

import OlivOS  # NOQA: F401
import OlivaDiceCore


class Event(object):
    if hasattr(OlivOS, 'scheduleAPI'):
        @staticmethod
        @OlivOS.scheduleAPI.interval(id='refresh_data', seconds=2)
        def refresh_data(Proc):
            OlivaDiceCore.dataWatch.poll(scheduled=True)

    def init(plugin_event, Proc):
        OlivaDiceCore.msgReply.unity_init(plugin_event, Proc)

    def init_after(plugin_event, Proc):
        OlivaDiceCore.msgReply.unity_init_after(plugin_event, Proc)

    def private_message(plugin_event, Proc):
        if not hasattr(OlivOS, 'scheduleAPI'):
            OlivaDiceCore.dataWatch.poll()
        # 禁用私聊
        if OlivaDiceCore.console.getConsoleSwitchByHash('disablePrivate', plugin_event.bot_info.hash) == 1:
            plugin_event.set_block()
            return
        OlivaDiceCore.msgReply.unity_reply(plugin_event, Proc)

    def group_message(plugin_event, Proc):
        if not hasattr(OlivOS, 'scheduleAPI'):
            OlivaDiceCore.dataWatch.poll()
        OlivaDiceCore.msgReply.unity_reply(plugin_event, Proc)

    def poke(plugin_event, Proc):
        OlivaDiceCore.msgReply.poke_reply(plugin_event, Proc)

    def friend_add_request(plugin_event, Proc):
        OlivaDiceCore.ordinaryInviteManager.unity_friend_add_request(plugin_event, Proc)

    def group_invite_request(plugin_event, Proc):
        OlivaDiceCore.ordinaryInviteManager.unity_group_invite_request(plugin_event, Proc)

    def group_member_increase(plugin_event, Proc):
        OlivaDiceCore.ordinaryInviteManager.unity_group_member_increase(plugin_event, Proc)

    def heartbeat(plugin_event, Proc):
        if not hasattr(OlivOS, 'scheduleAPI'):
            OlivaDiceCore.dataWatch.poll()
        OlivaDiceCore.pulse.unity_heartbeat(plugin_event, Proc)

    def save(plugin_event, Proc):
        OlivaDiceCore.msgReply.unity_save(plugin_event, Proc)
