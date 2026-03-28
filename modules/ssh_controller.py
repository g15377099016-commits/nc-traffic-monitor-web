#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
SSH服务控制器 - 通过SSH控制远程服务器的systemd服务或Docker容器
从原始项目移植的完整SSH控制功能
"""

import time
import socket
import logging
from typing import Dict, Any, Optional

try:
    import paramiko
    SSH_AVAILABLE = True
except ImportError:
    SSH_AVAILABLE = False

from .shared import LogManager

# 设置模块日志
logger = LogManager.setup_module_logger('ssh_controller')


class SSHServiceController:
    """SSH服务控制器 - 通过SSH控制远程服务器的systemd服务或Docker容器"""
    
    def __init__(self, ssh_config: dict, control_type: str, control_target: str):
        """
        初始化SSH服务控制器
        
        Args:
            ssh_config: SSH连接配置 {host, port, username, password, timeout}
            control_type: 控制类型 ("systemd" 或 "docker")
            control_target: 控制目标名称（服务名或容器名）
        """
        self.ssh_config = ssh_config
        self.control_type = control_type
        self.control_target = control_target
        self.ssh_client = None
        self.docker_needs_sudo = None  # Docker命令是否需要sudo（自动检测）
        
        if not SSH_AVAILABLE:
            raise ImportError("paramiko 未安装，无法使用SSH服务控制功能")
    
    def connect(self, max_retries: int = 3, retry_delay: int = 5) -> bool:
        """
        建立SSH连接
        
        Args:
            max_retries: 最大重试次数
            retry_delay: 重试延迟（秒）
        
        Returns:
            bool: 连接是否成功
        """
        for attempt in range(max_retries):
            try:
                self.ssh_client = paramiko.SSHClient()
                self.ssh_client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
                
                self.ssh_client.connect(
                    hostname=self.ssh_config['host'],
                    port=self.ssh_config.get('port', 22),
                    username=self.ssh_config['username'],
                    password=self.ssh_config['password'],
                    timeout=self.ssh_config.get('timeout', 30),
                    allow_agent=False,
                    look_for_keys=False
                )
                
                logger.info(f"SSH连接成功: {self.ssh_config['username']}@{self.ssh_config['host']}:{self.ssh_config.get('port', 22)}")
                
                # 如果是Docker控制类型，检测是否需要sudo
                if self.control_type == 'docker':
                    self._detect_docker_sudo()
                
                return True
                
            except paramiko.AuthenticationException as e:
                logger.error(f"SSH认证失败: {e}")
                return False  # 认证失败不重试
                
            except (paramiko.SSHException, socket.error) as e:
                if attempt < max_retries - 1:
                    logger.warning(f"SSH连接失败，{retry_delay}秒后重试... ({attempt+1}/{max_retries}): {e}")
                    time.sleep(retry_delay)
                else:
                    logger.error(f"SSH连接失败，已达到最大重试次数: {e}")
                    return False
            
            except Exception as e:
                logger.error(f"SSH连接时发生未知错误: {e}")
                return False
        
        return False
    
    def _detect_docker_sudo(self):
        """
        检测Docker命令是否需要sudo
        
        策略：
        1. 先尝试不带sudo的docker命令
        2. 如果失败，再尝试带sudo的命令
        3. 记录结果供后续使用
        """
        if not self.ssh_client:
            logger.warning("SSH未连接，无法检测Docker权限")
            self.docker_needs_sudo = True  # 默认使用sudo
            return
        
        try:
            # 测试不带sudo的docker命令
            test_cmd = "docker ps > /dev/null 2>&1"
            result_no_sudo = self._execute_command(test_cmd, timeout=5)
            
            if result_no_sudo['success']:
                self.docker_needs_sudo = False
                logger.info(f"检测到Docker命令不需要sudo (用户: {self.ssh_config['username']})")
                return
            
            # 测试带sudo的docker命令
            test_cmd_sudo = "sudo docker ps > /dev/null 2>&1"
            result_sudo = self._execute_command(test_cmd_sudo, timeout=5)
            
            if result_sudo['success']:
                self.docker_needs_sudo = True
                logger.info(f"检测到Docker命令需要sudo (用户: {self.ssh_config['username']})")
                return
            
            # 两种方式都失败
            logger.warning(f"Docker权限检测失败，默认使用sudo。错误: {result_sudo['error']}")
            self.docker_needs_sudo = True
            
        except Exception as e:
            logger.warning(f"Docker权限检测异常，默认使用sudo: {e}")
            self.docker_needs_sudo = True
    
    def _get_docker_command(self, base_command: str) -> str:
        """
        根据权限检测结果构造Docker命令
        
        Args:
            base_command: 基础命令（不含sudo），如 "docker stop container_name"
        
        Returns:
            str: 完整命令
        """
        if self.docker_needs_sudo is None:
            # 如果没有检测过，默认不使用sudo（适用于root用户）
            logger.warning("Docker权限未检测，默认不使用sudo")
            return base_command
        
        if self.docker_needs_sudo:
            return f"sudo {base_command}"
        else:
            return base_command
    
    def stop_target(self) -> dict:
        """
        停止目标服务或容器
        
        Returns:
            dict: {
                'success': bool,
                'command': str,
                'output': str,
                'error': str
            }
        """
        if not self.ssh_client:
            return {
                'success': False,
                'command': '',
                'output': '',
                'error': 'SSH未连接'
            }
        
        # 构造停止命令
        if self.control_type == 'systemd':
            command = f"systemctl stop {self.control_target}"
        elif self.control_type == 'docker':
            command = self._get_docker_command(f"docker stop {self.control_target}")
        else:
            return {
                'success': False,
                'command': '',
                'output': '',
                'error': f'未知的控制类型: {self.control_type}'
            }
        
        return self._execute_command(command)
    
    def start_target(self) -> dict:
        """
        启动目标服务或容器
        
        Returns:
            dict: {
                'success': bool,
                'command': str,
                'output': str,
                'error': str
            }
        """
        if not self.ssh_client:
            return {
                'success': False,
                'command': '',
                'output': '',
                'error': 'SSH未连接'
            }
        
        # 构造启动命令
        if self.control_type == 'systemd':
            command = f"systemctl start {self.control_target}"
        elif self.control_type == 'docker':
            command = self._get_docker_command(f"docker start {self.control_target}")
        else:
            return {
                'success': False,
                'command': '',
                'output': '',
                'error': f'未知的控制类型: {self.control_type}'
            }
        
        return self._execute_command(command)
    
    def get_target_status(self) -> dict:
        """
        获取目标服务或容器的运行状态
        
        Returns:
            dict: {
                'success': bool,
                'is_running': bool,
                'status': str,
                'error': str
            }
        """
        if not self.ssh_client:
            return {
                'success': False,
                'is_running': False,
                'status': 'unknown',
                'error': 'SSH未连接'
            }
        
        try:
            if self.control_type == 'systemd':
                # 检查systemd服务状态
                command = f"systemctl is-active {self.control_target}"
                result = self._execute_command(command, timeout=10)
                
                # systemctl is-active 返回 "active" 或 "inactive"
                status = result['output'].strip().lower()
                is_running = status == 'active'
                
                return {
                    'success': True,
                    'is_running': is_running,
                    'status': status,
                    'error': ''
                }
                
            elif self.control_type == 'docker':
                # 检查docker容器状态
                base_cmd = f"docker inspect -f '{{{{.State.Running}}}}' {self.control_target}"
                command = self._get_docker_command(base_cmd)
                result = self._execute_command(command, timeout=10)
                
                if result['success']:
                    # docker inspect 返回 "true" 或 "false"
                    status = result['output'].strip().lower()
                    is_running = status == 'true'
                    
                    return {
                        'success': True,
                        'is_running': is_running,
                        'status': 'running' if is_running else 'stopped',
                        'error': ''
                    }
                else:
                    # 容器可能不存在
                    return {
                        'success': False,
                        'is_running': False,
                        'status': 'not_found',
                        'error': result['error']
                    }
            else:
                return {
                    'success': False,
                    'is_running': False,
                    'status': 'unknown',
                    'error': f'未知的控制类型: {self.control_type}'
                }
                
        except Exception as e:
            logger.error(f"获取目标状态失败: {e}")
            return {
                'success': False,
                'is_running': False,
                'status': 'unknown',
                'error': str(e)
            }
    
    def _execute_command(self, command: str, timeout: int = 30) -> dict:
        """
        执行SSH命令
        
        Args:
            command: 要执行的命令
            timeout: 命令执行超时（秒）
        
        Returns:
            dict: 执行结果
        """
        try:
            logger.debug(f"执行命令: {command}")
            
            stdin, stdout, stderr = self.ssh_client.exec_command(command, timeout=timeout)
            
            # 等待命令执行完成
            exit_status = stdout.channel.recv_exit_status()
            
            # 读取输出
            output = stdout.read().decode('utf-8', errors='ignore').strip()
            error = stderr.read().decode('utf-8', errors='ignore').strip()
            
            success = exit_status == 0
            
            if success:
                logger.debug(f"命令执行成功: {command}")
                if output:
                    logger.debug(f"输出: {output}")
            else:
                logger.warning(f"命令执行失败 (退出码: {exit_status}): {command}")
                if error:
                    logger.warning(f"错误: {error}")
            
            return {
                'success': success,
                'command': command,
                'output': output,
                'error': error,
                'exit_status': exit_status
            }
            
        except Exception as e:
            logger.error(f"执行命令时发生异常: {command}, 错误: {e}")
            return {
                'success': False,
                'command': command,
                'output': '',
                'error': str(e),
                'exit_status': -1
            }
    
    def close(self):
        """关闭SSH连接"""
        if self.ssh_client:
            try:
                self.ssh_client.close()
                logger.debug(f"SSH连接已关闭: {self.ssh_config['host']}")
            except Exception as e:
                logger.warning(f"关闭SSH连接时发生错误: {e}")
            finally:
                self.ssh_client = None
    
    def __enter__(self):
        """上下文管理器入口"""
        if self.connect():
            return self
        else:
            raise Exception("SSH连接失败")
    
    def __exit__(self, exc_type, exc_val, exc_tb):
        """上下文管理器出口"""
        self.close()
