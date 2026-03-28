#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Telegram机器人模块 - 提供TG机器人交互和通知功能
"""

import os
import json
import time
import threading
import requests
from datetime import datetime, timezone, timedelta
from typing import Dict, List, Optional, Any
import logging
import uuid
import re

try:
    import telebot
    from telebot.types import InlineKeyboardMarkup, InlineKeyboardButton, BotCommand
    TELEGRAM_AVAILABLE = True
except ImportError:
    TELEGRAM_AVAILABLE = False

from .shared import SafeFileManager, event_manager, LogManager

# 设置模块日志
logger = LogManager.setup_module_logger('telegram')


class NotificationManager:
    """通知管理器 - 处理Telegram和IYUU通知"""
    
    def __init__(self, config: Dict, monitor_module=None):
        self.config = config
        self.telegram_config = config.get('telegram', {})
        self.iyuu_config = config.get('iyuu', {})
        self.monitor_module = monitor_module
        
        # 获取代理管理器
        self.proxy_manager = None
        if monitor_module and hasattr(monitor_module, 'proxy_manager'):
            self.proxy_manager = monitor_module.proxy_manager
        
        # 初始化通知器
        self.telegram_notifier = None
        self.iyuu_notifier = None
        
        if self.telegram_config.get('enabled', False):
            self._init_telegram_notifier()
        
        if self.iyuu_config.get('enabled', False):
            self._init_iyuu_notifier()
    
    def _init_telegram_notifier(self):
        """初始化Telegram通知器"""
        try:
            bot_token = self.telegram_config.get('bot_token')
            chat_id = self.telegram_config.get('chat_id')
            
            if bot_token and chat_id:
                self.telegram_notifier = TelegramNotifier(bot_token, chat_id, self.proxy_manager)
                logger.info("Telegram通知器初始化成功")
        except Exception as e:
            logger.error(f"初始化Telegram通知器失败: {e}")
    
    def _init_iyuu_notifier(self):
        """初始化IYUU通知器"""
        try:
            token = self.iyuu_config.get('token')
            if token:
                self.iyuu_notifier = IYUUNotifier(token, self.proxy_manager)
                logger.info("IYUU通知器初始化成功")
        except Exception as e:
            logger.error(f"初始化IYUU通知器失败: {e}")
    
    def send_notification(self, changes: dict, server_status: dict):
        """发送状态变化通知"""
        if not self.telegram_notifier and not self.iyuu_notifier:
            return
        
        if not self._has_changes(changes):
            logger.debug("状态无变化，跳过通知")
            return
        
        # 发送到Telegram
        if self.telegram_notifier:
            try:
                message = self._format_change_alert_message(changes, server_status)
                self.telegram_notifier.send_message(message)
                logger.info("发送状态变化通知到Telegram")
            except Exception as e:
                logger.error(f"发送Telegram通知失败: {e}")
        
        # 发送到IYUU
        if self.iyuu_notifier:
            try:
                title, content = self._extract_title_and_content(changes, server_status)
                self.iyuu_notifier.send_message(title, content)
                logger.info("发送状态变化通知到IYUU")
            except Exception as e:
                logger.error(f"发送IYUU通知失败: {e}")
    
    def _has_changes(self, changes: dict) -> bool:
        """检查是否有状态变化"""
        return any(changes.values())
    
    def _format_change_alert_message(self, changes: dict, server_status: dict) -> str:
        """格式化状态变化通知消息"""
        message_parts = []
        
        # 新被限速的服务器
        for item in changes.get('newly_throttled', []):
            if isinstance(item, tuple):
                server_name, server_info = item
            else:
                server_name = item
                server_info = server_status.get(server_name, {})
            ips = self._extract_server_ips(server_info)
            account = server_info.get('account', '未知')
            server_status_val = server_info.get('server_status', 'unknown')
            throttle_start = server_info.get('throttle_start_time', '')
            
            # 获取服务信息
            service_running = server_info.get('service_running', None)
            if service_running is not None:
                service_status_icon = "🟢" if service_running else "🔴"
                service_status_text = "运行中" if service_running else "已停止"
            else:
                service_status_icon = "⚪"
                service_status_text = "未知"
            
            # 服务器状态图标
            status_icon = "🟢" if server_status_val == 'RUNNING' else "🔴" if server_status_val == 'SHUTOFF' else "⚪"
            status_text = "运行中" if server_status_val == 'RUNNING' else "已关机" if server_status_val == 'SHUTOFF' else "未知"
            
            message_parts.append("⚠️ <b>服务器被限速</b>")
            message_parts.append("")
            message_parts.append("")
            message_parts.append(f"IP ：{ips}")
            message_parts.append(f" ├─ 所属账户：{account}")
            message_parts.append(f" ├─ 服务器状态：{status_icon} {status_text}")
            message_parts.append(f" ├─ 流量状态：⚠️ 已限速")
            message_parts.append(f" ├─ qb状态：{service_status_icon} {service_status_text}")
            # 获取实际自动控制状态
            auto_control_enabled = False
            if hasattr(self, 'monitor_module') and self.monitor_module:
                config = getattr(self.monitor_module, 'config', {})
                monitoring_config = config.get('monitoring', {})
                auto_control_enabled = monitoring_config.get('auto_control', False)
            auto_control_text = "✅ 已启用" if auto_control_enabled else "❌ 已禁用"
            message_parts.append(f" └─ 自动控制: {auto_control_text}")
            message_parts.append("")
            
            # 添加限速开始时间
            if throttle_start:
                try:
                    import datetime as dt
                    start_dt = dt.datetime.fromisoformat(throttle_start.replace('Z', '+00:00'))
                    formatted_time = start_dt.strftime('%Y-%m-%d %H:%M:%S')
                    message_parts.append("")
                    message_parts.append(f"📊 限速开始时间: {formatted_time}")
                except Exception:
                    pass
            
            # 添加检测时间
            import datetime as dt
            message_parts.append("")
            message_parts.append(f"🕐 检测时间: {dt.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
            
            message_parts.append("")
        
        # 恢复正常的服务器
        for item in changes.get('newly_normal', []):
            if isinstance(item, tuple):
                server_name, server_info = item
            else:
                server_name = item
                server_info = server_status.get(server_name, {})
            ips = self._extract_server_ips(server_info)
            account = server_info.get('account', '未知')
            server_status_val = server_info.get('server_status', 'unknown')
            
            # 获取服务信息
            service_running = server_info.get('service_running', None)
            if service_running is not None:
                service_status_icon = "🟢" if service_running else "🔴"
                service_status_text = "运行中" if service_running else "已停止"
            else:
                service_status_icon = "⚪"
                service_status_text = "未知"
            
            # 服务器状态图标
            status_icon = "🟢" if server_status_val == 'RUNNING' else "🔴" if server_status_val == 'SHUTOFF' else "⚪"
            status_text = "运行中" if server_status_val == 'RUNNING' else "已关机" if server_status_val == 'SHUTOFF' else "未知"
            
            message_parts.append("🎉 <b>服务器恢复正常</b>")
            message_parts.append("")
            message_parts.append("")
            message_parts.append(f"IP ：{ips}")
            message_parts.append(f" ├─ 所属账户：{account}")
            message_parts.append(f" ├─ 服务器状态：{status_icon} {status_text}")
            message_parts.append(f" ├─ 流量状态：✅ 正常")
            message_parts.append(f" ├─ qb状态：{service_status_icon} {service_status_text}")
            # 获取实际自动控制状态
            auto_control_enabled = False
            if hasattr(self, 'monitor_module') and self.monitor_module:
                config = getattr(self.monitor_module, 'config', {})
                monitoring_config = config.get('monitoring', {})
                auto_control_enabled = monitoring_config.get('auto_control', False)
            auto_control_text = "✅ 已启用" if auto_control_enabled else "❌ 已禁用"
            message_parts.append(f" └─ 自动控制: {auto_control_text}")
            message_parts.append("")
            
            # 尝试计算限速时长
            import datetime as dt
            throttle_duration_info = self._calculate_throttle_duration(server_name, server_info)
            if throttle_duration_info:
                message_parts.append("")
                message_parts.append("📊 <b>限速统计：</b>")
                message_parts.append(f"开始时间: {throttle_duration_info['start_time']}")
                message_parts.append(f"结束时间: {throttle_duration_info['end_time']}")
                message_parts.append(f"持续时长: {throttle_duration_info['duration']}")
            else:
                message_parts.append("")
                message_parts.append("💡 提示: 无历史限速数据记录")
            
            message_parts.append("")
            message_parts.append(f"🕐 检测时间: {dt.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
        
        # 新离线的服务器
        for item in changes.get('newly_offline', []):
            if isinstance(item, tuple):
                server_name, server_info = item
            else:
                server_name = item
                server_info = server_status.get(server_name, {})
            ips = self._extract_server_ips(server_info)
            account = server_info.get('account', '未知')
            
            message_parts.append("🔴 <b>服务器离线</b>")
            message_parts.append("")
            message_parts.append(f"服务器: <code>{server_name}</code>")
            message_parts.append(f"IP地址: <code>{ips}</code>")
            message_parts.append(f"账户: <code>{account}</code>")
            message_parts.append(f"状态: 🔴 离线")
            message_parts.append("")
        
        # 新上线的服务器
        for item in changes.get('newly_online', []):
            if isinstance(item, tuple):
                server_name, server_info = item
            else:
                server_name = item
                server_info = server_status.get(server_name, {})
            ips = self._extract_server_ips(server_info)
            account = server_info.get('account', '未知')
            
            message_parts.append("🟢 <b>服务器上线</b>")
            message_parts.append("")
            message_parts.append(f"服务器: <code>{server_name}</code>")
            message_parts.append(f"IP地址: <code>{ips}</code>")
            message_parts.append(f"账户: <code>{account}</code>")
            message_parts.append(f"状态: 🟢 在线")
            message_parts.append("")
        
        return "\n".join(message_parts)
    
    def _calculate_throttle_duration(self, server_name: str, server_info: dict) -> dict:
        """计算限速持续时长"""
        try:
            # 优先使用已计算好的限速时长
            if 'throttle_duration' in server_info and server_info['throttle_duration'] is not None:
                duration_seconds = server_info['throttle_duration']
                
                # 格式化时长 - 使用智能显示方案
                duration_str = self._format_duration_seconds(duration_seconds)
                
                # 获取开始和结束时间
                start_time = "未知"
                end_time = "未知"
                
                if server_info.get('throttle_start_time'):
                    try:
                        import datetime as dt
                        start_dt = dt.datetime.fromisoformat(server_info['throttle_start_time'])
                        start_time = start_dt.strftime('%Y-%m-%d %H:%M:%S')
                    except Exception:
                        pass
                
                if server_info.get('throttle_end_time'):
                    try:
                        import datetime as dt
                        end_dt = dt.datetime.fromisoformat(server_info['throttle_end_time'])
                        end_time = end_dt.strftime('%Y-%m-%d %H:%M:%S')
                    except Exception:
                        pass
                
                return {
                    'start_time': start_time,
                    'end_time': end_time,
                    'duration': duration_str
                }
            
            # 如果没有已计算的时长，尝试实时计算（用于当前正在限速的情况）
            throttle_start = server_info.get('throttle_start_time')
            if throttle_start and server_info.get('traffic_throttled', False):
                import datetime as dt
                try:
                            start_dt = dt.datetime.fromisoformat(throttle_start)
                            end_dt = dt.datetime.now()
                            duration = end_dt - start_dt
                            
                            # 格式化时长 - 使用智能显示方案
                            total_seconds = int(duration.total_seconds())
                            duration_str = self._format_duration_seconds(total_seconds)
                            
                            return {
                                'start_time': start_dt.strftime('%Y-%m-%d %H:%M:%S'),
                                'end_time': end_dt.strftime('%Y-%m-%d %H:%M:%S'),
                        'duration': duration_str + " (进行中)"
                            }
                except Exception as e:
                    logger.debug(f"实时计算限速时长失败: {e}")
            
            return None
        except Exception as e:
            logger.debug(f"计算限速持续时长失败: {e}")
            return None
    
    def _extract_server_ips(self, server_info: dict) -> str:
        """提取服务器IP地址"""
        ipv4_addresses = server_info.get('ipv4_addresses', [])
        if not ipv4_addresses:
            return "未知"
        
        ips = []
        for addr_info in ipv4_addresses:
            if isinstance(addr_info, dict) and 'ip' in addr_info:
                ips.append(addr_info['ip'])
            elif isinstance(addr_info, str):
                ips.append(addr_info)
        
        return ', '.join(ips) if ips else "未知"
    
    def _get_control_info(self, server_info: dict) -> tuple:
        """获取控制类型和控制目标"""
        if not self.monitor_module:
            return "未知", "未知"
        
        # 获取服务器IP
        ipv4_addresses = server_info.get('ipv4_addresses', [])
        if not ipv4_addresses:
            return "未知", "未知"
        
        # 查找SSH配置
        for addr_info in ipv4_addresses:
            if isinstance(addr_info, dict) and 'ip' in addr_info:
                ip = addr_info['ip']
            elif isinstance(addr_info, str):
                ip = addr_info
            else:
                continue
            
            # 从MonitorModule的SSH配置中获取控制信息
            ssh_config_info = self.monitor_module.ip_to_ssh_config.get(ip)
            if ssh_config_info:
                control_type = ssh_config_info.get('control_type', '未知')
                control_target = ssh_config_info.get('control_target', '未知')
                return control_type, control_target
        
        return "未知", "未知"
    
    def _extract_title_and_content(self, changes: dict, server_status: dict) -> tuple:
        """提取IYUU通知的标题和内容"""
        title = "Netcup 监控通知"
        
        if changes.get('newly_throttled'):
            title = "⚠️ 服务器流量限速告警"
        elif changes.get('newly_normal'):
            title = "✅ 服务器流量恢复正常"
        elif changes.get('newly_offline'):
            title = "🔴 服务器离线告警"
        elif changes.get('newly_online'):
            title = "🟢 服务器上线通知"
        
        content = self._format_change_alert_message(changes, server_status)
        # 将HTML标签转换为Markdown
        content = content.replace('<b>', '**').replace('</b>', '**')
        
        return title, content
    
    def send_operation_notification(self, operation_changes: dict, server_status: dict):
        """发送操作通知（每个操作单独发送）"""
        if not self.telegram_notifier and not self.iyuu_notifier:
            return
        
        startup_operations = operation_changes.get('startup_operations', [])
        shutdown_operations = operation_changes.get('shutdown_operations', [])
        
        if not startup_operations and not shutdown_operations:
            return
        
        # 每个启动操作单独发送通知
        for operation in startup_operations:
            single_operation = {
                'has_operations': True,
                'startup_operations': [operation],
                'shutdown_operations': []
            }
            self._send_single_operation_notification(single_operation, server_status)
        
        # 每个停止操作单独发送通知
        for operation in shutdown_operations:
            single_operation = {
                'has_operations': True,
                'startup_operations': [],
                'shutdown_operations': [operation]
            }
            self._send_single_operation_notification(single_operation, server_status)
    
    def _send_single_operation_notification(self, operation_changes: dict, server_status: dict):
        """发送单个操作通知"""
        # 发送到Telegram
        if self.telegram_notifier:
            try:
                message = self._format_operation_message(operation_changes, server_status)
                self.telegram_notifier.send_message(message)
                logger.info("发送单个操作通知到Telegram")
            except Exception as e:
                logger.error(f"发送Telegram单个操作通知失败: {e}")
        
        # 发送到IYUU
        if self.iyuu_notifier:
            try:
                title, content = self._extract_operation_title_and_content(operation_changes, server_status)
                self.iyuu_notifier.send_message(title, content)
                logger.info("发送单个操作通知到IYUU")
            except Exception as e:
                logger.error(f"发送IYUU单个操作通知失败: {e}")
    
    def send_global_status_notification(self, server_status: dict, notification_type: str = "status_update"):
        """发送全局状态通知"""
        message = self._format_global_status_message(server_status, notification_type)
        
        # 发送Telegram通知
        if self.telegram_notifier:
            try:
                self.telegram_notifier.send_message(message)
                logger.info(f"发送全局状态通知到Telegram ({notification_type})")
            except Exception as e:
                logger.error(f"发送Telegram全局状态通知失败: {e}")
        
        # 发送IYUU通知
        if self.iyuu_notifier:
            try:
                title, content = self._extract_global_status_title_and_content(server_status, notification_type)
                self.iyuu_notifier.send_message(title, content)
                logger.info(f"发送全局状态通知到IYUU ({notification_type})")
            except Exception as e:
                logger.error(f"发送IYUU全局状态通知失败: {e}")
    
    def _format_operation_message(self, operation_changes: dict, server_status: dict) -> str:
        """格式化操作通知消息（新格式）"""
        message_parts = []
        
        startup_operations = operation_changes.get('startup_operations', [])
        shutdown_operations = operation_changes.get('shutdown_operations', [])
        
        # 处理启动操作
        for operation in startup_operations:
            server_name = operation.get('server', 'Unknown')
            success = operation.get('success', False)
            server_info = server_status.get(server_name, {})
            
            # 获取服务器信息
            ips = self._extract_server_ips(server_info)
            account = server_info.get('account', '未知')
            server_status_val = server_info.get('server_status', 'unknown')
            timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            
            # 获取控制信息
            control_type, control_target = self._get_control_info(server_info)
            
            # 服务器状态文本
            server_status_icon = "🟢" if server_status_val == 'RUNNING' else "🔴" if server_status_val == 'SHUTOFF' else "⚪"
            server_status_text = "正常运行" if server_status_val == 'RUNNING' else "已关机" if server_status_val == 'SHUTOFF' else "未知状态"
            
            # 获取实际流量状态
            traffic_throttled = server_info.get('traffic_throttled', False)
            traffic_status = "✅ 正常" if not traffic_throttled else "🚨 已限速"
            
            # 操作前后状态（使用实际状态而不是硬编码）
            service_status_before = operation.get('status_before', '⚪ 未知')
            service_status_after = operation.get('status_after', '⚪ 未知')
            
            # 操作结果
            operation_result = "✅ 执行成功" if success else "❌ 执行失败"
            
            message_parts.extend([
                "<b>qb自动启动通知</b>",
                "",
                "",
                f"IP ：{ips}",
                f" ├─ 所属账户：{account}",
                f" ├─ 服务器状态：{server_status_icon} {server_status_text}",
                f" ├─ 流量状态：{traffic_status}",
                f" ├─ 控制类型：{control_type}",
                f" ├─ 控制目标: {control_target}",
                f" ├─ 操作前状态: {service_status_before}",
                f" ├─ 操作后状态: {service_status_after}",
                f" └─  操作结果: {operation_result}",
                "",
                "",
                f"• 操作时间: {timestamp}"
            ])
        
        # 处理停止操作
        for operation in shutdown_operations:
            server_name = operation.get('server', 'Unknown')
            success = operation.get('success', False)
            server_info = server_status.get(server_name, {})
            
            # 获取服务器信息
            ips = self._extract_server_ips(server_info)
            account = server_info.get('account', '未知')
            server_status_val = server_info.get('server_status', 'unknown')
            timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            
            # 获取控制信息
            control_type, control_target = self._get_control_info(server_info)
            
            # 服务器状态文本
            server_status_icon = "🟢" if server_status_val == 'RUNNING' else "🔴" if server_status_val == 'SHUTOFF' else "⚪"
            server_status_text = "正常运行" if server_status_val == 'RUNNING' else "已关机" if server_status_val == 'SHUTOFF' else "未知状态"
            
            # 获取实际流量状态
            traffic_throttled = server_info.get('traffic_throttled', False)
            traffic_status = "✅ 正常" if not traffic_throttled else "🚨 已限速"
            
            # 操作前后状态（使用实际状态而不是硬编码）
            service_status_before = operation.get('status_before', '⚪ 未知')
            service_status_after = operation.get('status_after', '⚪ 未知')
            
            # 操作结果
            operation_result = "✅ 执行成功" if success else "❌ 执行失败"
            
            message_parts.extend([
                "<b>qb自动停止通知</b>",
                "",
                "",
                f"IP ：{ips}",
                f" ├─ 所属账户：{account}",
                f" ├─ 服务器状态：{server_status_icon} {server_status_text}",
                f" ├─ 流量状态：{traffic_status}",
                f" ├─ 控制类型：{control_type}",
                f" ├─ 控制目标: {control_target}",
                f" ├─ 操作前状态: {service_status_before}",
                f" ├─ 操作后状态: {service_status_after}",
                f" └─  操作结果: {operation_result}",
                "",
                "",
                f"• 操作时间: {timestamp}"
            ])
        
        return "\n".join(message_parts)
    
    def _extract_operation_title_and_content(self, operation_changes: dict, server_status: dict) -> tuple:
        """提取操作通知的IYUU标题和内容"""
        startup_operations = operation_changes.get('startup_operations', [])
        shutdown_operations = operation_changes.get('shutdown_operations', [])
        
        if startup_operations and shutdown_operations:
            title = "⚙️ 服务自动控制操作"
        elif startup_operations:
            title = "🟢 qb自动启动通知"
        elif shutdown_operations:
            title = "🔴 qb自动停止通知"
        else:
            title = "⚙️ 服务操作通知"
        
        content = self._format_operation_message(operation_changes, server_status)
        # 将HTML标签转换为Markdown
        content = content.replace('<b>', '**').replace('</b>', '**')
        
        return title, content
    
    def _format_global_status_message(self, server_status: dict, notification_type: str) -> str:
        """格式化全局状态消息"""
        import datetime as dt
        
        message_parts = []
        
        if not server_status:
            message_parts.append("⚠️ 暂无服务器数据")
            message_parts.append("")
            message_parts.append(f"⏰ 更新时间：{dt.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
            return "\n".join(message_parts)
        
        # 详细服务器状态
        message_parts.append("🖥️ <b>服务器详情:</b>")
        message_parts.append("")
        message_parts.append("")
        
        for server_name, server_info in server_status.items():
            ips = self._extract_server_ips(server_info)
            account = server_info.get('account', '未知')
            server_status_val = server_info.get('server_status', 'unknown')
            traffic_throttled = server_info.get('traffic_throttled', False)
            service_running = server_info.get('service_running', None)
            
            # 服务器状态
            if server_status_val == 'RUNNING':
                server_text = "🟢 正常运行"
            elif server_status_val == 'SHUTOFF':
                server_text = "🔴 已关机"
            else:
                server_text = "⚪ 未知"
            
            # 流量状态
            if traffic_throttled:
                traffic_text = "⚠️ 限速"
            else:
                traffic_text = "✅ 正常"
            
            # qb状态
            if service_running is not None:
                qb_text = "🟢 正常运行" if service_running else "🔴 已停止"
            else:
                qb_text = "⚪ 未知"
            
            message_parts.append(f"IP ：{ips}")
            message_parts.append(f" ├─ 所属账户：{account}")
            message_parts.append(f" ├─ 服务器状态：{server_text}")
            message_parts.append(f" ├─ 流量状态：{traffic_text}")
            message_parts.append(f" └─ qb状态：{qb_text}")
            message_parts.append("")
        
        # 统计信息
        total_servers = len(server_status)
        normal_servers = sum(1 for s in server_status.values() if s.get('server_status') == 'RUNNING')
        abnormal_servers = total_servers - normal_servers
        normal_traffic = sum(1 for s in server_status.values() if not s.get('traffic_throttled', False))
        throttled_traffic = sum(1 for s in server_status.values() if s.get('traffic_throttled', False))
        
        message_parts.append("📈 <b>系统概览：</b>")
        message_parts.append("")
        message_parts.append(f"服务器总数: {total_servers}台")
        message_parts.append(f"服务器状态正常: {normal_servers}台")
        message_parts.append(f"服务器状态异常: {abnormal_servers}台")
        message_parts.append(f"流量正常: {normal_traffic}台")
        message_parts.append(f"流量限速: {throttled_traffic}台")
        message_parts.append("")
        message_parts.append(f"⏰ 更新时间：{dt.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
        
        return "\n".join(message_parts)
    
    def _extract_global_status_title_and_content(self, server_status: dict, notification_type: str) -> tuple:
        """提取全局状态通知的IYUU标题和内容"""
        if notification_type == "startup":
            title = "🚀 系统启动完成"
        elif notification_type == "post_operation":
            title = "📊 操作完成后状态"
        else:
            title = "📊 全局状态更新"
        
        content = self._format_global_status_message(server_status, notification_type)
        # 将HTML标签转换为Markdown
        content = content.replace('<b>', '**').replace('</b>', '**')
        content = content.replace('<code>', '`').replace('</code>', '`')
        
        return title, content

    def _format_duration_seconds(self, seconds: int) -> str:
        """格式化秒数为可读时长 - 智能显示方案"""
        if seconds < 60:
            return f"{seconds}秒"
        elif seconds < 3600:
            minutes = seconds // 60
            remaining_seconds = seconds % 60
            if remaining_seconds > 0:
                return f"{minutes}分{remaining_seconds}秒"
            else:
                return f"{minutes}分钟"
        elif seconds < 86400:
            hours = seconds // 3600
            minutes = (seconds % 3600) // 60
            remaining_seconds = seconds % 60
            
            # 精确显示策略：
            # 1. 如果有分钟数，显示小时+分钟
            # 2. 如果没有分钟但有秒数，显示小时+秒数（当秒数较少时）
            # 3. 如果秒数很多（>30秒），进位到下一分钟
            if minutes > 0:
                return f"{hours}小时{minutes}分钟"
            elif remaining_seconds > 30:
                # 超过30秒时进位显示为下一分钟
                return f"{hours}小时1分钟"
            elif remaining_seconds > 0:
                # 30秒以内显示具体秒数
                return f"{hours}小时{remaining_seconds}秒"
            else:
                return f"{hours}小时"
        else:
            days = seconds // 86400
            hours = (seconds % 86400) // 3600
            remaining_seconds = seconds % 3600
            
            # 对于天级别的时长，超过30分钟时进位到下一小时
            if remaining_seconds > 1800:  # 30分钟 = 1800秒
                hours += 1
                if hours >= 24:
                    days += 1
                    hours = 0
            
            if hours > 0:
                return f"{days}天{hours}小时"
            else:
                return f"{days}天"


class TelegramNotifier:
    """Telegram通知器"""
    
    def __init__(self, bot_token: str, chat_id: str, proxy_manager=None):
        self.bot_token = bot_token
        self.chat_id = chat_id
        self.session = requests.Session()
        
        # 配置代理
        if proxy_manager and proxy_manager.is_enabled():
            proxy_manager.configure_session(self.session)
            logger.debug("Telegram通知器已配置代理")
    
    def send_message(self, message: str, parse_mode: str = 'HTML'):
        """发送Telegram消息"""
        url = f"https://api.telegram.org/bot{self.bot_token}/sendMessage"
        
        data = {
            'chat_id': self.chat_id,
            'text': message,
            'parse_mode': parse_mode
        }
        
        try:
            response = self.session.post(url, json=data, timeout=10)
            response.raise_for_status()
            logger.debug("Telegram消息发送成功")
        except Exception as e:
            logger.error(f"发送Telegram消息失败: {e}")
            raise


class IYUUNotifier:
    """IYUU通知器"""
    
    def __init__(self, token: str, proxy_manager=None):
        self.token = token
        self.session = requests.Session()
        
        # 配置代理
        if proxy_manager and proxy_manager.is_enabled():
            proxy_manager.configure_session(self.session)
            logger.debug("IYUU通知器已配置代理")
    
    def send_message(self, title: str, content: str):
        """发送IYUU消息"""
        url = f"https://iyuu.cn/{self.token}.send"
        
        data = {
            'text': title,
            'desp': content
        }
        
        try:
            response = self.session.post(url, data=data, timeout=10)
            response.raise_for_status()
            logger.debug("IYUU消息发送成功")
        except Exception as e:
            logger.error(f"发送IYUU消息失败: {e}")
            raise


class TelegramBotModule:
    """Telegram机器人模块主类"""
    
    def __init__(self, config: Dict, monitor_module=None):
        if not TELEGRAM_AVAILABLE:
            raise ImportError("pyTelegramBotAPI未安装，无法启动Telegram机器人")
        
        self.config = config
        self.telegram_config = config.get('telegram', {})
        self.monitor_module = monitor_module
        
        # 检查配置
        if not self.telegram_config.get('enabled', False):
            raise ValueError("Telegram功能未启用")
        
        bot_token = self.telegram_config.get('bot_token')
        chat_id = self.telegram_config.get('chat_id')
        
        if not bot_token or not chat_id:
            raise ValueError("Telegram配置不完整")
        
        # 获取代理管理器并配置 telebot 的代理
        proxy_manager = None
        if monitor_module and hasattr(monitor_module, 'proxy_manager'):
            proxy_manager = monitor_module.proxy_manager
        
        # 配置 telebot 的代理
        if proxy_manager and proxy_manager.is_enabled():
            proxies = proxy_manager.get_proxies_dict()
            if proxies:
                # 为 telebot 配置代理
                from telebot import apihelper
                apihelper.proxy = proxies
                logger.info(f"Telegram机器人已配置代理")
        
        # 初始化机器人
        self.bot = telebot.TeleBot(bot_token)
        self.authorized_chat_id = str(chat_id)
        
        # 初始化通知管理器
        notifications_config = config.get('notifications', {})
        self.notification_manager = NotificationManager(notifications_config, self.monitor_module)
        
        # 清理webhook并设置命令
        self._clear_webhook()
        self._setup_bot_commands()
        self._setup_handlers()
        
        # 运行状态
        self.running = False
        self.bot_thread = None
        
        logger.info("Telegram机器人模块初始化完成")
    
    def _clear_webhook(self):
        """清理webhook，确保使用polling模式"""
        try:
            webhook_info = self.bot.get_webhook_info()
            if webhook_info.url:
                logger.info(f"检测到webhook: {webhook_info.url}，正在清理...")
                self.bot.remove_webhook(drop_pending_updates=True)
                logger.info("Webhook已清理，切换为polling模式")
        except Exception as e:
            logger.warning(f"清理webhook时出错: {e}")
    
    def _setup_bot_commands(self):
        """设置机器人命令菜单"""
        try:
            commands = [
                BotCommand("status", "所有服务器状态查看"),
                BotCommand("whitelist", "查看白名单"),
                BotCommand("add_whitelist", "添加 IP 到白名单"),
                BotCommand("delete_whitelist", "从白名单删除 IP"),
                BotCommand("clear_whitelist", "清空白名单"),
                BotCommand("help", "帮助"),
                BotCommand("refresh", "刷新服务器状态")
            ]
            
            self.bot.set_my_commands(commands)
            logger.info("机器人命令菜单设置成功")
        except Exception as e:
            logger.error(f"设置机器人命令菜单失败: {e}")
    
    def _setup_handlers(self):
        """设置消息处理器"""
        
        @self.bot.message_handler(commands=['start'])
        def handle_start(message):
            if not self._is_authorized(message):
                self.bot.reply_to(message, "❌ 您没有权限使用此机器人")
                return
            
            welcome_text = """🤖 *Netcup 流量监控机器人*

