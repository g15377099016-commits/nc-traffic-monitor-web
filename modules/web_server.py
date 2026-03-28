#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Web服务器模块 - 提供Web界面和RESTful API
"""

import os
import json
import time
import threading
import subprocess
from datetime import datetime
from typing import Dict, Any, Optional
import logging

try:
    from flask import Flask, render_template, request, jsonify, session, redirect, url_for
    FLASK_AVAILABLE = True
except ImportError:
    FLASK_AVAILABLE = False

from .shared import SafeFileManager, event_manager, LogManager, config_manager

# 设置模块日志
logger = LogManager.setup_module_logger('web')


class AuthManager:
    """认证管理器 - 处理Web界面的用户认证"""
    
    def __init__(self, username: str, password: str):
        self.username = username
        self.password = password
        self.session_timeout = 3600  # 1小时超时
    
    def login(self, username: str, password: str) -> bool:
        """用户登录验证"""
        if username == self.username and password == self.password:
            session['logged_in'] = True
            session['login_time'] = time.time()
            session['username'] = username
            logger.info(f"用户 {username} 登录成功")
            return True
        logger.warning(f"用户 {username} 登录失败")
        return False
    
    def logout(self):
        """用户登出"""
        if 'username' in session:
            logger.info(f"用户 {session['username']} 登出")
        session.clear()
    
    def is_authenticated(self) -> bool:
        """检查用户是否已认证"""
        if not session.get('logged_in'):
            return False
        
        # 检查会话超时
        login_time = session.get('login_time', 0)
        if time.time() - login_time > self.session_timeout:
            logger.info("用户会话超时，自动登出")
            session.clear()
            return False
        
        return True
    
    def require_auth(self, f):
        """装饰器：要求用户认证"""
        def decorated_function(*args, **kwargs):
            if not self.is_authenticated():
                return jsonify({'success': False, 'message': '需要管理员权限'}), 401
            return f(*args, **kwargs)
        decorated_function.__name__ = f.__name__
        return decorated_function


class WebDataProvider:
    """Web数据提供器 - 为Web界面提供数据"""
    
    def __init__(self, monitor_module=None):
        self.monitor_module = monitor_module
        self.status_file = "data/last_status.json"
        self.whitelist_file = "data/whitelist.json"
    
    def get_server_stats(self) -> Dict[str, int]:
        """获取服务器统计数据"""
        servers = self.get_servers_data()
        
        total_servers = len(servers)
        normal_servers = sum(1 for server in servers.values() if not server.get('traffic_throttled', False))
        throttled_servers = sum(1 for server in servers.values() if server.get('traffic_throttled', False))
        
        return {
            'total': total_servers,
            'normal': normal_servers,
            'throttled': throttled_servers
        }
    
    def get_servers_data(self) -> Dict[str, Any]:
        """获取服务器数据"""
        if self.monitor_module:
            # 如果监控模块可用，直接获取当前状态
            return self.monitor_module.get_current_status()
        else:
            # 否则从文件读取
            return SafeFileManager.read_json_with_lock(self.status_file, {})
    
    def get_whitelist_data(self) -> list:
        """获取白名单数据"""
        if self.monitor_module:
            return self.monitor_module.get_whitelist_manager().list_whitelist()
        else:
            data = SafeFileManager.read_json_with_lock(self.whitelist_file, {})
            return data.get('whitelist', [])
    
    def get_servers_with_whitelist_info(self) -> list:
        """获取包含白名单信息的服务器列表"""
        servers = self.get_servers_data()
        whitelist_ips = set(self.get_whitelist_data())
        
        result = []
        for server_name, server_info in servers.items():
            # 获取服务器IP - 正确提取IP地址字符串
            ipv4_addresses = server_info.get('ipv4_addresses', [])
            server_ips = []
            for addr_info in ipv4_addresses:
                if isinstance(addr_info, dict) and 'ip' in addr_info:
                    server_ips.append(addr_info['ip'])
                elif isinstance(addr_info, str):
                    server_ips.append(addr_info)
            
            primary_ip = server_ips[0] if server_ips else 'N/A'
            
            # 检查是否在白名单中
            is_whitelisted = any(ip in whitelist_ips for ip in server_ips)
            
            # 获取qb状态
            qb_status = self._get_qb_status(server_info)
            
            # 格式化流量信息
            monthly_stats = server_info.get('monthly_stats', {})
            traffic_info = self._format_traffic_info(monthly_stats)
            
            # 格式化上传和下载信息
            upload_info = self._format_single_traffic(monthly_stats.get('tx_gib', 0))
            download_info = self._format_single_traffic(monthly_stats.get('rx_gib', 0))
            
            # 格式化监控时间
            last_updated = server_info.get('last_updated', '')
            monitor_time = self._format_datetime(last_updated)
            
            # 格式化限速时长信息
            throttle_duration_info = self._format_throttle_duration_info(server_info)
            
            result.append({
                'name': server_name,
                'ip': primary_ip,
                'account': server_info.get('account', 'Unknown'),
                'server_status': server_info.get('server_status', 'UNKNOWN'),
                'traffic_throttled': server_info.get('traffic_throttled', False),
                'qb_status': qb_status,
                'is_whitelisted': is_whitelisted,
                'traffic_info': traffic_info,
                'upload_info': upload_info,
                'download_info': download_info,
                'throttle_duration_info': throttle_duration_info,
                'monitor_time': monitor_time,
                'uptime': server_info.get('uptime', 'N/A')
            })
        
        return result
    
    def _get_qb_status(self, server_info: Dict) -> str:
        """获取qBittorrent状态"""
        # 首先检查服务器状态
        server_status = server_info.get('server_status', 'unknown')
        service_running = server_info.get('service_running', False)
        service_status = server_info.get('service_status', 'UNKNOWN')
        traffic_throttled = server_info.get('traffic_throttled', False)
        
        # 如果服务器关机，qBittorrent肯定不运行
        if server_status == 'SHUTOFF':
            return "服务器已关机"
        elif server_status != 'RUNNING':
            return f"服务器状态异常({server_status})"
        
        # 服务器运行中，根据服务状态判断
        if service_status == 'SERVER_OFFLINE':
            return "服务器已关机"
        elif service_status == 'SERVER_UNKNOWN':
            return "服务器状态未知"
        elif service_status == 'ERROR':
            return "检测失败"
        elif service_running is True and not traffic_throttled:
            return "正常运行"
        elif service_running is True and traffic_throttled:
            return "运行中(限速)"
        elif service_running is False and traffic_throttled:
            return "已停止(限速)"
        elif service_running is False:
            return "已停止"
        elif service_running is None:
            return "未知"
        else:
            return service_status if service_status != 'UNKNOWN' else "未知"
    
    def _format_traffic_info(self, monthly_stats: Dict) -> str:
        """格式化流量信息"""
        if not monthly_stats:
            return "N/A"
        
        total_gib = monthly_stats.get('total_gib', 0)
        if total_gib > 1024:
            return f"{total_gib / 1024:.2f} TB"
        else:
            return f"{total_gib:.2f} GB"
    
    def _format_single_traffic(self, gib_value: float) -> str:
        """格式化单个流量数据（上传或下载）"""
        if gib_value is None or gib_value == 0:
            return "0.00 GB"
        
        if gib_value > 1024:
            return f"{gib_value / 1024:.2f} TB"
        else:
            return f"{gib_value:.2f} GB"
    
    def _format_datetime(self, datetime_str: str) -> str:
        """格式化日期时间"""
        if not datetime_str:
            return "N/A"
        
        try:
            dt = datetime.fromisoformat(datetime_str.replace('Z', '+00:00'))
            return dt.strftime('%Y-%m-%d %H:%M:%S')
        except:
            return datetime_str
    
    def _format_throttle_duration_info(self, server_info: Dict) -> Dict:
        """格式化上次限速时长信息"""
        current_throttled = server_info.get('traffic_throttled', False)
        
        # 情况1：正在限速中 - 不显示限速时长，tooltip显示已有数据
        if current_throttled:
            start_time = server_info.get('throttle_start_time')
            tooltip_info = self._format_throttle_tooltip_for_current(start_time)
            return {
                'status': 'throttling_now',
                'display': '暂无数据',
                'tooltip': tooltip_info,
                'reason': '服务器正在限速中'
            }
        
        # 情况2：不在限速状态，检查是否有完整的历史限速记录可以计算时长
        if self._can_calculate_throttle_duration(server_info):
            duration_seconds = server_info.get('throttle_duration')
            if duration_seconds is not None and duration_seconds > 0:
                # 有完整的历史限速记录且可以计算时长
                formatted_duration = self._format_duration_seconds(duration_seconds)
                tooltip_info = self._format_throttle_tooltip(
                    server_info.get('throttle_start_time'),
                    server_info.get('throttle_end_time')
                )
                return {
                    'status': 'has_history',
                    'display': formatted_duration,
                    'tooltip': tooltip_info,
                    'reason': '显示上次限速时长'
                }
        
        # 情况3：无历史限速记录或数据不完整无法计算时长
        tooltip_info = self._format_throttle_tooltip_for_incomplete_data(server_info)
        return {
            'status': 'no_history',
            'display': '暂无数据',
            'tooltip': tooltip_info,
            'reason': '数据不完整或从未限速过'
        }
    
    def _can_calculate_throttle_duration(self, server_info: Dict) -> bool:
        """检查是否可以计算限速时长（需要开始时间和结束时间都有效）"""
        start_time = server_info.get('throttle_start_time')
        end_time = server_info.get('throttle_end_time')
        
        # 需要开始时间和结束时间都不为None才能计算时长
        return (start_time is not None and 
                end_time is not None and 
                self._is_valid_datetime_string(start_time) and 
                self._is_valid_datetime_string(end_time))
    
    def _is_valid_datetime_string(self, datetime_str: str) -> bool:
        """验证日期时间字符串是否有效"""
        if not datetime_str:
            return False
        try:
            datetime.fromisoformat(datetime_str)
            return True
        except (ValueError, TypeError):
            return False
    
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
    
    def _format_throttle_tooltip(self, start_time: str, end_time: str) -> Optional[Dict]:
        """格式化限速时间提示信息"""
        if not start_time or not end_time:
            return None
        
        try:
            start_dt = datetime.fromisoformat(start_time)
            end_dt = datetime.fromisoformat(end_time)
            
            return {
                'start_time': start_dt.strftime('%Y-%m-%d %H:%M:%S'),
                'end_time': end_dt.strftime('%Y-%m-%d %H:%M:%S')
            }
        except Exception:
            return None
    
    def _format_throttle_tooltip_for_current(self, start_time: str) -> Dict:
        """格式化当前限速状态的tooltip信息"""
        if start_time:
            try:
                start_dt = datetime.fromisoformat(start_time)
                return {
                    'start_time': start_dt.strftime('%Y-%m-%d %H:%M:%S'),
                    'end_time': '未知'
                }
            except Exception:
                pass
        
        return {
            'start_time': '未知',
            'end_time': '未知'
        }
    
    def _format_throttle_tooltip_for_no_history(self) -> Dict:
        """格式化无历史记录状态的tooltip信息"""
        return {
            'start_time': '未知',
            'end_time': '未知'
        }
    
    def _format_throttle_tooltip_for_incomplete_data(self, server_info: Dict) -> Dict:
        """格式化数据不完整状态的tooltip信息"""
        start_time = server_info.get('throttle_start_time')
        end_time = server_info.get('throttle_end_time')
        
        # 格式化开始时间
        if start_time and self._is_valid_datetime_string(start_time):
            try:
                start_dt = datetime.fromisoformat(start_time)
                formatted_start = start_dt.strftime('%Y-%m-%d %H:%M:%S')
            except Exception:
                formatted_start = '未知'
        else:
            formatted_start = '未知'
        
        # 格式化结束时间
        if end_time and self._is_valid_datetime_string(end_time):
            try:
                end_dt = datetime.fromisoformat(end_time)
                formatted_end = end_dt.strftime('%Y-%m-%d %H:%M:%S')
            except Exception:
                formatted_end = '未知'
        else:
            formatted_end = '未知'
        
        return {
            'start_time': formatted_start,
            'end_time': formatted_end
        }


class WebServerModule:
    """Web服务器模块主类"""
    
    def __init__(self, config: Dict, monitor_module=None, config_path: str = 'config.json'):
        if not FLASK_AVAILABLE:
            raise ImportError("Flask未安装，无法启动Web服务器")
        
        self.config = config
        self.config_path = config_path
        self.web_config = config.get('web', {})
        self.monitor_module = monitor_module
        self.reload_container_name = os.environ.get('NC_RELOAD_CONTAINER_NAME', '').strip()
        
        # 初始化组件
        self.auth_manager = AuthManager(
            username=self.web_config.get('username', 'admin'),
            password=self.web_config.get('password', 'password')
        )
        self.data_provider = WebDataProvider(monitor_module)
        
        # 创建Flask应用
        self.app = Flask(__name__, 
                        template_folder='../templates',
                        static_folder='../static')
        self.app.secret_key = os.urandom(24)  # 随机密钥
        
        # 注册路由
        self._register_routes()
        
        # 运行状态
        self.running = False
        self.server_thread = None
        
        logger.info("Web服务器模块初始化完成")
    
    def _register_routes(self):
        """注册Web路由"""
        
        def require_auth(f):
            """认证装饰器"""
            def decorated_function(*args, **kwargs):
                if not self.auth_manager.is_authenticated():
                    return jsonify({'success': False, 'message': '需要管理员登录'}), 401
                return f(*args, **kwargs)
            decorated_function.__name__ = f.__name__
            return decorated_function
        
        @self.app.route('/')
        def index():
            """主页面 - 显示登录界面或监控面板"""
            if self.auth_manager.is_authenticated():
                import time
                return render_template('index.html', timestamp=int(time.time()), cache_buster=int(time.time()))
            else:
                return render_template('login.html')
        
        @self.app.route('/api/login', methods=['POST'])
        def login():
            """管理员登录"""
            try:
                data = request.get_json()
                username = data.get('username', '')
                password = data.get('password', '')
                
                if self.auth_manager.login(username, password):
                    return jsonify({'success': True, 'message': '登录成功'})
                else:
                    return jsonify({'success': False, 'message': '用户名或密码错误'}), 401
            except Exception as e:
                logger.error(f"登录处理失败: {e}")
                return jsonify({'success': False, 'message': '登录处理失败'}), 500
        
        @self.app.route('/api/logout', methods=['POST'])
        def logout():
            """管理员登出"""
            self.auth_manager.logout()
            return jsonify({'success': True, 'message': '已登出'})
        
        @self.app.route('/api/auth/status')
        def auth_status():
            """检查认证状态"""
            return jsonify({'authenticated': self.auth_manager.is_authenticated()})
        
        @self.app.route('/api/stats')
        @require_auth
        def get_stats():
            """获取统计数据"""
            try:
                stats = self.data_provider.get_server_stats()
                return jsonify({'success': True, 'data': stats})
            except Exception as e:
                logger.error(f"获取统计数据失败: {e}")
                return jsonify({'success': False, 'message': '获取统计数据失败'}), 500
        
        @self.app.route('/api/servers')
        @require_auth
        def get_servers():
            """获取服务器列表"""
            try:
                servers = self.data_provider.get_servers_with_whitelist_info()
                return jsonify({'success': True, 'data': servers})
            except Exception as e:
                logger.error(f"获取服务器列表失败: {e}")
                return jsonify({'success': False, 'message': '获取服务器列表失败'}), 500
        
        @self.app.route('/api/whitelist')
        def get_whitelist():
            """获取白名单列表"""
            try:
                whitelist = self.data_provider.get_whitelist_data()
                return jsonify({'success': True, 'data': whitelist})
            except Exception as e:
                logger.error(f"获取白名单失败: {e}")
                return jsonify({'success': False, 'message': '获取白名单失败'}), 500

        @self.app.route('/api/config', methods=['GET'])
        @require_auth
        def get_config():
            """获取当前配置"""
            try:
                if config_manager is not None:
                    current_config = config_manager.reload_config()
                else:
                    current_config = SafeFileManager.read_json_with_lock(self.config_path, {})
                return jsonify({'success': True, 'data': current_config})
            except Exception as e:
                logger.error(f"获取配置失败: {e}")
                return jsonify({'success': False, 'message': '获取配置失败'}), 500

        @self.app.route('/api/config', methods=['POST'])
        @require_auth
        def save_config():
            """保存配置文件"""
            try:
                data = request.get_json()
                if not isinstance(data, dict):
                    return jsonify({'success': False, 'message': '配置数据格式错误，必须为JSON对象'}), 400

                if config_manager is not None:
                    config_manager.save_config(data)
                    self.config = config_manager.config
                else:
                    if not SafeFileManager.write_json_with_lock(self.config_path, data):
                        raise ValueError('配置文件保存失败')
                    self.config = data

                self.web_config = self.config.get('web', {})
                self.auth_manager.username = self.web_config.get('username', self.auth_manager.username)
                self.auth_manager.password = self.web_config.get('password', self.auth_manager.password)

                return jsonify({'success': True, 'message': '配置保存成功'})
            except ValueError as e:
                logger.error(f"保存配置校验失败: {e}")
                return jsonify({'success': False, 'message': str(e)}), 400
            except Exception as e:
                logger.error(f"保存配置失败: {e}")
                return jsonify({'success': False, 'message': f'保存配置失败: {e}'}), 500

        @self.app.route('/api/config/reload', methods=['POST'])
        @require_auth
        def reload_runtime():
            """重载运行中的配置（当前实现为可选重启副本容器）"""
            try:
                if not self.reload_container_name:
                    return jsonify({'success': False, 'message': '未配置副本容器重载目标'}), 400

                result = subprocess.run(
                    ['docker', 'restart', self.reload_container_name],
                    capture_output=True,
                    text=True,
                    timeout=60
                )
                if result.returncode != 0:
                    raise RuntimeError(result.stderr.strip() or result.stdout.strip() or 'docker restart 失败')

                return jsonify({'success': True, 'message': f'副本容器 {self.reload_container_name} 已重启'})
            except Exception as e:
                logger.error(f"重载运行配置失败: {e}")
                return jsonify({'success': False, 'message': f'重载运行配置失败: {e}'}), 500
        
        @self.app.route('/api/refresh', methods=['POST'])
        @require_auth
        def trigger_refresh():
            """触发状态刷新"""
            try:
                success = event_manager.trigger_refresh("web")
                if success:
                    return jsonify({'success': True, 'message': '刷新请求已发送'})
                else:
                    return jsonify({'success': False, 'message': '刷新请求队列已满'}), 503
            except Exception as e:
                logger.error(f"触发刷新失败: {e}")
                return jsonify({'success': False, 'message': '触发刷新失败'}), 500
        
        @self.app.route('/api/whitelist/add', methods=['POST'])
        @require_auth
        def add_to_whitelist():
            """添加IP到白名单"""
            try:
                data = request.get_json()
                ip = data.get('ip', '').strip()
                
                if not ip:
                    return jsonify({'success': False, 'message': 'IP地址不能为空'}), 400
                
                if self.monitor_module:
                    whitelist_manager = self.monitor_module.get_whitelist_manager()
                    success, message = whitelist_manager.add_ip(ip, session.get('username'))
                    return jsonify({'success': success, 'message': message})
                else:
                    return jsonify({'success': False, 'message': '监控模块不可用'}), 503
                    
            except Exception as e:
                logger.error(f"添加白名单失败: {e}")
                return jsonify({'success': False, 'message': '添加白名单失败'}), 500
        
        @self.app.route('/api/whitelist/remove', methods=['DELETE'])
        @require_auth
        def remove_from_whitelist():
            """从白名单删除IP"""
            try:
                data = request.get_json()
                ip = data.get('ip', '').strip()
                
                if not ip:
                    return jsonify({'success': False, 'message': 'IP地址不能为空'}), 400
                
                if self.monitor_module:
                    whitelist_manager = self.monitor_module.get_whitelist_manager()
                    success, message = whitelist_manager.remove_ip(ip, session.get('username'))
                    return jsonify({'success': success, 'message': message})
                else:
                    return jsonify({'success': False, 'message': '监控模块不可用'}), 503
                    
            except Exception as e:
                logger.error(f"删除白名单失败: {e}")
                return jsonify({'success': False, 'message': '删除白名单失败'}), 500
        
        @self.app.route('/api/whitelist/toggle', methods=['POST'])
        @require_auth
        def toggle_whitelist():
            """切换IP的白名单状态"""
            try:
                data = request.get_json()
                ip = data.get('ip', '').strip()
                
                if not ip:
                    return jsonify({'success': False, 'message': 'IP地址不能为空'}), 400
                
                if self.monitor_module:
                    whitelist_manager = self.monitor_module.get_whitelist_manager()
                    
                    # 检查当前状态并切换
                    if whitelist_manager.is_whitelisted(ip):
                        success, message = whitelist_manager.remove_ip(ip, session.get('username'))
                        action = "removed"
                    else:
                        success, message = whitelist_manager.add_ip(ip, session.get('username'))
                        action = "added"
                    
                    return jsonify({
                        'success': success, 
                        'message': message,
                        'action': action,
                        'is_whitelisted': whitelist_manager.is_whitelisted(ip)
                    })
                else:
                    return jsonify({'success': False, 'message': '监控模块不可用'}), 503
                    
            except Exception as e:
                logger.error(f"切换白名单状态失败: {e}")
                return jsonify({'success': False, 'message': '切换白名单状态失败'}), 500
        
        @self.app.route('/api/whitelist/clear', methods=['POST'])
        @require_auth
        def clear_whitelist():
            """清空白名单"""
            try:
                if self.monitor_module:
                    whitelist_manager = self.monitor_module.get_whitelist_manager()
                    success, message = whitelist_manager.clear_whitelist(session.get('username'))
                    return jsonify({'success': success, 'message': message})
                else:
                    return jsonify({'success': False, 'message': '监控模块不可用'}), 503
                    
            except Exception as e:
                logger.error(f"清空白名单失败: {e}")
                return jsonify({'success': False, 'message': '清空白名单失败'}), 500
        
        @self.app.errorhandler(404)
        def not_found(error):
            return jsonify({'success': False, 'message': '页面不存在'}), 404
        
        @self.app.errorhandler(500)
        def internal_error(error):
            return jsonify({'success': False, 'message': '服务器内部错误'}), 500
    
    def start(self, host='0.0.0.0', port=4949):
        """启动Web服务器"""
        if self.running:
            logger.warning("Web服务器已在运行")
            return
        
        def run_server():
            try:
                logger.info(f"Web服务器启动在 http://{host}:{port}")
                self.app.run(host=host, port=port, debug=False, use_reloader=False)
            except Exception as e:
                logger.error(f"Web服务器运行失败: {e}")
                event_manager.trigger_shutdown()
        
        self.running = True
        self.server_thread = threading.Thread(target=run_server, daemon=True)
        self.server_thread.start()
        logger.info("Web服务器模块已启动")
    
    def stop(self):
        """停止Web服务器"""
        self.running = False
        # Flask开发服务器没有优雅关闭的方法，在生产环境中应该使用WSGI服务器
        logger.info("Web服务器模块已停止")
    
    def is_running(self) -> bool:
        """检查Web服务器是否在运行"""
        return self.running
