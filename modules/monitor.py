#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
监控模块 - 负责数据收集、状态监控和自动控制操作
"""

import os
import json
import time
import threading
import requests
import paramiko
import queue
import random
from datetime import datetime, timezone, timedelta
from typing import Dict, List, Optional, Any
import logging
import socket
import re

from .shared import SafeFileManager, event_manager, LogManager
from .ssh_controller import SSHServiceController, SSH_AVAILABLE
from .qbittorrent_manager import create_qbittorrent_manager
from .telegram_bot import NotificationManager
from .proxy_manager import create_proxy_manager

# 设置模块日志
logger = LogManager.setup_module_logger('monitor')


class NetCupRestAPI:
    """Netcup REST API 客户端"""
    
    BASE_URL = "https://www.servercontrolpanel.de/scp-core/api/v1"
    AUTH_URL = "https://www.servercontrolpanel.de/realms/scp/protocol/openid-connect/token"
    
    def __init__(self, login_name: str, password: str, proxy_manager=None):
        self.login_name = login_name
        self.password = password
        self.access_token = None
        self.refresh_token = None
        self.token_expires_at = None
        self.session = requests.Session()
        
        # 配置代理
        if proxy_manager and proxy_manager.is_enabled():
            proxy_manager.configure_session(self.session)
            logger.debug(f"账户 {login_name} 已配置代理")
        
        self._authenticate()
    
    def _authenticate(self):
        """使用OAuth 2.0 Password Grant Type进行认证"""
        headers = {
            "Content-Type": "application/x-www-form-urlencoded"
        }
        data = {
            "grant_type": "password",
            "client_id": "scp",
            "username": self.login_name,
            "password": self.password,
            "scope": "openid offline_access"
        }
        
        try:
            response = self.session.post(self.AUTH_URL, headers=headers, data=data)
            response.raise_for_status()
            
            token_data = response.json()
            self.access_token = token_data['access_token']
            self.refresh_token = token_data.get('refresh_token')
            self.token_expires_at = datetime.now(timezone.utc) + timedelta(seconds=token_data['expires_in'])
            logger.debug(f"账户 {self.login_name} 认证成功")
        except requests.exceptions.RequestException as e:
            logger.error(f"账户 {self.login_name} 认证失败: {e}")
            if hasattr(e, 'response') and e.response is not None:
                logger.error(f"响应内容: {e.response.text}")
            raise Exception(f"认证失败: {e}")
    
    def _refresh_token_if_needed(self):
        """刷新访问令牌"""
        if not self.refresh_token:
            logger.warning(f"账户 {self.login_name} 没有刷新令牌，尝试重新认证")
            self._authenticate()
            return
        
        headers = {
            "Content-Type": "application/x-www-form-urlencoded"
        }
        data = {
            "grant_type": "refresh_token",
            "client_id": "scp",
            "refresh_token": self.refresh_token
        }
        
        try:
            response = self.session.post(self.AUTH_URL, headers=headers, data=data)
            response.raise_for_status()
            
            token_data = response.json()
            self.access_token = token_data['access_token']
            self.refresh_token = token_data.get('refresh_token', self.refresh_token)
            self.token_expires_at = datetime.now(timezone.utc) + timedelta(seconds=token_data['expires_in'])
            logger.debug(f"账户 {self.login_name} 令牌刷新成功")
        except requests.exceptions.RequestException as e:
            logger.error(f"账户 {self.login_name} 刷新令牌失败: {e}，尝试重新认证")
            self._authenticate()
    
    def _ensure_authenticated(self):
        """确保在每次API调用前都有有效的访问令牌"""
        if not self.access_token or (self.token_expires_at and datetime.now(timezone.utc) >= self.token_expires_at - timedelta(minutes=1)):
            logger.debug(f"账户 {self.login_name} 访问令牌即将过期或不存在，尝试刷新...")
            self._refresh_token_if_needed()
    
    def _make_request(self, method: str, endpoint: str, **kwargs) -> Optional[dict]:
        """封装API请求"""
        self._ensure_authenticated()
        
        headers = kwargs.pop('headers', {})
        headers['Authorization'] = f"Bearer {self.access_token}"
        headers['Accept'] = 'application/hal+json'
        
        if method.upper() == 'PATCH' and 'json' in kwargs:
            headers['Content-Type'] = 'application/merge-patch+json'
        
        url = f"{self.BASE_URL}{endpoint}"
        
        try:
            response = self.session.request(method, url, headers=headers, **kwargs)
            response.raise_for_status()
            return response.json()
        except requests.exceptions.HTTPError as e:
            logger.error(f"HTTP错误 {e.response.status_code} for {url}: {e.response.text}")
            return None
        except requests.exceptions.RequestException as e:
            logger.error(f"请求错误 for {url}: {e}")
            return None
    
    def get_servers(self) -> Optional[List[dict]]:
        """获取所有服务器列表"""
        return self._make_request("GET", "/servers")
    
    def get_server_details(self, server_id: int) -> Optional[dict]:
        """获取单个服务器的详细信息，包括实时信息"""
        params = {'loadServerLiveInfo': 'true'}
        return self._make_request("GET", f"/servers/{server_id}", params=params)


class WhitelistManager:
    """白名单管理器 - 负责管理IP白名单"""
    
    def __init__(self):
        self.whitelist_file = "data/whitelist.json"
        self.whitelist = self.load_whitelist()
        self.last_mtime = SafeFileManager.get_file_mtime(self.whitelist_file)
        
    def load_whitelist(self) -> set:
        """加载白名单，返回 IP 地址集合"""
        data = SafeFileManager.read_json_with_lock(self.whitelist_file, {})
        whitelist_ips = set(data.get('whitelist', []))
        logger.info(f"加载白名单成功，包含 {len(whitelist_ips)} 个IP")
        return whitelist_ips
    
    def save_whitelist(self, operation_type: str = None, ip: str = None, user_id: str = None) -> bool:
        """保存白名单到文件"""
        metadata = {
            "last_modified": datetime.now().isoformat(),
            "version": "1.0",
            "total_ips": len(self.whitelist)
        }
        
        if operation_type:
            metadata["last_operation"] = {
                "type": operation_type,
                "ip": ip,
                "user_id": user_id,
                "timestamp": datetime.now().isoformat()
            }
        
        data = {
            "whitelist": sorted(list(self.whitelist)),
            "metadata": metadata
        }
        
        success = SafeFileManager.write_json_with_lock(self.whitelist_file, data)
        if success:
            self.last_mtime = SafeFileManager.get_file_mtime(self.whitelist_file)
            # 通知其他模块白名单已变化
            event_manager.notify_whitelist_change()
            logger.info(f"保存白名单成功，包含 {len(self.whitelist)} 个IP")
        return success
    
    def check_and_reload_if_changed(self):
        """检查文件是否被外部修改，如果是则重新加载"""
        current_mtime = SafeFileManager.get_file_mtime(self.whitelist_file)
        if current_mtime > self.last_mtime:
            logger.info("检测到白名单文件被外部修改，重新加载")
            self.whitelist = self.load_whitelist()
            self.last_mtime = current_mtime
    
    def validate_ip(self, ip_address: str) -> bool:
        """验证IP地址格式"""
        try:
            socket.inet_aton(ip_address)
            return True
        except socket.error:
            return False
    
    def add_ip(self, ip_address: str, user_id: str = None) -> tuple:
        """添加 IP 到白名单，返回 (成功状态, 消息)"""
        if not self.validate_ip(ip_address):
            return False, f"❌ 无效的 IP 地址: {ip_address}"
        
        if ip_address in self.whitelist:
            return False, f"⚠️ IP {ip_address} 已在白名单中"
        
        self.whitelist.add(ip_address)
        if self.save_whitelist("add", ip_address, user_id):
            logger.info(f"白名单管理: 添加IP {ip_address} 到白名单")
            return True, f"✅ 已将 IP {ip_address} 添加到白名单"
        else:
            self.whitelist.remove(ip_address)  # 回滚
            return False, f"❌ 保存白名单失败"
    
    def remove_ip(self, ip_address: str, user_id: str = None) -> tuple:
        """从白名单移除 IP，返回 (成功状态, 消息)"""
        if ip_address not in self.whitelist:
            return False, f"⚠️ IP {ip_address} 不在白名单中"
        
        self.whitelist.remove(ip_address)
        if self.save_whitelist("remove", ip_address, user_id):
            logger.info(f"白名单管理: 从白名单移除IP {ip_address}")
            return True, f"✅ 已将 IP {ip_address} 从白名单移除"
        else:
            self.whitelist.add(ip_address)  # 回滚
            return False, f"❌ 保存白名单失败"
    
    def clear_whitelist(self, user_id: str = None) -> tuple:
        """清空白名单，返回 (成功状态, 消息)"""
        if not self.whitelist:
            return False, "⚠️ 白名单已经为空"
        
        removed_count = len(self.whitelist)
        backup_whitelist = self.whitelist.copy()
        self.whitelist.clear()
        
        if self.save_whitelist("clear", None, user_id):
            logger.info(f"白名单管理: 清空白名单，移除了 {removed_count} 个IP")
            return True, f"✅ 白名单已清空 (移除了 {removed_count} 个IP)"
        else:
            self.whitelist = backup_whitelist  # 回滚
            return False, f"❌ 保存白名单失败"
    
    def is_whitelisted(self, ip_address: str) -> bool:
        """检查 IP 是否在白名单中"""
        return ip_address in self.whitelist
    
    def list_whitelist(self) -> list:
        """获取白名单列表"""
        return sorted(list(self.whitelist))
    
    def get_server_ips(self, server_info: dict) -> list:
        """提取服务器的所有 IP 地址"""
        ips = []
        
        # 从 ipv4_addresses 字段获取
        if 'ipv4_addresses' in server_info:
            for addr_info in server_info['ipv4_addresses']:
                if isinstance(addr_info, dict) and 'ip' in addr_info:
                    ips.append(addr_info['ip'])
                elif isinstance(addr_info, str):
                    ips.append(addr_info)
        
        return ips
    
    def is_server_whitelisted(self, server_info: dict) -> bool:
        """检查服务器是否在白名单中（任一IP在白名单即算）"""
        server_ips = self.get_server_ips(server_info)
        return any(self.is_whitelisted(ip) for ip in server_ips)
    
    def find_server_by_ip(self, ip_address: str, servers_info: dict) -> dict:
        """根据IP地址查找对应的服务器信息"""
        for server_name, server_info in servers_info.items():
            server_ips = self.get_server_ips(server_info)
            if ip_address in server_ips:
                return server_info
        return None


class SSHController:
    """SSH控制器 - 负责通过SSH执行服务控制命令"""
    
    def __init__(self, host: str, port: int, username: str, password: str):
        self.host = host
        self.port = port
        self.username = username
        self.password = password
    
    def _execute_command(self, command: str) -> dict:
        """执行SSH命令"""
        try:
            ssh = paramiko.SSHClient()
            ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
            ssh.connect(self.host, port=self.port, username=self.username, password=self.password, timeout=10)
            
            stdin, stdout, stderr = ssh.exec_command(command)
            exit_code = stdout.channel.recv_exit_status()
            output = stdout.read().decode('utf-8').strip()
            error = stderr.read().decode('utf-8').strip()
            
            ssh.close()
            
            return {
                'success': exit_code == 0,
                'exit_code': exit_code,
                'output': output,
                'error': error
            }
        except Exception as e:
            logger.error(f"SSH连接失败 {self.host}:{self.port} - {e}")
            return {
                'success': False,
                'exit_code': -1,
                'output': '',
                'error': str(e)
            }
    
    def stop_systemd_service(self, service_name: str) -> dict:
        """停止systemd服务"""
        command = f"sudo systemctl stop {service_name}"
        return self._execute_command(command)
    
    def start_systemd_service(self, service_name: str) -> dict:
        """启动systemd服务"""
        command = f"sudo systemctl start {service_name}"
        return self._execute_command(command)
    
    def stop_docker_container(self, container_name: str) -> dict:
        """停止Docker容器"""
        command = f"docker stop {container_name}"
        return self._execute_command(command)
    
    def start_docker_container(self, container_name: str) -> dict:
        """启动Docker容器"""
        command = f"docker start {container_name}"
        return self._execute_command(command)
    
    def get_service_status(self, control_type: str, target: str) -> dict:
        """获取服务状态"""
        if control_type == "systemd":
            command = f"systemctl is-active {target}"
        elif control_type == "docker":
            command = f"docker ps --filter name={target} --format '{{{{.Status}}}}'"
        else:
            return {'success': False, 'status': 'unknown'}
        
        result = self._execute_command(command)
        
        if control_type == "systemd":
            if result['success'] and result['output'] == 'active':
                return {'success': True, 'status': 'running'}
            else:
                return {'success': True, 'status': 'stopped'}
        elif control_type == "docker":
            if result['success'] and 'Up' in result['output']:
                return {'success': True, 'status': 'running'}
            else:
                return {'success': True, 'status': 'stopped'}


class SSHConnectionManager:
    """SSH连接管理器 - 处理大规模并发SSH连接，增强稳定性和错误隔离"""
    
    def __init__(self, max_concurrent_connections=20):
        self.max_concurrent_connections = max_concurrent_connections
        self.connection_semaphore = threading.Semaphore(max_concurrent_connections)
        self.connection_queue = queue.Queue()
        self.active_connections = {}
        self.connection_lock = threading.Lock()
        self.failed_connections = {}  # 记录失败的连接
        self.connection_stats = {
            'total_attempts': 0,
            'successful_connections': 0,
            'failed_connections': 0,
            'banner_errors': 0,
            'timeout_errors': 0
        }
        
    def execute_ssh_operation(self, ip: str, ssh_config_info: dict, operation_func, *args, **kwargs):
        """
        执行SSH操作，带连接管理和重试机制，增强错误处理
        
        Args:
            ip: 服务器IP
            ssh_config_info: SSH配置信息
            operation_func: 要执行的操作函数
            *args, **kwargs: 传递给操作函数的参数
            
        Returns:
            操作结果，失败时返回None
        """
        operation_start_time = time.time()
        
        # 记录统计信息
        with self.connection_lock:
            self.connection_stats['total_attempts'] += 1
        
        # 检查是否为频繁失败的IP，增加延迟
        failure_count = self.failed_connections.get(ip, 0)
        if failure_count > 0:
            base_delay = min(failure_count * 2, 10)  # 最多延迟10秒
            delay = random.uniform(base_delay, base_delay + 2.0)
            logger.debug(f"IP {ip} 之前失败 {failure_count} 次，延迟 {delay:.1f}秒后连接")
            time.sleep(delay)
        else:
            # 正常随机延迟，避免同时连接
            delay = random.uniform(0.5, 3.0)
            time.sleep(delay)
        
        # 获取连接信号量（带超时）
        acquired = self.connection_semaphore.acquire(timeout=30)
        if not acquired:
            logger.error(f"获取SSH连接信号量超时 ({ip})，可能存在连接泄漏")
            return None
            
        controller = None
        try:
            # 创建SSH控制器
            controller = SSHServiceController(
                ssh_config=ssh_config_info['ssh_config'],
                control_type=ssh_config_info['control_type'],
                control_target=ssh_config_info['control_target']
            )
            
            # 记录活跃连接
            with self.connection_lock:
                self.active_connections[ip] = {
                    'controller': controller,
                    'start_time': operation_start_time,
                    'operation': operation_func.__name__ if hasattr(operation_func, '__name__') else 'unknown'
                }
            
            # 连接SSH（增强重试机制，特别处理banner错误）
            connection_success = self._connect_with_enhanced_retry(controller, ip)
            
            if not connection_success:
                # 记录失败
                with self.connection_lock:
                    self.failed_connections[ip] = self.failed_connections.get(ip, 0) + 1
                    self.connection_stats['failed_connections'] += 1
                logger.warning(f"无法连接到服务器 {ip}，已达到最大重试次数")
                return None
            
            # 连接成功，重置失败计数
            with self.connection_lock:
                if ip in self.failed_connections:
                    del self.failed_connections[ip]
                self.connection_stats['successful_connections'] += 1
            
            # 执行操作（带超时保护）
            operation_timeout = 60  # 60秒超时
            result = self._execute_with_timeout(operation_func, controller, operation_timeout, *args, **kwargs)
            
            return result
                
        except Exception as e:
            logger.error(f"SSH操作执行异常 ({ip}): {e}")
            with self.connection_lock:
                self.failed_connections[ip] = self.failed_connections.get(ip, 0) + 1
                self.connection_stats['failed_connections'] += 1
            return None
        finally:
            # 清理连接
            try:
                if controller:
                    controller.close()
                with self.connection_lock:
                    self.active_connections.pop(ip, None)
            except Exception as e:
                logger.debug(f"清理SSH连接异常 ({ip}): {e}")
            finally:
                # 确保释放信号量
                self.connection_semaphore.release()
    
    def _connect_with_enhanced_retry(self, controller, ip):
        """增强的SSH连接重试机制，特别处理banner读取错误"""
        max_retries = 6  # 增加重试次数
        base_retry_delay = 2
        
        for attempt in range(max_retries):
            try:
                # 尝试连接
                if controller.connect(max_retries=1, retry_delay=1):
                    return True
                    
            except Exception as e:
                error_msg = str(e).lower()
                
                # 特别处理banner读取错误
                if 'banner' in error_msg or 'protocol' in error_msg:
                    with self.connection_lock:
                        self.connection_stats['banner_errors'] += 1
                    logger.debug(f"SSH banner错误 ({ip}): {e}")
                    
                    # banner错误需要更长的等待时间
                    if attempt < max_retries - 1:
                        wait_time = base_retry_delay * (2 ** attempt) + random.uniform(2, 5)
                        logger.debug(f"Banner错误，{wait_time:.1f}秒后重试 ({ip}) (尝试 {attempt + 1}/{max_retries})")
                        time.sleep(wait_time)
                        continue
                        
                # 处理超时错误
                elif 'timeout' in error_msg or 'timed out' in error_msg:
                    with self.connection_lock:
                        self.connection_stats['timeout_errors'] += 1
                    logger.debug(f"SSH超时错误 ({ip}): {e}")
                    
                else:
                    logger.debug(f"SSH连接错误 ({ip}): {e}")
            
            # 普通重试逻辑
            if attempt < max_retries - 1:
                wait_time = base_retry_delay * (1.5 ** attempt) + random.uniform(1, 3)
                logger.debug(f"SSH连接到 {ip} 失败，{wait_time:.1f}秒后重试 (尝试 {attempt + 1}/{max_retries})")
                time.sleep(wait_time)
        
        return False
    
    def _execute_with_timeout(self, operation_func, controller, timeout, *args, **kwargs):
        """带超时的操作执行（使用线程安全的方式）"""
        import threading
        
        result_container = {'result': None, 'exception': None, 'completed': False}
        
        def target():
            try:
                result_container['result'] = operation_func(controller, *args, **kwargs)
                result_container['completed'] = True
            except Exception as e:
                result_container['exception'] = e
                result_container['completed'] = True
        
        # 创建并启动线程
        thread = threading.Thread(target=target)
        thread.daemon = True
        thread.start()
        
        # 等待完成或超时
        thread.join(timeout)
        
        if thread.is_alive():
            # 超时了，线程仍在运行
            logger.error(f"SSH操作超时 ({timeout}秒)，线程仍在运行")
            return None
        
        if result_container['exception']:
            logger.error(f"SSH操作异常: {result_container['exception']}")
            return None
        
        if result_container['completed']:
            return result_container['result']
        
        return None
    
    def get_connection_stats(self):
        """获取连接统计信息"""
        with self.connection_lock:
            stats = self.connection_stats.copy()
            stats['active_connections'] = len(self.active_connections)
            stats['failed_ips'] = len(self.failed_connections)
            return stats
    
    def cleanup_failed_connections(self):
        """清理失败连接记录（定期调用）"""
        with self.connection_lock:
            # 清理失败次数过多的记录，给它们重新机会
            to_remove = []
            for ip, count in self.failed_connections.items():
                if count > 10:  # 失败超过10次的IP，重置计数
                    to_remove.append(ip)
            
            for ip in to_remove:
                del self.failed_connections[ip]
                logger.info(f"重置IP {ip} 的失败计数")
    
    def force_cleanup_active_connections(self):
        """强制清理所有活跃连接（紧急情况使用）"""
        with self.connection_lock:
            for ip, conn_info in list(self.active_connections.items()):
                try:
                    controller = conn_info['controller']
                    controller.close()
                    logger.warning(f"强制关闭活跃SSH连接: {ip}")
                except Exception as e:
                    logger.debug(f"强制关闭连接异常 ({ip}): {e}")
            
            self.active_connections.clear()


class StatusManager:
    """状态管理器，负责状态持久化和变化检测"""
    
    def __init__(self, status_file: str = 'data/last_status.json'):
        self.status_file = status_file
        self.previous_status = self.load_status_from_file()
        self.current_status = {}
        self.is_first_run = len(self.previous_status) == 0
    
    def load_status_from_file(self) -> dict:
        """从文件加载上次的状态"""
        return SafeFileManager.read_json_with_lock(self.status_file, {})
    
    def save_status_to_file(self, status: dict):
        """保存状态到文件"""
        SafeFileManager.write_json_with_lock(self.status_file, status)
    
    def update_status(self, new_status: dict):
        """更新当前状态"""
        if self.current_status:
            self.previous_status = self.current_status.copy()
        
        # 保留已有的限速时间数据
        merged_status = self._merge_throttle_history(new_status, self.current_status)
        self.current_status = merged_status
        self.save_status_to_file(merged_status)
    
    def _merge_throttle_history(self, new_status: dict, old_status: dict) -> dict:
        """合并限速历史数据，保留已有的时间信息"""
        if not old_status:
            return new_status
        
        merged = new_status.copy()
        
        for server_name, new_info in new_status.items():
            old_info = old_status.get(server_name, {})
            
            # 保留限速时间相关的字段
            throttle_fields = ['throttle_start_time', 'throttle_end_time', 'throttle_duration']
            for field in throttle_fields:
                if field in old_info:
                    merged[server_name][field] = old_info[field]
        
        return merged
    
    def _initialize_throttle_history(self, server_name: str, current_info: dict):
        """初始化服务器的限速历史记录（首次运行时）"""
        import datetime as dt
        current_time = dt.datetime.now().isoformat()
        
        current_throttled = current_info.get('traffic_throttled', False)
        
        # 检查是否已有有效的限速时间数据
        has_valid_data = self._has_valid_throttle_data(current_info)
        
        if not has_valid_data:
            # 没有有效数据时才初始化
            if current_throttled:
                # 首次运行时服务器处于限速状态，写入限速开始时间
                current_info['throttle_start_time'] = current_time
                current_info['throttle_end_time'] = None
                current_info['throttle_duration'] = None
                logger.info(f"服务器 {server_name} 首次运行时处于限速状态，记录限速开始时间")
            else:
                # 首次运行时服务器处于正常状态，写入限速结束时间
                current_info['throttle_start_time'] = None
                current_info['throttle_end_time'] = current_time
                current_info['throttle_duration'] = None
                logger.info(f"服务器 {server_name} 首次运行时处于正常状态，记录解除限速时间")
        else:
            # 有有效数据时，不写入新数据，等待状态变化
            logger.info(f"服务器 {server_name} 已有有效限速数据，等待状态变化时更新")
    
    def _has_valid_throttle_data(self, server_info: dict) -> bool:
        """检查是否有有效的限速时间数据"""
        start_time = server_info.get('throttle_start_time')
        end_time = server_info.get('throttle_end_time')
        
        # 如果有任何一个有效的时间数据，就认为有数据
        has_start = start_time is not None and (start_time == '' or self._is_valid_datetime_string(start_time))
        has_end = end_time is not None and (end_time == '' or self._is_valid_datetime_string(end_time))
        
        return has_start or has_end
    
    def _is_valid_datetime_string(self, datetime_str: str) -> bool:
        """验证日期时间字符串是否有效"""
        if not datetime_str or datetime_str == '':
            return False
        try:
            import datetime as dt
            dt.datetime.fromisoformat(datetime_str)
            return True
        except (ValueError, TypeError):
            return False
    
    def detect_changes(self, new_status: dict = None) -> dict:
        """检测状态变化"""
        changes = {
            'newly_throttled': [],
            'newly_normal': [],
            'newly_offline': [],
            'newly_online': []
        }
        
        # 使用传入的新状态数据，如果没有则使用当前状态
        status_to_check = new_status if new_status is not None else self.current_status
        
        for server_name, current_info in status_to_check.items():
            previous_info = self.previous_status.get(server_name, {})
            
            # 确保我们修改的是self.current_status中的数据
            if new_status is not None:
                # 如果传入了新状态，需要先将其合并到current_status中
                if server_name not in self.current_status:
                    self.current_status[server_name] = {}
                self.current_status[server_name].update(current_info)
                current_info = self.current_status[server_name]
            
            # 如果是首次运行（没有历史记录），初始化限速历史
            if not previous_info and self.is_first_run:
                self._initialize_throttle_history(server_name, current_info)
            
            current_throttled = current_info.get('traffic_throttled', False)
            previous_throttled = previous_info.get('traffic_throttled', False)
            
            current_status = current_info.get('server_status', 'UNKNOWN')
            previous_status = previous_info.get('server_status', 'UNKNOWN')
            
            # 检测限速状态变化
            import datetime as dt
            current_time = dt.datetime.now().isoformat()
            
            if current_throttled and not previous_throttled:
                # 新被限速，记录限速开始时间
                current_info['throttle_start_time'] = current_time
                current_info['throttle_end_time'] = None  # 清空解除限速时间
                # 保持之前的限速时长记录（如果有的话）
                if previous_info and 'throttle_duration' in previous_info:
                    current_info['throttle_duration'] = previous_info['throttle_duration']
                changes['newly_throttled'].append((server_name, current_info))
                
            elif not current_throttled and previous_throttled:
                # 限速恢复，记录解除限速时间并计算时长
                current_info['throttle_end_time'] = current_time
                
                # 保持之前的限速开始时间
                if previous_info and 'throttle_start_time' in previous_info and previous_info['throttle_start_time'] is not None:
                    current_info['throttle_start_time'] = previous_info['throttle_start_time']
                    
                    # 计算限速时长
                    try:
                        # 验证时间数据的有效性
                        if not self._is_valid_datetime_string(previous_info['throttle_start_time']):
                            raise ValueError(f"无效的限速开始时间: {previous_info['throttle_start_time']}")
                        
                        start_dt = dt.datetime.fromisoformat(previous_info['throttle_start_time'])
                        end_dt = dt.datetime.fromisoformat(current_time)
                        
                        # 只有当解除时间大于限速时间时才更新时长
                        if end_dt > start_dt:
                            duration_seconds = int((end_dt - start_dt).total_seconds())
                            current_info['throttle_duration'] = duration_seconds
                            logger.info(f"服务器 {server_name} 限速时长计算: {duration_seconds}秒 (从 {start_dt.strftime('%Y-%m-%d %H:%M:%S')} 到 {end_dt.strftime('%Y-%m-%d %H:%M:%S')})")
                        else:
                            logger.warning(f"服务器 {server_name} 解除时间({end_dt})不晚于限速时间({start_dt})，保持之前的时长记录")
                            # 保持之前的时长记录
                            if previous_info and 'throttle_duration' in previous_info:
                                current_info['throttle_duration'] = previous_info['throttle_duration']
                    except Exception as e:
                        logger.warning(f"服务器 {server_name} 计算限速时长失败: {e}")
                        # 保持之前的时长记录
                        if previous_info and 'throttle_duration' in previous_info:
                            current_info['throttle_duration'] = previous_info['throttle_duration']
                else:
                    # 没有有效的开始时间，保持之前的记录或设置为None
                    if previous_info and 'throttle_start_time' in previous_info:
                        current_info['throttle_start_time'] = previous_info['throttle_start_time']
                    else:
                        current_info['throttle_start_time'] = None
                    logger.warning(f"服务器 {server_name} 恢复正常但没有有效的限速开始时间记录")
                    
                changes['newly_normal'].append((server_name, current_info))
                
            elif current_throttled and previous_throttled:
                # 持续限速状态，保持所有时间记录
                if previous_info:
                    current_info['throttle_start_time'] = previous_info.get('throttle_start_time')
                    current_info['throttle_end_time'] = previous_info.get('throttle_end_time')
                    current_info['throttle_duration'] = previous_info.get('throttle_duration')
                    
            elif not current_throttled and not previous_throttled:
                # 持续正常状态，保持所有时间记录
                if previous_info:
                    current_info['throttle_start_time'] = previous_info.get('throttle_start_time')
                    current_info['throttle_end_time'] = previous_info.get('throttle_end_time')
                    current_info['throttle_duration'] = previous_info.get('throttle_duration')
            
            # 检测服务器状态变化
            if current_status == 'RUNNING' and previous_status != 'RUNNING':
                changes['newly_online'].append((server_name, current_info))
            elif current_status != 'RUNNING' and previous_status == 'RUNNING':
                changes['newly_offline'].append((server_name, current_info))
        
        return changes
    
    def has_changes(self, changes: dict) -> bool:
        """检查是否有状态变化"""
        return any(changes.values())


class DataCollector:
    """数据收集器 - 负责从API收集服务器数据"""
    
    def __init__(self, accounts_config: list, status_manager=None, proxy_manager=None):
        self.accounts_config = accounts_config
        self.status_manager = status_manager
        self.proxy_manager = proxy_manager
        self.api_clients = {}
        self._initialize_api_clients()
    
    def _initialize_api_clients(self):
        """初始化API客户端"""
        for account in self.accounts_config:
            account_name = account.get('name', 'Unknown')
            try:
                api_credentials = account.get('api_credentials', {})
                login_name = api_credentials.get('loginname')
                password = api_credentials.get('password')
                
                if not login_name or not password:
                    logger.error(f"账户 {account_name} 缺少API凭据")
                    continue
                
                client = NetCupRestAPI(login_name, password, self.proxy_manager)
                self.api_clients[account_name] = client
                logger.info(f"账户 {account_name} API客户端初始化成功")
            except Exception as e:
                logger.error(f"初始化账户 {account_name} 的API客户端失败: {e}")
    
    def collect_all_servers(self) -> dict:
        """收集所有服务器状态"""
        all_servers = {}
        
        for account_name, client in self.api_clients.items():
            try:
                servers = self.get_servers_from_account(account_name, client)
                all_servers.update(servers)
            except Exception as e:
                logger.error(f"收集账户 {account_name} 的服务器数据失败: {e}")
        
        return all_servers
    
    def get_servers_from_account(self, account_name: str, client: NetCupRestAPI) -> dict:
        """从单个账户获取服务器信息"""
        servers = {}
        
        try:
            servers_list = client.get_servers()
            if not servers_list:
                logger.warning(f"账户 {account_name} 未返回服务器列表")
                return servers
            
            for server_basic in servers_list:
                server_id = server_basic.get('id')
                server_name = server_basic.get('name', f'server_{server_id}')
                
                # 获取详细信息
                server_details = client.get_server_details(server_id)
                if not server_details:
                    logger.warning(f"无法获取服务器 {server_name} 的详细信息")
                    continue
                
                # 处理服务器信息
                server_info = self._process_server_info(server_details, account_name)
                servers[server_name] = server_info
                
        except Exception as e:
            logger.error(f"处理账户 {account_name} 的服务器数据时出错: {e}")
        
        return servers
    
    def _process_server_info(self, server_details: dict, account_name: str) -> dict:
        """处理服务器信息"""
        server_info = {
            'server_id': server_details.get('id'),
            'name': server_details.get('name'),
            'account': account_name,
            'ipv4_addresses': [],  # 将从interfaces中提取
            'traffic_throttled': False,
            'server_status': 'ONLINE',  # 默认在线，因为能获取到API数据
            'last_updated': datetime.now().isoformat()
        }
        
        # 保持之前的服务状态，避免状态重置导致的显示问题
        default_service_running = None  # 使用None表示未知
        default_service_status = 'UNKNOWN'
        
        # 如果有StatusManager，尝试获取之前的状态
        if self.status_manager and hasattr(self.status_manager, 'current_status'):
            previous_status = self.status_manager.current_status.get(server_info['name'], {})
            if 'service_running' in previous_status:
                default_service_running = previous_status['service_running']
                default_service_status = previous_status.get('service_status', 'UNKNOWN')
                logger.debug(f"服务器 {server_info['name']} 保持之前的服务状态: {default_service_running}")
        
        server_info['service_running'] = default_service_running
        server_info['service_status'] = default_service_status
        
        # 调试：记录API返回的原始数据结构
        logger.debug(f"服务器 {server_details.get('name')} API原始数据键: {list(server_details.keys())}")
        
        # 处理流量信息 - 按照原始项目的逻辑从serverLiveInfo获取
        live_info = server_details.get('serverLiveInfo', {})
        interfaces = live_info.get('interfaces', [])
        
        logger.debug(f"服务器 {server_details.get('name')} 有 {len(interfaces)} 个网络接口")
        
        # 提取IP地址 - 按照原始项目逻辑从interfaces获取
        ipv4_addresses = []
        for interface in interfaces:
            ipv4s = interface.get('ipv4Addresses', [])
            ipv4_addresses.extend(ipv4s)
        server_info['ipv4_addresses'] = ipv4_addresses
        
        # 提取服务器状态信息 - 按照原始项目逻辑
        server_status = live_info.get('state', 'unknown')  # RUNNING/SHUTOFF/unknown
        server_info['server_status'] = server_status
        
        # 调试：记录服务器状态信息
        logger.info(f"服务器 {server_details.get('name')} 状态信息: state={server_status}, live_info_keys={list(live_info.keys())}")
        if 'state' not in live_info:
            logger.warning(f"服务器 {server_details.get('name')} 的 live_info 中没有 'state' 字段！")
        
        # 处理运行时间 - 按照原始项目逻辑从live_info获取
        uptime = live_info.get('uptime', '-')
        
        # 尝试从 uptimeInSeconds 字段获取运行时间
        if uptime == '-' and 'uptimeInSeconds' in live_info:
                uptime_seconds = live_info.get('uptimeInSeconds', 0)
                # 转换为可读格式
                days = uptime_seconds // 86400  # 86400秒 = 24小时
                hours = (uptime_seconds % 86400) // 3600
                minutes = (uptime_seconds % 3600) // 60
                
                if days > 0:
                    uptime = f"{days}天{hours}时{minutes}分"
                else:
                    uptime = f"{hours}小时{minutes}分钟"
                logger.debug(f"服务器 {server_details.get('name')} 运行时间: {uptime}")
        elif uptime != '-':
            logger.debug(f"服务器 {server_details.get('name')} 运行时间: {uptime}")
        else:
            # 只有在两个字段都没有时才记录调试信息
            logger.debug(f"服务器 {server_details.get('name')} 无法获取运行时间信息")
            uptime = "未知"
        
        server_info['uptime'] = uptime
        
        if interfaces:
            main_interface = interfaces[0]
            
            # 从接口获取流量数据
            monthly_rx_mib = main_interface.get('rxMonthlyInMiB', 0)
            monthly_tx_mib = main_interface.get('txMonthlyInMiB', 0)
            interface_speed_mbits = main_interface.get('speedInMBits', 0)
            traffic_throttled = main_interface.get('trafficThrottled', False)
            
            # 调试：记录原始API数据
            logger.info(f"服务器 {server_details.get('name')} API原始数据: rxMonthlyInMiB={monthly_rx_mib}, "
                       f"txMonthlyInMiB={monthly_tx_mib}, speedInMBits={interface_speed_mbits}, "
                       f"trafficThrottled={traffic_throttled}")
            
            # 格式化月度流量为GiB
            server_info['monthly_stats'] = {
                'rx_gib': monthly_rx_mib / 1024,
                'tx_gib': monthly_tx_mib / 1024,
                'total_gib': (monthly_rx_mib + monthly_tx_mib) / 1024,
                'speed_mbits': interface_speed_mbits,
                'source': 'server_api'
            }
            
            # 设置限速状态
            server_info['traffic_throttled'] = traffic_throttled
            
            logger.info(f"服务器 {server_details.get('name')} 流量统计: RX={monthly_rx_mib}MiB, "
                       f"TX={monthly_tx_mib}MiB, 总计={server_info['monthly_stats']['total_gib']:.2f}GiB, "
                       f"速度={interface_speed_mbits}Mbps, 限速={traffic_throttled}")
        else:
            logger.warning(f"服务器 {server_details.get('name')} 没有网络接口数据！这可能导致流量统计为空")
            # 设置默认的空流量统计
            server_info['monthly_stats'] = {
                'rx_gib': 0,
                'tx_gib': 0,
                'total_gib': 0,
                'speed_mbits': 0,
                'source': 'server_api'
            }
        
        # 添加SSH和qBittorrent配置信息
        self._add_ssh_config_to_server_info(server_info)
        
        return server_info
    
    def _add_ssh_config_to_server_info(self, server_info: dict):
        """将SSH和qBittorrent配置添加到server_info中"""
        try:
            # 获取服务器IP地址
            server_ips = server_info.get('ipv4_addresses', [])
            if not server_ips:
                logger.debug(f"服务器 {server_info.get('name')} 没有IP地址，无法添加SSH配置")
                return
            
            # 查找匹配的SSH配置
            for account_config in self.accounts_config:
                for server_config in account_config.get('servers', []):
                    server_ip = server_config.get('ip')
                    if server_ip in server_ips:
                        # 添加SSH配置
                        ssh_fields = ['ssh_port', 'ssh_username', 'ssh_password', 'control_type', 'control_target', 'path_mapping']
                        for field in ssh_fields:
                            if field in server_config:
                                server_info[field] = server_config[field]
                        
                        # 添加qBittorrent配置
                        qb_fields = ['qb_url', 'qb_username', 'qb_password', 'excluded_categories']
                        for field in qb_fields:
                            if field in server_config:
                                server_info[field] = server_config[field]
                        
                        logger.debug(f"服务器 {server_info.get('name')} 已添加SSH和qB配置")
                        return
            
            logger.debug(f"服务器 {server_info.get('name')} 未找到匹配的SSH配置")
            
        except Exception as e:
            logger.error(f"添加SSH配置到服务器 {server_info.get('name')} 时出错: {e}")
    
    def _format_uptime(self, uptime_seconds: int) -> str:
        """格式化运行时间"""
        days = uptime_seconds // 86400
        hours = (uptime_seconds % 86400) // 3600
        minutes = (uptime_seconds % 3600) // 60
        
        if days > 0:
            return f"{days}天{hours}小时{minutes}分钟"
        elif hours > 0:
            return f"{hours}小时{minutes}分钟"
        else:
            return f"{minutes}分钟"


class MonitorModule:
    """监控模块主类"""
    
    def __init__(self, config: dict):
        self.config = config
        self.monitoring_config = config.get('monitoring', {})
        
        # 初始化代理管理器
        self.proxy_manager = create_proxy_manager(config)
        
        # 如果启用了代理，进行健康检查
        if self.proxy_manager.is_enabled():
            proxy_info = self.proxy_manager.get_info()
            logger.info(f"代理已启用: {proxy_info['protocol']}://{proxy_info['host']}:{proxy_info['port']}")
            
            # 执行健康检查
            is_healthy, error, latency = self.proxy_manager.health_check()
            if not is_healthy:
                logger.warning(f"代理健康检查失败: {error}")
                logger.warning("代理已自动禁用，程序将使用直连方式")
        else:
            logger.info("代理功能未启用")
        
        # 初始化SSH连接管理器（支持大规模部署）
        max_concurrent = min(20, len(config.get('accounts', [])) * 10)  # 根据服务器数量调整
        self.ssh_manager = SSHConnectionManager(max_concurrent_connections=max_concurrent)
        self.accounts_config = config.get('accounts', [])
        
        # 初始化组件（注意顺序：StatusManager需要先初始化）
        self.status_manager = StatusManager()
        self.whitelist_manager = WhitelistManager()
        self.data_collector = DataCollector(self.accounts_config, self.status_manager, self.proxy_manager)
        
        # 初始化通知管理器
        notifications_config = config.get('notifications', {})
        self.notification_manager = NotificationManager(notifications_config, self)
        
        # 验证配置文件
        self._validate_config()
        
        # 配置参数
        self.update_interval = self.monitoring_config.get('update_interval', 300)
        self.auto_control_enabled = self.monitoring_config.get('auto_control')
        
        # 构建IP到SSH配置的映射表
        self.ip_to_ssh_config = self._build_ip_to_ssh_config_map()
        
        # 运行状态
        self.running = False
        self.monitor_thread = None
        
        logger.info("监控模块初始化完成")
        logger.info(f"配置了 {len(self.ip_to_ssh_config)} 个服务器的SSH控制")
        
        # 自动控制功能状态
        if self.auto_control_enabled:
            if SSH_AVAILABLE and len(self.ip_to_ssh_config) > 0:
                logger.info("自动控制功能已启用 - 限速时通过SSH停止服务，恢复时启动服务")
            elif not SSH_AVAILABLE:
                logger.warning("自动控制功能已启用，但 paramiko 未安装，无法使用SSH控制")
                logger.warning("请运行: pip install paramiko")
            else:
                logger.warning("自动控制功能已启用，但未配置任何服务器的SSH信息")
        else:
            logger.info("自动控制功能已禁用 - 仅监控和通知")
    
    def _validate_config(self):
        """验证配置文件的正确性"""
        # 验证 monitoring.auto_control 必须存在
        if 'auto_control' not in self.monitoring_config:
            raise ValueError(
                "配置文件错误: monitoring.auto_control 配置项缺失！\n"
                "请在 monitoring 部分添加 'auto_control': true 或 'auto_control': false"
            )
        
        # 验证 auto_control 的值必须是布尔类型
        auto_control_value = self.monitoring_config.get('auto_control')
        if not isinstance(auto_control_value, bool):
            raise ValueError(
                f"配置文件错误: monitoring.auto_control 必须是 true 或 false，当前值: {auto_control_value}"
            )
        
        # 验证服务器配置中不能包含 auto_control_enabled
        for account in self.accounts_config:
            account_name = account.get('name', '未知账户')
            servers = account.get('servers', [])
            
            for i, server in enumerate(servers):
                if 'auto_control_enabled' in server:
                    server_ip = server.get('ip', f'第{i+1}台服务器')
                    raise ValueError(
                        f"配置文件错误: 账户 '{account_name}' 的服务器 '{server_ip}' 包含已废弃的 'auto_control_enabled' 配置！\n"
                        f"请删除 'auto_control_enabled' 配置项，统一使用 monitoring.auto_control 控制自动功能。"
                    )
        
        logger.info(f"配置验证通过，自动控制功能: {'启用' if auto_control_value else '禁用'}")
    
    def _build_ip_to_ssh_config_map(self) -> dict:
        """构建IP地址到SSH配置的映射表"""
        ip_to_ssh_config = {}
        
        for account in self.accounts_config:
            servers = account.get('servers', [])
            for server_config in servers:
                server_ip = server_config.get('ip')
                if not server_ip:
                    continue
                
                # 检查是否有SSH配置
                if all(key in server_config for key in ['ssh_username', 'ssh_password']):
                    ssh_config = {
                        'host': server_ip,
                        'port': server_config.get('ssh_port', 22),
                        'username': server_config['ssh_username'],
                        'password': server_config['ssh_password'],
                        'timeout': 30
                    }
                    
                    control_type = server_config.get('control_type', 'systemd')
                    control_target = server_config.get('control_target', '')
                    
                    if control_target:
                        ip_to_ssh_config[server_ip] = {
                            'ssh_config': ssh_config,
                            'control_type': control_type,
                            'control_target': control_target
                        }
                        logger.debug(f"添加SSH配置: {server_ip} -> {control_type}:{control_target}")
        
        return ip_to_ssh_config
    
    def _format_service_status(self, service_running) -> str:
        """格式化服务状态为显示文本"""
        if service_running is True:
            return "🟢 运行中"
        elif service_running is False:
            return "🔴 已停止"
        else:  # service_running is None
            return "⚪ 未知"
    
    def _update_service_status(self, servers: dict):
        """更新所有服务器的服务状态（串行版本）"""
        for server_name, server_info in servers.items():
            try:
                # 检查服务器是否处于运行状态
                server_status = server_info.get('server_status', 'unknown')
                if server_status != 'RUNNING':
                    # 服务器未运行时，服务肯定也不运行
                    server_info['service_running'] = False
                    if server_status == 'SHUTOFF':
                        server_info['service_status'] = 'SERVER_OFFLINE'
                        logger.debug(f"服务器 {server_name} 已关机，跳过服务状态检测")
                    else:
                        server_info['service_status'] = 'SERVER_UNKNOWN'
                        logger.debug(f"服务器 {server_name} 状态未知({server_status})，跳过服务状态检测")
                    continue
                
                # 服务器运行中，检测服务状态
                service_running = self._get_service_status(server_name, server_info)
                server_info['service_running'] = service_running
                
                if service_running is True:
                    server_info['service_status'] = 'RUNNING'
                    logger.debug(f"服务器 {server_name} 服务状态: 运行中")
                elif service_running is False:
                    server_info['service_status'] = 'STOPPED'
                    logger.debug(f"服务器 {server_name} 服务状态: 已停止")
                else:  # service_running is None
                    server_info['service_status'] = 'UNKNOWN'
                    logger.debug(f"服务器 {server_name} 服务状态: 未知")
            except Exception as e:
                logger.warning(f"更新服务器 {server_name} 服务状态失败: {e}")
                server_info['service_running'] = None
                server_info['service_status'] = 'ERROR'
    
    def _update_service_status_concurrent(self, servers: dict):
        """并发更新所有服务器的服务状态，带错误隔离"""
        import concurrent.futures
        
        def update_single_server_status(server_item):
            """更新单个服务器状态的任务函数"""
            server_name, server_info = server_item
            try:
                # 检查服务器是否处于运行状态
                server_status = server_info.get('server_status', 'unknown')
                if server_status != 'RUNNING':
                    # 服务器未运行时，服务肯定也不运行
                    server_info['service_running'] = False
                    if server_status == 'SHUTOFF':
                        server_info['service_status'] = 'SERVER_OFFLINE'
                        logger.debug(f"服务器 {server_name} 已关机，跳过服务状态检测")
                    else:
                        server_info['service_status'] = 'SERVER_UNKNOWN'
                        logger.debug(f"服务器 {server_name} 状态未知({server_status})，跳过服务状态检测")
                    return server_name, True, None
                
                # 服务器运行中，检测服务状态
                service_running = self._get_service_status(server_name, server_info)
                server_info['service_running'] = service_running
                
                if service_running is True:
                    server_info['service_status'] = 'RUNNING'
                    logger.debug(f"服务器 {server_name} 服务状态: 运行中")
                elif service_running is False:
                    server_info['service_status'] = 'STOPPED'
                    logger.debug(f"服务器 {server_name} 服务状态: 已停止")
                else:  # service_running is None
                    server_info['service_status'] = 'UNKNOWN'
                    logger.debug(f"服务器 {server_name} 服务状态: 未知")
                
                return server_name, True, None
                
            except Exception as e:
                logger.warning(f"更新服务器 {server_name} 服务状态失败: {e}")
                server_info['service_running'] = None
                server_info['service_status'] = 'ERROR'
                return server_name, False, str(e)
        
        # 使用线程池并发处理，但限制并发数量
        max_workers = min(10, len(servers))  # 最多10个并发
        successful_updates = 0
        failed_updates = 0
        
        with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as executor:
            # 提交所有任务
            future_to_server = {
                executor.submit(update_single_server_status, item): item[0] 
                for item in servers.items()
            }
            
            # 收集结果，设置超时防止阻塞
            for future in concurrent.futures.as_completed(future_to_server, timeout=120):
                server_name = future_to_server[future]
                try:
                    server_name_result, success, error = future.result(timeout=30)
                    if success:
                        successful_updates += 1
                    else:
                        failed_updates += 1
                        logger.error(f"服务器 {server_name_result} 状态更新失败: {error}")
                        
                except concurrent.futures.TimeoutError:
                    logger.error(f"服务器 {server_name} 状态检测超时")
                    failed_updates += 1
                    # 设置超时服务器的状态
                    if server_name in servers:
                        servers[server_name]['service_running'] = None
                        servers[server_name]['service_status'] = 'TIMEOUT'
                        
                except Exception as e:
                    logger.error(f"服务器 {server_name} 状态检测异常: {e}")
                    failed_updates += 1
                    # 设置异常服务器的状态
                    if server_name in servers:
                        servers[server_name]['service_running'] = None
                        servers[server_name]['service_status'] = 'ERROR'
        
        logger.info(f"服务状态检测完成: 成功 {successful_updates}, 失败 {failed_updates}, 总计 {len(servers)}")
        
        # 定期清理SSH连接管理器的失败记录
        if hasattr(self, 'ssh_manager'):
            self.ssh_manager.cleanup_failed_connections()
    
    def _get_service_status(self, server_name: str, server_info: dict):
        """
        获取服务或容器的运行状态
        
        Args:
            server_name: 服务器名称
            server_info: 服务器信息
        
        Returns:
            bool or None: True=运行中, False=已停止, None=未知/无法检测
        """
        try:
            # 获取服务器IP地址
            ipv4_addresses = server_info.get('ipv4_addresses', [])
            if not ipv4_addresses:
                logger.warning(f"服务器 {server_name} 没有IP地址信息")
                return None
            
            # 查找SSH配置
            matched_ip = None
            ssh_config_info = None
            for addr_info in ipv4_addresses:
                if isinstance(addr_info, dict) and 'ip' in addr_info:
                    ip = addr_info['ip']
                elif isinstance(addr_info, str):
                    ip = addr_info
                else:
                    continue
                    
                if ip in self.ip_to_ssh_config:
                    matched_ip = ip
                    ssh_config_info = self.ip_to_ssh_config[ip]
                    break
            
            if not ssh_config_info:
                logger.debug(f"服务器 {server_name} 未配置SSH信息")
                return None
            
            # 使用SSH连接管理器执行状态检查
            def get_status_operation(controller):
                status_result = controller.get_target_status()
                if status_result['success']:
                    is_running = status_result['is_running']
                    logger.debug(f"服务器 {server_name} (IP: {matched_ip}) 的 {ssh_config_info['control_target']} 状态: {'运行中' if is_running else '已停止'}")
                    return is_running
                else:
                    logger.warning(f"获取服务器 {server_name} 服务状态失败: {status_result['error']}")
                    return None
            
            result = self.ssh_manager.execute_ssh_operation(
                matched_ip, ssh_config_info, get_status_operation
            )
            return result
                
        except Exception as e:
            logger.error(f"检查服务状态时发生异常: {e}")
            return None
    
    def execute_auto_control(self, changes: dict, current_servers: dict) -> dict:
        """执行自动控制操作（通过SSH控制服务），使用并发执行和错误隔离"""
        if not self.auto_control_enabled:
            return {
                'has_operations': False,
                'startup_operations': [],
                'shutdown_operations': []
            }
        
        if not SSH_AVAILABLE:
            logger.warning("paramiko 未安装，无法执行SSH自动控制")
            return {
                'has_operations': False,
                'startup_operations': [],
                'shutdown_operations': []
            }
        
        # 分析需要执行的操作
        startup_tasks = []
        shutdown_tasks = []
        
        for server_name, server_info in current_servers.items():
            traffic_throttled = server_info.get('traffic_throttled', False)
            
            # 检查白名单：如果服务器在白名单中，跳过自动控制
            if self.whitelist_manager.is_server_whitelisted(server_info):
                server_ips = self.whitelist_manager.get_server_ips(server_info)
                logger.info(f"服务器 {server_name} (IP: {server_ips}) 在白名单中，跳过自动控制")
                continue
            
            # 获取服务运行状态
            service_running = server_info.get('service_running', False)
            
            # 规则1：限速 + 服务运行中 → 清理qBittorrent种子 + 停止服务
            if traffic_throttled and service_running:
                logger.info(f"服务器 {server_name} 检测到限速且服务运行中，添加到停止任务队列")
                shutdown_tasks.append((server_name, server_info, service_running))
            elif traffic_throttled and not service_running:
                logger.info(f"服务器 {server_name} 已限速但服务已停止，跳过操作")
            
            # 规则2：不限速 + 服务已停止 → 启动服务
            elif not traffic_throttled and not service_running:
                logger.info(f"服务器 {server_name} 限速已恢复且服务已停止，添加到启动任务队列")
                startup_tasks.append((server_name, server_info, service_running))
            elif not traffic_throttled and service_running:
                logger.info(f"服务器 {server_name} 不限速且服务运行中，跳过操作")
        
        # 并发执行操作
        startup_operations = self._execute_startup_operations_concurrent(startup_tasks)
        shutdown_operations = self._execute_shutdown_operations_concurrent(shutdown_tasks)
        
        return {
            'has_operations': len(startup_operations) > 0 or len(shutdown_operations) > 0,
            'startup_operations': startup_operations,
            'shutdown_operations': shutdown_operations
        }
    
    def _execute_startup_operations_concurrent(self, startup_tasks):
        """并发执行启动操作"""
        if not startup_tasks:
            return []
        
        import concurrent.futures
        
        def execute_startup_task(task):
            """执行单个启动任务"""
            server_name, server_info, service_running = task
            try:
                logger.info(f"开始启动服务器 {server_name} 的服务")
                
                # 记录操作前状态
                status_before = self._format_service_status(service_running)
                
                success, error, result = self._start_service_via_ssh(server_name, server_info)
                
                if success:
                    # 操作成功后等待20秒，然后重新检测真实状态
                    logger.info(f"服务器 {server_name} SSH启动命令执行成功，等待20秒后检测真实状态")
                    time.sleep(20)
                    
                    # 重新检测真实的服务状态
                    actual_service_running = self._get_service_status(server_name, server_info)
                    status_after = self._format_service_status(actual_service_running)
                    
                    logger.info(f"服务器 {server_name} 操作后真实状态检测完成: {status_after}")
                else:
                    # 操作失败，状态保持不变
                    status_after = self._format_service_status(service_running)
                
                return {
                    'server': server_name, 
                    'success': success,
                    'error': error if not success else None,
                    'status_before': status_before,
                    'status_after': status_after
                }
                
            except Exception as e:
                logger.error(f"启动服务器 {server_name} 服务时发生异常: {e}")
                status_before = self._format_service_status(service_running)
                return {
                    'server': server_name, 
                    'success': False,
                    'error': str(e),
                    'status_before': status_before,
                    'status_after': status_before  # 异常时状态不变
                }
        
        startup_operations = []
        max_workers = min(5, len(startup_tasks))  # 限制并发数量
        
        with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as executor:
            # 提交所有启动任务
            future_to_task = {
                executor.submit(execute_startup_task, task): task[0] 
                for task in startup_tasks
            }
            
            # 收集结果，设置超时防止阻塞
            for future in concurrent.futures.as_completed(future_to_task, timeout=300):  # 5分钟超时
                server_name = future_to_task[future]
                try:
                    result = future.result(timeout=60)  # 单个任务60秒超时
                    startup_operations.append(result)
                    
                except concurrent.futures.TimeoutError:
                    logger.error(f"启动服务器 {server_name} 服务超时")
                    startup_operations.append({
                        'server': server_name, 
                        'success': False,
                        'error': '操作超时',
                        'status_before': '⚪ 未知',
                        'status_after': '⚪ 未知'
                    })
                    
                except Exception as e:
                    logger.error(f"启动服务器 {server_name} 服务异常: {e}")
                    startup_operations.append({
                        'server': server_name, 
                        'success': False,
                        'error': str(e),
                        'status_before': '⚪ 未知',
                        'status_after': '⚪ 未知'
                    })
        
        return startup_operations
    
    def _execute_shutdown_operations_concurrent(self, shutdown_tasks):
        """并发执行停止操作"""
        if not shutdown_tasks:
            return []
        
        import concurrent.futures
        
        def execute_shutdown_task(task):
            """执行单个停止任务"""
            server_name, server_info, service_running = task
            try:
                logger.info(f"开始停止服务器 {server_name} 的服务")
                
                # 1. 先执行qBittorrent种子清理
                qb_cleanup_success = self._cleanup_qbittorrent_torrents(server_name, server_info)
                
                # 记录操作前状态
                status_before = self._format_service_status(service_running)
                
                if qb_cleanup_success:
                    # 2. qB清理成功后才执行服务停止
                    logger.info(f"服务器 {server_name} qBittorrent清理成功，继续执行SSH服务停止")
                    
                    success, error, result = self._stop_service_via_ssh(server_name, server_info)
                    
                    if success:
                        # 操作成功后等待20秒，然后重新检测真实状态
                        logger.info(f"服务器 {server_name} SSH停止命令执行成功，等待20秒后检测真实状态")
                        time.sleep(20)
                        
                        # 重新检测真实的服务状态
                        actual_service_running = self._get_service_status(server_name, server_info)
                        status_after = self._format_service_status(actual_service_running)
                        
                        logger.info(f"服务器 {server_name} 操作后真实状态检测完成: {status_after}")
                    else:
                        # 操作失败，状态保持不变
                        status_after = self._format_service_status(service_running)
                    
                    return {
                        'server': server_name, 
                        'success': success, 
                        'error': error if not success else None,
                        'qb_cleanup': True,
                        'qb_cleanup_success': True,
                        'status_before': status_before,
                        'status_after': status_after
                    }
                else:
                    # 3. qB清理失败，跳过服务停止
                    logger.error(f"服务器 {server_name} qBittorrent清理失败，跳过服务停止操作")
                    
                    # 记录状态（清理失败，服务状态未改变）
                    status_after = self._format_service_status(service_running)
                    
                    return {
                        'server': server_name, 
                        'success': False, 
                        'error': 'qBittorrent清理失败',
                        'qb_cleanup': True,
                        'qb_cleanup_success': False,
                        'skip_reason': 'qBittorrent清理失败',
                        'status_before': status_before,
                        'status_after': status_after
                    }
                    
            except Exception as e:
                logger.error(f"停止服务器 {server_name} 服务时发生异常: {e}")
                status_before = self._format_service_status(service_running)
                return {
                    'server': server_name, 
                    'success': False,
                    'error': str(e),
                    'qb_cleanup': False,
                    'qb_cleanup_success': False,
                    'status_before': status_before,
                    'status_after': status_before  # 异常时状态不变
                }
        
        shutdown_operations = []
        max_workers = min(3, len(shutdown_tasks))  # 停止操作限制更少的并发数量
        
        with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as executor:
            # 提交所有停止任务
            future_to_task = {
                executor.submit(execute_shutdown_task, task): task[0] 
                for task in shutdown_tasks
            }
            
            # 收集结果，设置超时防止阻塞
            for future in concurrent.futures.as_completed(future_to_task, timeout=600):  # 10分钟超时
                server_name = future_to_task[future]
                try:
                    result = future.result(timeout=120)  # 单个任务2分钟超时
                    shutdown_operations.append(result)
                    
                except concurrent.futures.TimeoutError:
                    logger.error(f"停止服务器 {server_name} 服务超时")
                    shutdown_operations.append({
                        'server': server_name, 
                        'success': False,
                        'error': '操作超时',
                        'qb_cleanup': False,
                        'qb_cleanup_success': False,
                        'status_before': '⚪ 未知',
                        'status_after': '⚪ 未知'
                    })
                    
                except Exception as e:
                    logger.error(f"停止服务器 {server_name} 服务异常: {e}")
                    shutdown_operations.append({
                        'server': server_name, 
                        'success': False,
                        'error': str(e),
                        'qb_cleanup': False,
                        'qb_cleanup_success': False,
                        'status_before': '⚪ 未知',
                        'status_after': '⚪ 未知'
                    })
        
        return shutdown_operations
    
    def _cleanup_qbittorrent_torrents(self, server_name: str, server_info: dict) -> bool:
        """
        清理qBittorrent种子，保留指定分类的种子
        
        Args:
            server_name: 服务器名称
            server_info: 服务器信息字典
            
        Returns:
            bool: 清理是否成功
        """
        try:
            # 检查是否配置了qBittorrent信息
            required_fields = ['qb_url', 'qb_username', 'qb_password']
            for field in required_fields:
                if field not in server_info:
                    logger.warning(f"服务器 {server_name} 未配置 {field}，跳过qBittorrent清理")
                    return True  # 没有配置qB信息视为成功，继续执行后续操作
            
            # 获取排除的分类列表
            excluded_categories = server_info.get('excluded_categories', [])
            
            logger.info(f"开始清理服务器 {server_name} 的qBittorrent种子")
            logger.info(f"qBittorrent地址: {server_info['qb_url']}")
            logger.info(f"保留分类: {excluded_categories}")
            
            # 创建qBittorrent管理器
            qb_manager = create_qbittorrent_manager(server_info, self.proxy_manager)
            if qb_manager is None:
                logger.error(f"服务器 {server_name} 创建qBittorrent管理器失败")
                return False
            
            # 【新增】准备SSH配置用于文件删除验证
            ssh_config = None
            path_mapping = server_info.get('path_mapping', {})
            control_type = server_info.get('control_type', '')
            
            try:
                # 从服务器信息中提取SSH配置
                ipv4_addresses = server_info.get('ipv4_addresses', [])
                if ipv4_addresses:
                    # 获取第一个IP地址
                    if isinstance(ipv4_addresses[0], dict):
                        primary_ip = ipv4_addresses[0].get('ip', '')
                    else:
                        primary_ip = ipv4_addresses[0]
                    
                    if primary_ip:
                        # 构建SSH配置
                        ssh_config = {
                            'host': primary_ip,
                            'port': server_info.get('ssh_port', 22),
                            'username': server_info.get('ssh_username', 'root'),
                            'password': server_info.get('ssh_password', ''),
                            'timeout': 30
                        }
                        logger.debug(f"已准备SSH配置用于文件删除验证: {primary_ip}")
                        
                        # 验证 Docker 部署时的 path_mapping 配置
                        if control_type == 'docker':
                            if not path_mapping:
                                logger.error(f"服务器 {server_name} 使用 Docker 部署但未配置 path_mapping")
                                logger.error("Docker 部署必须配置 path_mapping 以正确映射容器路径到宿主机路径")
                                return False
                            else:
                                logger.info(f"使用路径映射配置: {path_mapping}")
                        elif path_mapping:
                            logger.info(f"systemd 部署，path_mapping 配置将被忽略")
                            path_mapping = {}  # systemd 部署不使用路径映射
                    else:
                        logger.warning(f"未找到服务器 {server_name} 的IP地址，将跳过文件删除验证")
                else:
                    logger.warning(f"服务器 {server_name} 未配置IP地址，将跳过文件删除验证")
            except Exception as e:
                logger.warning(f"准备SSH配置时出错: {e}，将跳过文件删除验证")
                ssh_config = None
            
            try:
                # 执行种子清理（传入SSH配置和路径映射）
                cleanup_success, stats = qb_manager.cleanup_torrents_except_categories(
                    excluded_categories,
                    ssh_config=ssh_config,
                    path_mapping=path_mapping
                )
                
                if cleanup_success:
                    logger.info(f"服务器 {server_name} qBittorrent种子清理成功")
                    
                    # 计算总删除数
                    total_deleted = stats.get('delete_with_files', 0) + stats.get('delete_torrent_only', 0)
                    
                    logger.info(f"清理统计: 总数 {stats.get('total', 0)}, "
                              f"保留 {stats.get('keep', 0)}, "
                              f"删除 {total_deleted}, "
                              f"耗时 {stats.get('operation_time', 0)}秒")
                    
                    # 详细统计
                    if stats.get('delete_with_files', 0) > 0 or stats.get('delete_torrent_only', 0) > 0:
                        logger.info(f"删除详情: 含文件 {stats.get('delete_with_files', 0)} 个, "
                                  f"仅种子 {stats.get('delete_torrent_only', 0)} 个")
                    
                    # 记录删除种子和文件的详情
                    if 'delete_with_files_details' in stats and stats['delete_with_files_details']:
                        logger.info(f"删除种子和文件的详情:")
                        for detail in stats['delete_with_files_details']:
                            logger.info(f"  - {detail['name']} (分类: {detail['category']})")
                    
                    # 记录只删除种子的详情
                    if 'delete_torrent_only_details' in stats and stats['delete_torrent_only_details']:
                        logger.info(f"只删除种子(保留文件)的详情:")
                        for detail in stats['delete_torrent_only_details']:
                            logger.info(f"  - {detail['name']} (分类: {detail['category']})")
                    
                    # 【新增】记录文件删除验证结果
                    if 'file_verification' in stats:
                        file_verif = stats['file_verification']
                        logger.info(f"文件删除验证结果:")
                        logger.info(f"  总数: {file_verif.get('total', 0)} 个文件")
                        logger.info(f"  路径转换: {file_verif.get('path_converted', 0)} 个")
                        logger.info(f"  已删除: {file_verif.get('verified_deleted', 0)} 个")
                        logger.info(f"  手动删除: {file_verif.get('manually_deleted', 0)} 个")
                        logger.info(f"  失败: {file_verif.get('failed', 0)} 个")
                        
                        if file_verif.get('failed_files'):
                            logger.warning(f"文件删除失败列表:")
                            for failed_file in file_verif['failed_files']:
                                logger.warning(f"  - {failed_file.get('name', '未知')}")
                                logger.warning(f"    路径: {failed_file.get('file_path', '未知路径')}")
                                logger.warning(f"    原因: {failed_file.get('reason', '未知')}")
                    
                    return True
                else:
                    error_msg = stats.get('error', '未知错误')
                    logger.error(f"服务器 {server_name} qBittorrent种子清理失败: {error_msg}")
                    return False
                    
            finally:
                # 确保关闭qB管理器连接
                qb_manager.close()
                
        except Exception as e:
            logger.error(f"服务器 {server_name} qBittorrent清理异常: {e}")
            return False
    
    def _stop_service_via_ssh(self, server_name: str, server_info: dict) -> tuple:
        """通过SSH停止服务器上的服务或容器"""
        try:
            # 获取服务器IP地址
            ipv4_addresses = server_info.get('ipv4_addresses', [])
            if not ipv4_addresses:
                return False, "没有IP地址信息", None
            
            # 查找SSH配置
            matched_ip = None
            ssh_config_info = None
            for addr_info in ipv4_addresses:
                if isinstance(addr_info, dict) and 'ip' in addr_info:
                    ip = addr_info['ip']
                elif isinstance(addr_info, str):
                    ip = addr_info
                else:
                    continue
                    
                if ip in self.ip_to_ssh_config:
                    matched_ip = ip
                    ssh_config_info = self.ip_to_ssh_config[ip]
                    break
            
            if not ssh_config_info:
                return False, "未配置SSH信息", None
            
            
            # 使用SSH连接管理器执行停止操作
            def stop_service_operation(controller):
                result = controller.stop_target()
                if result['success']:
                    logger.info(f"✅ 成功停止服务器 {server_name} 的 {ssh_config_info['control_target']}")
                    return True, "", result
                else:
                    logger.error(f"❌ 停止服务器 {server_name} 的 {ssh_config_info['control_target']} 失败: {result['error']}")
                    return False, result['error'], result
            
            result = self.ssh_manager.execute_ssh_operation(
                matched_ip, ssh_config_info, stop_service_operation
            )
            
            if result is None:
                return False, "SSH连接失败", None
            
            return result
                
        except Exception as e:
            logger.error(f"停止服务时发生异常: {e}")
            return False, str(e), None
    
    def _start_service_via_ssh(self, server_name: str, server_info: dict) -> tuple:
        """通过SSH启动服务器上的服务或容器"""
        try:
            # 获取服务器IP地址
            ipv4_addresses = server_info.get('ipv4_addresses', [])
            if not ipv4_addresses:
                return False, "没有IP地址信息", None
            
            # 查找SSH配置
            matched_ip = None
            ssh_config_info = None
            for addr_info in ipv4_addresses:
                if isinstance(addr_info, dict) and 'ip' in addr_info:
                    ip = addr_info['ip']
                elif isinstance(addr_info, str):
                    ip = addr_info
                else:
                    continue
                    
                if ip in self.ip_to_ssh_config:
                    matched_ip = ip
                    ssh_config_info = self.ip_to_ssh_config[ip]
                    break
            
            if not ssh_config_info:
                return False, "未配置SSH信息", None
            
            
            # 使用SSH连接管理器执行启动操作
            def start_service_operation(controller):
                result = controller.start_target()
                if result['success']:
                    logger.info(f"✅ 成功启动服务器 {server_name} 的 {ssh_config_info['control_target']}")
                    return True, "", result
                else:
                    logger.error(f"❌ 启动服务器 {server_name} 的 {ssh_config_info['control_target']} 失败: {result['error']}")
                    return False, result['error'], result
            
            result = self.ssh_manager.execute_ssh_operation(
                matched_ip, ssh_config_info, start_service_operation
            )
            
            if result is None:
                return False, "SSH连接失败", None
            
            return result
                
        except Exception as e:
            logger.error(f"启动服务时发生异常: {e}")
            return False, str(e), None
    
    def start(self):
        """启动监控模块"""
        if self.running:
            logger.warning("监控模块已在运行")
            return
        
        self.running = True
        self.monitor_thread = threading.Thread(target=self._monitor_loop, daemon=True)
        self.monitor_thread.start()
        logger.info("监控模块已启动")
    
    def stop(self):
        """停止监控模块"""
        self.running = False
        if self.monitor_thread:
            self.monitor_thread.join(timeout=5)
        logger.info("监控模块已停止")
    
    def _monitor_loop(self):
        """监控主循环"""
        logger.info("开始监控循环")
        
        while self.running and not event_manager.is_shutdown_requested():
            try:
                # 检查白名单文件变化
                self.whitelist_manager.check_and_reload_if_changed()
                
                # 检查是否有刷新请求
                refresh_request = event_manager.wait_for_refresh_request(timeout=1.0)
                if refresh_request:
                    logger.info(f"收到刷新请求，来源: {refresh_request.get('source', 'unknown')}")
                    self._execute_data_collection()
                    continue
                
                # 定时数据收集
                current_time = time.time()
                if not hasattr(self, '_last_collection_time'):
                    self._last_collection_time = 0
                
                if current_time - self._last_collection_time >= self.update_interval:
                    self._execute_data_collection()
                    self._last_collection_time = current_time
                
                time.sleep(1)  # 避免CPU占用过高
                
            except Exception as e:
                logger.error(f"监控循环出错: {e}")
                if not self.running:
                    break
                time.sleep(5)  # 出错后等待5秒再继续
    
    def _execute_data_collection(self):
        """执行数据收集，使用并发处理和错误隔离"""
        collection_start_time = time.time()
        try:
            logger.info("开始数据收集")
            
            # 收集服务器数据
            current_servers = self.data_collector.collect_all_servers()
            if not current_servers:
                logger.warning("未收集到任何服务器数据")
                return
            
            # 并发检测服务状态（错误隔离）
            self._update_service_status_concurrent(current_servers)
            
            # 先检测变化（保留限速历史数据），再更新状态
            changes = self.status_manager.detect_changes(current_servers)
            self.status_manager.update_status(current_servers)
            
            # 保存状态（包含detect_changes中添加的throttle_start_time等信息）
            self.status_manager.save_status_to_file(self.status_manager.current_status)
            
            # 记录数据收集统计
            collection_time = time.time() - collection_start_time
            logger.info(f"数据收集完成，耗时 {collection_time:.2f}秒")
            
            # 记录SSH连接统计
            if hasattr(self, 'ssh_manager'):
                stats = self.ssh_manager.get_connection_stats()
                logger.debug(f"SSH连接统计: 总尝试 {stats['total_attempts']}, "
                           f"成功 {stats['successful_connections']}, "
                           f"失败 {stats['failed_connections']}, "
                           f"Banner错误 {stats['banner_errors']}, "
                           f"超时错误 {stats['timeout_errors']}, "
                           f"活跃连接 {stats['active_connections']}")
            
            # 定期强制清理连接（每小时一次）
            current_time = time.time()
            if not hasattr(self, '_last_cleanup_time'):
                self._last_cleanup_time = current_time
            
            if current_time - self._last_cleanup_time >= 3600:  # 1小时
                if hasattr(self, 'ssh_manager'):
                    self.ssh_manager.cleanup_failed_connections()
                    logger.info("执行SSH连接管理器定期清理")
                self._last_cleanup_time = current_time
            
            # 发送通知（根据配置的通知模式）
            try:
                self.notification_manager.send_notification(changes, current_servers)
            except Exception as e:
                logger.error(f"发送通知失败: {e}")
            
            # 执行自动控制
            if self.auto_control_enabled:
                operation_result = self.execute_auto_control(changes, current_servers)
            
                # 如果执行了操作，等待后重新收集状态
                if operation_result['startup_operations'] or operation_result['shutdown_operations']:
                    startup_count = len(operation_result['startup_operations'])
                    shutdown_count = len(operation_result['shutdown_operations'])
                    
                    if startup_count > 0:
                        wait_time = 15  # 启动需要时间
                        logger.info(f"已执行 {startup_count} 个启动操作，等待{wait_time}秒...")
                    else:
                        wait_time = 10  # 停止较快
                        logger.info(f"已执行 {shutdown_count} 个停止操作，等待{wait_time}秒...")
                    
                    time.sleep(wait_time)
                    
                    # 重新收集状态
                    logger.info("重新收集服务器状态...")
                    updated_servers = self.data_collector.collect_all_servers()
                    if updated_servers:
                        self.status_manager.update_status(updated_servers)
                        logger.info("服务器状态已更新")
                        
                        # 发送操作后的状态通知
                        try:
                            self._send_operation_notification(operation_result, updated_servers)
                        except Exception as e:
                            logger.error(f"发送操作通知失败: {e}")
                        
                        # 发送操作完成后的全局状态通知
                        try:
                            self.notification_manager.send_global_status_notification(updated_servers, "post_operation")
                            logger.info("发送操作完成后的全局状态通知")
                        except Exception as e:
                            logger.error(f"发送全局状态通知失败: {e}")
            
            logger.info(f"数据收集完成，共收集 {len(current_servers)} 台服务器")
                
        except Exception as e:
            logger.error(f"数据收集失败: {e}")
    
    
    def get_current_status(self) -> dict:
        """获取当前状态"""
        return self.status_manager.current_status.copy()
    
    def get_whitelist_manager(self) -> WhitelistManager:
        """获取白名单管理器"""
        return self.whitelist_manager
    
    def _send_operation_notification(self, operation_result: dict, current_servers: dict):
        """发送操作通知"""
        if not operation_result.get('has_operations', False):
            return
        
        startup_operations = operation_result.get('startup_operations', [])
        shutdown_operations = operation_result.get('shutdown_operations', [])
        
        if not startup_operations and not shutdown_operations:
            return
        
        # 同步操作后的真实状态到server_info中
        self._sync_operation_status_to_server_info(startup_operations + shutdown_operations, current_servers)
        
        # 构造操作变化信息
        operation_changes = {
            'startup_operations': startup_operations,
            'shutdown_operations': shutdown_operations,
            'has_operations': True
        }
        
        # 发送操作通知
        try:
            self.notification_manager.send_operation_notification(operation_changes, current_servers)
            logger.info("操作通知发送完成")
        except Exception as e:
            logger.error(f"发送操作通知失败: {e}")
    
    def _sync_operation_status_to_server_info(self, operations: list, current_servers: dict):
        """将操作后的真实状态同步到server_info中"""
        for operation in operations:
            server_name = operation.get('server')
            if not server_name or server_name not in current_servers:
                continue
                
            # 从操作结果中提取真实的service_running状态
            status_after = operation.get('status_after', '⚪ 未知')
            
            # 解析状态文本，转换为service_running值
            if '🟢 运行中' in status_after:
                service_running = True
                service_status = 'RUNNING'
            elif '🔴 已停止' in status_after:
                service_running = False
                service_status = 'STOPPED'
            else:
                service_running = None
                service_status = 'UNKNOWN'
            
            # 更新server_info中的状态
            server_info = current_servers[server_name]
            old_service_running = server_info.get('service_running')
            server_info['service_running'] = service_running
            server_info['service_status'] = service_status
            
            logger.info(f"同步服务器 {server_name} 操作后状态: {old_service_running} -> {service_running} ({status_after})")