欢迎使用\\! 请使用左下角的菜单按钮与机器人交互\\.

📋 *可用命令:*
• */status* \\- 查看当前服务器状态
• */help* \\- 显示帮助信息  
• */refresh* \\- 刷新服务器状态

💡 *提示:* 点击屏幕左下角的菜单按钮或直接输入命令\\."""
            
            self.bot.send_message(message.chat.id, welcome_text, parse_mode='MarkdownV2')
        
        @self.bot.message_handler(commands=['status'])
        def handle_status(message):
            if not self._is_authorized(message):
                self.bot.reply_to(message, "❌ 您没有权限使用此机器人")
                return
            
            try:
                status_text = self._get_global_status()
                self.bot.send_message(message.chat.id, status_text, parse_mode='HTML')
            except Exception as e:
                logger.error(f"处理 /status 命令失败: {e}")
                self.bot.reply_to(message, f"❌ 操作失败: {str(e)}")
        
        @self.bot.message_handler(commands=['refresh'])
        def handle_refresh(message):
            if not self._is_authorized(message):
                self.bot.reply_to(message, "❌ 您没有权限使用此机器人")
                return
            
            try:
                # 触发数据刷新
                success = event_manager.trigger_refresh("telegram")
                if success:
                    # 等待一小段时间让数据刷新完成
                    import time
                    time.sleep(2)
                    
                    # 获取刷新后的状态
                    status_text = self._get_global_status()
                    # status_text 是 HTML 格式，需要指定 parse_mode
                    self.bot.send_message(message.chat.id, status_text, parse_mode='HTML')
                else:
                    self.bot.reply_to(message, "⚠️ 刷新请求队列已满，请稍后重试")
            except Exception as e:
                logger.error(f"处理 /refresh 命令失败: {e}")
                self.bot.reply_to(message, f"❌ 操作失败: {str(e)}")
        
        @self.bot.message_handler(commands=['whitelist'])
        def handle_whitelist(message):
            if not self._is_authorized(message):
                self.bot.reply_to(message, "❌ 您没有权限使用此机器人")
                return
            
            try:
                whitelist_text = self._get_whitelist_status()
                self.bot.send_message(message.chat.id, whitelist_text, parse_mode='HTML')
            except Exception as e:
                logger.error(f"处理 /whitelist 命令失败: {e}")
                self.bot.reply_to(message, f"❌ 操作失败: {str(e)}")
        
        @self.bot.message_handler(commands=['add_whitelist'])
        def handle_add_whitelist(message):
            if not self._is_authorized(message):
                self.bot.reply_to(message, "❌ 您没有权限使用此机器人")
                return
            
            try:
                self._show_add_whitelist_menu(message)
            except Exception as e:
                logger.error(f"处理 /add_whitelist 命令失败: {e}")
                self.bot.reply_to(message, f"❌ 操作失败: {str(e)}")
        
        @self.bot.message_handler(commands=['delete_whitelist'])
        def handle_delete_whitelist(message):
            if not self._is_authorized(message):
                self.bot.reply_to(message, "❌ 您没有权限使用此机器人")
                return
            
            try:
                self._show_delete_whitelist_menu(message)
            except Exception as e:
                logger.error(f"处理 /delete_whitelist 命令失败: {e}")
                self.bot.reply_to(message, f"❌ 操作失败: {str(e)}")
        
        @self.bot.message_handler(commands=['clear_whitelist'])
        def handle_clear_whitelist(message):
            if not self._is_authorized(message):
                self.bot.reply_to(message, "❌ 您没有权限使用此机器人")
                return
            
            try:
                self._show_clear_whitelist_confirmation(message)
            except Exception as e:
                logger.error(f"处理 /clear_whitelist 命令失败: {e}")
                self.bot.reply_to(message, f"❌ 操作失败: {str(e)}")
        
        @self.bot.message_handler(commands=['help'])
        def handle_help(message):
            if not self._is_authorized(message):
                self.bot.reply_to(message, "❌ 您没有权限使用此机器人")
                return
            
            help_text = """❓ *Netcup 流量监控机器人帮助*

🎯 *功能特性:*
• *服务器监控* \\- 实时监控 Netcup 服务器流量状态
• *自动控制* \\- 限速时自动关机，恢复时自动开机
• *状态通知* \\- 状态变化时自动发送通知

📊 *状态指示:*
• 🟢 *正常运行* \\- 服务器正常运行中
• ✅ *正常* \\- 服务器流量正常
• 🚨 *已限速* \\- 服务器流量被限制
• 🔴 *自动关机* \\- 因限速自动关机

💡 *使用方法:*
• 使用左下角菜单按钮访问功能
• 点击 */status* 查看当前状态
• 点击 */refresh* 获取最新状态
• 此机器人仅限授权用户使用

⚙️ *技术信息:*
• 监控间隔: 每 5 分钟
• 支持多账户监控
• 实时 Telegram 通知"""
            
            self.bot.send_message(message.chat.id, help_text, parse_mode='MarkdownV2')
        
        @self.bot.callback_query_handler(func=lambda call: True)
        def handle_callback_query(call):
            if not self._is_authorized_callback(call):
                self.bot.answer_callback_query(call.id, "❌ 您没有权限使用此机器人")
                return
            
            try:
                self._handle_callback(call)
            except Exception as e:
                logger.error(f"处理回调查询失败: {e}")
                self.bot.answer_callback_query(call.id, "❌ 操作失败")
        
        @self.bot.message_handler(func=lambda message: True)
        def handle_other_messages(message):
            if not self._is_authorized(message):
                self.bot.reply_to(message, "❌ 您没有权限使用此机器人")
                return
            
            help_text = """💡 请使用左下角的菜单按钮或以下命令:

• `/status` - 查看服务器状态
• `/whitelist` - 查看白名单
• `/add_whitelist` - 添加IP到白名单
• `/delete_whitelist` - 从白名单删除IP
• `/clear_whitelist` - 清空白名单
• `/help` - 显示帮助信息
• `/refresh` - 刷新服务器状态"""
            
            self.bot.send_message(message.chat.id, help_text)
    
    def _is_authorized(self, message) -> bool:
        """验证用户权限"""
        return str(message.chat.id) == self.authorized_chat_id
    
    def _is_authorized_callback(self, call) -> bool:
        """验证回调查询权限"""
        return str(call.message.chat.id) == self.authorized_chat_id
    
    def _get_global_status(self) -> str:
        """获取全局状态"""
        try:
            if not self.monitor_module:
                return "❌ 监控器未初始化，无法获取服务器信息"
            
            current_servers = self.monitor_module.get_current_status()
            
            if not current_servers:
                return "⚠️ 暂无服务器数据"
            
            message_parts = []
            message_parts.append("🖥️ <b>服务器详情:</b>")
            message_parts.append("")
            
            # 统计变量
            total_servers = len(current_servers)
            normal_status_count = 0
            abnormal_status_count = 0
            normal_traffic_count = 0
            throttled_traffic_count = 0
            
            # 遍历所有服务器显示详情
            for server_name, server_info in current_servers.items():
                ips = server_info.get('ipv4_addresses', [])
                primary_ip = ips[0] if ips else 'N/A'
                account = server_info.get('account', 'Unknown')
                server_status = server_info.get('server_status', 'UNKNOWN')
                traffic_throttled = server_info.get('traffic_throttled', False)
                service_running = server_info.get('service_running', None)
                
                # 统计服务器状态
                if server_status == 'RUNNING':
                    normal_status_count += 1
                    server_status_text = "🟢 正常运行"
                elif server_status == 'SHUTOFF':
                    abnormal_status_count += 1
                    server_status_text = "🔴 已关机"
                else:
                    abnormal_status_count += 1
                    server_status_text = "⚪ 未知状态"
                
                # 统计流量状态
                if traffic_throttled:
                    throttled_traffic_count += 1
                    traffic_status_text = "🚨 已限速"
                else:
                    normal_traffic_count += 1
                    traffic_status_text = "✅ 正常"
                
                # qb服务状态
                if service_running is not None:
                    qb_status_text = "🟢 正常运行" if service_running else "🔴 已停止"
                else:
                    qb_status_text = "⚪ 未知状态"
                
                # 显示服务器详情
                message_parts.append(f"IP：{primary_ip}")
                message_parts.append(f" ├─ 所属账户：{account}")
                message_parts.append(f" ├─ 服务器状态：{server_status_text}")
                message_parts.append(f" ├─ 流量状态：{traffic_status_text}")
                message_parts.append(f" └─ qb状态：{qb_status_text}")
                message_parts.append("")
                
            # 系统概览
            message_parts.append("📈 <b>系统概览：</b>")
            message_parts.append("")
            message_parts.append(f"服务器总数: {total_servers}台")
            message_parts.append(f"服务器状态正常: {normal_status_count}台")
            message_parts.append(f"服务器状态异常: {abnormal_status_count}台")
            message_parts.append(f"流量正常: {normal_traffic_count}台")
            message_parts.append(f"流量限速: {throttled_traffic_count}台")
            message_parts.append("")
            message_parts.append(f"⏰ 更新时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
            
            return "\n".join(message_parts)
            
        except Exception as e:
            logger.error(f"获取全局状态失败: {e}")
            return f"❌ 获取状态失败: {str(e)}"
    
    
    def _get_whitelist_status(self) -> str:
        """获取白名单状态"""
        try:
            if not self.monitor_module:
                return "❌ 监控器未初始化，无法获取白名单信息"
            
            whitelist_ips = self.monitor_module.get_whitelist_manager().list_whitelist()
            current_servers = self.monitor_module.get_current_status()
            
            if not whitelist_ips:
                return "📋 <b>当前白名单为空</b>\n\n💡 使用 /add_whitelist 命令添加IP到白名单"
            
            message_parts = []
            message_parts.append(f"📋 <b>当前白名单 (共{len(whitelist_ips)}个IP):</b>")
            message_parts.append("")
            
            for ip in whitelist_ips:
                # 查找对应的服务器
                server_info = None
                for name, info in current_servers.items():
                    if ip in info.get('ipv4_addresses', []):
                        server_info = info
                        break
                
                message_parts.append(f"IP：{ip}")
                if server_info:
                    account = server_info.get('account', 'Unknown')
                    server_status = server_info.get('server_status', 'UNKNOWN')
                    traffic_throttled = server_info.get('traffic_throttled', False)
                    service_running = server_info.get('service_running', None)
                    
                    # 服务器状态
                    if server_status == 'RUNNING':
                        server_status_text = "🟢 正常运行"
                    elif server_status == 'SHUTOFF':
                        server_status_text = "🔴 已关机"
                else:
                    server_status_text = "⚪ 未知状态"
                
                # 流量状态
                if traffic_throttled:
                    traffic_status_text = "🚨 已限速"
                else:
                    traffic_status_text = "✅ 正常"
                
                # qb服务状态
                if service_running is not None:
                    qb_status_text = "🟢 正常运行" if service_running else "🔴 已停止"
                else:
                    qb_status_text = "⚪ 未知状态"
                
                message_parts.append(f" ├─ 所属账户：{account}")
                message_parts.append(f" ├─ 服务器状态：{server_status_text}")
                message_parts.append(f" ├─ 流量状态：{traffic_status_text}")
                message_parts.append(f" └─ qb状态：{qb_status_text}")
            else:
                message_parts.append(" └─ ⚪ 未找到对应服务器")
                
                message_parts.append("")
            
            return "\n".join(message_parts)
            
        except Exception as e:
            logger.error(f"获取白名单状态失败: {e}")
            return f"❌ 获取白名单状态失败: {str(e)}"
    
    def _show_add_whitelist_menu(self, message):
        """显示添加白名单菜单"""
        if not self.monitor_module:
            self.bot.reply_to(message, "❌ 监控器未初始化")
            return
        
        current_servers = self.monitor_module.get_current_status()
        whitelist_ips = set(self.monitor_module.get_whitelist_manager().list_whitelist())
        
        # 找出不在白名单中的服务器
        available_servers = []
        for server_name, server_info in current_servers.items():
            server_ips = server_info.get('ipv4_addresses', [])
            if not any(ip in whitelist_ips for ip in server_ips):
                available_servers.append((server_name, server_info))
        
        if not available_servers:
            self.bot.reply_to(message, "✅ 所有服务器都已在白名单中")
            return
        
        # 构建消息内容
        message_parts = []
        message_parts.append("<b>选择要添加到白名单的服务器IP:</b>")
        message_parts.append("")
        
        # 创建内联键盘
        keyboard = InlineKeyboardMarkup()
        
        for server_name, server_info in available_servers:
            primary_ip = server_info.get('ipv4_addresses', ['N/A'])[0]
            account = server_info.get('account', 'Unknown')
            server_status = server_info.get('server_status', 'UNKNOWN')
            traffic_throttled = server_info.get('traffic_throttled', False)
            service_running = server_info.get('service_running', None)
            
            # 服务器状态
            if server_status == 'RUNNING':
                server_status_text = "🟢 正常运行"
            elif server_status == 'SHUTOFF':
                server_status_text = "🔴 已关机"
            else:
                server_status_text = "⚪ 未知状态"
            
            # 流量状态
            if traffic_throttled:
                traffic_status_text = "🚨 已限速"
            else:
                traffic_status_text = "✅ 正常"
            
            # qb服务状态
            if service_running is not None:
                qb_status_text = "🟢 正常运行" if service_running else "🔴 已停止"
            else:
                qb_status_text = "⚪ 未知状态"
            
            # 添加服务器详情到消息
            message_parts.append(f"IP：{primary_ip}")
            message_parts.append(f" ├─ 所属账户：{account}")
            message_parts.append(f" ├─ 服务器状态：{server_status_text}")
            message_parts.append(f" ├─ 流量状态：{traffic_status_text}")
            message_parts.append(f" └─ qb状态：{qb_status_text}")
            message_parts.append("")
            
            # 添加按钮
            callback_data = f"add_whitelist:{primary_ip}"
            keyboard.add(InlineKeyboardButton(f"➕ {primary_ip}（{account}）", callback_data=callback_data))
        
        self.bot.send_message(
            message.chat.id,
            "\n".join(message_parts),
            reply_markup=keyboard,
            parse_mode='HTML'
        )
    
    def _show_delete_whitelist_menu(self, message):
        """显示删除白名单菜单"""
        if not self.monitor_module:
            self.bot.reply_to(message, "❌ 监控器未初始化")
            return
        
        whitelist_ips = self.monitor_module.get_whitelist_manager().list_whitelist()
        current_servers = self.monitor_module.get_current_status()
        
        if not whitelist_ips:
            self.bot.reply_to(message, "⚠️ 白名单为空，无需删除")
            return
        
        # 构建消息内容
        message_parts = []
        message_parts.append("<b>选择要从白名单删除的服务器IP:</b>")
        message_parts.append("")
        
        # 创建内联键盘
        keyboard = InlineKeyboardMarkup()
        
        for ip in whitelist_ips:
            # 查找对应的服务器信息
            server_info = None
            for name, info in current_servers.items():
                if ip in info.get('ipv4_addresses', []):
                    server_info = info
                    break
            
            if server_info:
                account = server_info.get('account', 'Unknown')
                server_status = server_info.get('server_status', 'UNKNOWN')
                traffic_throttled = server_info.get('traffic_throttled', False)
                service_running = server_info.get('service_running', None)
                
                # 服务器状态
                if server_status == 'RUNNING':
                    server_status_text = "🟢 正常运行"
                elif server_status == 'SHUTOFF':
                    server_status_text = "🔴 已关机"
                else:
                    server_status_text = "⚪ 未知状态"
                
                # 流量状态
                if traffic_throttled:
                    traffic_status_text = "🚨 已限速"
                else:
                    traffic_status_text = "✅ 正常"
                
                # qb服务状态
                if service_running is not None:
                    qb_status_text = "🟢 正常运行" if service_running else "🔴 已停止"
                else:
                    qb_status_text = "⚪ 未知状态"
                
                # 添加服务器详情到消息
                message_parts.append(f"IP：{ip}")
                message_parts.append(f" ├─ 所属账户：{account}")
                message_parts.append(f" ├─ 服务器状态：{server_status_text}")
                message_parts.append(f" ├─ 流量状态：{traffic_status_text}")
                message_parts.append(f" └─ qb状态：{qb_status_text}")
                message_parts.append("")
                
                # 添加按钮（包含账户信息）
                callback_data = f"delete_whitelist:{ip}"
                keyboard.add(InlineKeyboardButton(f"➖ {ip}（{account}）", callback_data=callback_data))
            else:
                # 未找到对应服务器
                account = "未知账户"
                message_parts.append(f"IP：{ip}")
                message_parts.append(f" └─ ⚪ 未找到对应服务器")
                message_parts.append("")
                
                # 添加按钮（未知账户）
                callback_data = f"delete_whitelist:{ip}"
                keyboard.add(InlineKeyboardButton(f"➖ {ip}（{account}）", callback_data=callback_data))
        
        self.bot.send_message(
            message.chat.id,
            "\n".join(message_parts),
            reply_markup=keyboard,
            parse_mode='HTML'
        )
    
    def _show_clear_whitelist_confirmation(self, message):
        """显示清空白名单确认"""
        if not self.monitor_module:
            self.bot.reply_to(message, "❌ 监控器未初始化")
            return
        
        whitelist_ips = self.monitor_module.get_whitelist_manager().list_whitelist()
        current_servers = self.monitor_module.get_current_status()
        
        if not whitelist_ips:
            self.bot.reply_to(message, "⚠️ 白名单已经为空")
            return
        
        # 生成确认令牌
        token = str(uuid.uuid4())[:8]
        
        # 构建消息内容
        message_parts = []
        message_parts.append("<b>⚠️ 确认要清空白名单吗？</b>")
        message_parts.append("")
        message_parts.append("<b>当前白名单地址有：</b>")
        
        # 显示每个白名单IP和对应的账户
        for ip in whitelist_ips:
            # 查找对应的服务器信息
            account = "未知账户"
            for name, info in current_servers.items():
                if ip in info.get('ipv4_addresses', []):
                    account = info.get('account', '未知账户')
                    break
            message_parts.append(f"{ip}（{account}）")
        
        message_parts.append("")
        message_parts.append(f"当前白名单包含 <b>{len(whitelist_ips)}</b> 个IP地址。")
        message_parts.append("")
        message_parts.append("清空后，所有服务器都将受到自动控制影响")
        
        # 创建确认键盘
        keyboard = InlineKeyboardMarkup()
        keyboard.row(
            InlineKeyboardButton("✅ 确认清空", callback_data=f"clear_whitelist:confirm:{token}"),
            InlineKeyboardButton("❌ 取消", callback_data=f"clear_whitelist:cancel:{token}")
        )
        
        self.bot.send_message(
            message.chat.id,
            "\n".join(message_parts),
            reply_markup=keyboard,
            parse_mode='HTML'
        )
    
    def _handle_callback(self, call):
        """处理回调查询"""
        data_parts = call.data.split(':')
        
        if len(data_parts) < 2:
            self.bot.answer_callback_query(call.id, "❌ 回调数据格式错误")
            return
        
        action = data_parts[0]
        
        if action == "add_whitelist":
            ip = data_parts[1]
            self._handle_add_whitelist_callback(call, ip)
        
        elif action == "delete_whitelist":
            ip = data_parts[1]
            self._handle_delete_whitelist_callback(call, ip)
        
        elif action == "clear_whitelist":
            if len(data_parts) < 3:
                self.bot.answer_callback_query(call.id, "❌ 回调数据格式错误")
                return
            confirm_action = data_parts[1]
            token = data_parts[2]
            self._handle_clear_whitelist_callback(call, confirm_action, token)
        
        else:
            self.bot.answer_callback_query(call.id, "❌ 未知操作")
    
    def _handle_add_whitelist_callback(self, call, ip):
        """处理添加白名单回调"""
        try:
            if not self.monitor_module:
                self.bot.answer_callback_query(call.id, "❌ 监控器未初始化")
                return
            
            user_id = str(call.from_user.id)
            whitelist_manager = self.monitor_module.get_whitelist_manager()
            success, message = whitelist_manager.add_ip(ip, user_id)
            
            if success:
                # 生成符合图片格式的响应消息
                response_message = self._format_whitelist_response(ip, "add")
                self.bot.answer_callback_query(call.id, "✅ 添加成功")
                self.bot.edit_message_text(response_message, call.message.chat.id, call.message.message_id, parse_mode='HTML')
            else:
                self.bot.answer_callback_query(call.id, message)
                
        except Exception as e:
            logger.error(f"处理添加白名单回调失败: {e}")
            self.bot.answer_callback_query(call.id, "❌ 操作失败")
    
    def _handle_delete_whitelist_callback(self, call, ip):
        """处理删除白名单回调"""
        try:
            if not self.monitor_module:
                self.bot.answer_callback_query(call.id, "❌ 监控器未初始化")
                return
            
            user_id = str(call.from_user.id)
            whitelist_manager = self.monitor_module.get_whitelist_manager()
            success, message = whitelist_manager.remove_ip(ip, user_id)
            
            if success:
                # 生成符合图片格式的响应消息
                response_message = self._format_whitelist_response(ip, "delete")
                self.bot.answer_callback_query(call.id, "✅ 删除成功")
                self.bot.edit_message_text(response_message, call.message.chat.id, call.message.message_id, parse_mode='HTML')
            else:
                self.bot.answer_callback_query(call.id, message)
                
        except Exception as e:
            logger.error(f"处理删除白名单回调失败: {e}")
            self.bot.answer_callback_query(call.id, "❌ 操作失败")
    
    def _handle_clear_whitelist_callback(self, call, confirm_action, token):
        """处理清空白名单回调"""
        try:
            if not self.monitor_module:
                self.bot.answer_callback_query(call.id, "❌ 监控器未初始化")
                return
            
            if confirm_action == "cancel":
                self.bot.answer_callback_query(call.id, "❌ 操作已取消")
                self.bot.edit_message_text("❌ 操作已取消，白名单保持不变", 
                                         call.message.chat.id, call.message.message_id)
                return
            
            elif confirm_action == "confirm":
                user_id = str(call.from_user.id)
                whitelist_manager = self.monitor_module.get_whitelist_manager()
                success, message = whitelist_manager.clear_whitelist(user_id)
                
                if success:
                    self.bot.answer_callback_query(call.id, "✅ 清空成功")
                    full_message = f"{message}\n⚙️ 所有服务器现在都受自动控制影响"
                    self.bot.edit_message_text(full_message, call.message.chat.id, call.message.message_id)
                else:
                    self.bot.answer_callback_query(call.id, message)
            
        except Exception as e:
            logger.error(f"处理清空白名单回调失败: {e}")
            self.bot.answer_callback_query(call.id, "❌ 操作失败")
    
    def _format_whitelist_response(self, ip: str, action: str) -> str:
        """格式化白名单操作响应消息"""
        try:
            if not self.monitor_module:
                return "❌ 监控器未初始化"
            
            current_servers = self.monitor_module.get_current_status()
            
            # 查找对应的服务器信息
            server_info = None
            for name, info in current_servers.items():
                if ip in info.get('ipv4_addresses', []):
                    server_info = info
                    break
            
            # 获取账户名称
            if server_info:
                account = server_info.get('account', '未知账户')
            else:
                account = '未知账户'
            
            # 返回简洁的成功消息
            if action == "add":
                return f"✅ 成功添加 {ip}（{account}）到白名单"
            else:
                return f"✅ 成功从白名单删除 {ip}（{account}）"
            
        except Exception as e:
            logger.error(f"格式化白名单响应失败: {e}")
            if action == "add":
                return f"✅ 成功添加 {ip} 到白名单"
            else:
                return f"✅ 成功从白名单删除 {ip}"
    
    def _escape_markdown(self, text: str) -> str:
        """转义MarkdownV2特殊字符"""
        escape_chars = ['_', '*', '[', ']', '(', ')', '~', '`', '>', '#', '+', '-', '=', '|', '{', '}', '.', '!']
        for char in escape_chars:
            text = text.replace(char, f'\\{char}')
        return text
    
    def start(self):
        """启动Telegram机器人"""
        if self.running:
            logger.warning("Telegram机器人已在运行")
            return
        
        def run_bot():
            try:
                logger.info("Telegram机器人开始polling")
                self.bot.polling(none_stop=True, interval=1, timeout=20)
            except Exception as e:
                logger.error(f"Telegram机器人运行失败: {e}")
                event_manager.trigger_shutdown()
        
        self.running = True
        self.bot_thread = threading.Thread(target=run_bot, daemon=True)
        self.bot_thread.start()
        logger.info("Telegram机器人模块已启动")
    
    def stop(self):
        """停止Telegram机器人"""
        self.running = False
        if self.bot:
            self.bot.stop_polling()
        logger.info("Telegram机器人模块已停止")
    
    def get_notification_manager(self) -> NotificationManager:
        """获取通知管理器"""
        return self.notification_manager
    
    def _format_duration_seconds(self, seconds: int) -> str:
        """格式化秒数为可读时长 - 智能显示方案"""
        if seconds < 60:
            return f"{seconds}秒"
        elif seconds < 3600:
            minutes = seconds // 60
            remaining_seconds = seconds % 60
            if remaining_seconds > 0:
                return f"{minutes}分{remaining_seconds}秒"
            else:
                return f"{minutes}分钟"
        elif seconds < 86400:
            hours = seconds // 3600
            minutes = (seconds % 3600) // 60
            remaining_seconds = seconds % 60
            
            # 精确显示策略：
            # 1. 如果有分钟数，显示小时+分钟
            # 2. 如果没有分钟但有秒数，显示小时+秒数（当秒数较少时）
            # 3. 如果秒数很多（>30秒），进位到下一分钟
            if minutes > 0:
                return f"{hours}小时{minutes}分钟"
            elif remaining_seconds > 30:
                # 超过30秒时进位显示为下一分钟
                return f"{hours}小时1分钟"
            elif remaining_seconds > 0:
                # 30秒以内显示具体秒数
                return f"{hours}小时{remaining_seconds}秒"
            else:
                return f"{hours}小时"
        else:
            days = seconds // 86400
            hours = (seconds % 86400) // 3600
            remaining_seconds = seconds % 3600
            
            # 对于天级别的时长，超过30分钟时进位到下一小时
            if remaining_seconds > 1800:  # 30分钟 = 1800秒
                hours += 1
                if hours >= 24:
                    days += 1
                    hours = 0
            
            if hours > 0:
                return f"{days}天{hours}小时"
            else:
                return f"{days}天"
