#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
代理管理器模块
统一管理所有网络请求的代理配置
支持 HTTP、HTTPS、SOCKS4、SOCKS5 代理
"""

import requests
import logging
import time
from urllib.parse import urlparse
from typing import Dict, Optional, Tuple

logger = logging.getLogger('monitor.proxy')


class ProxyManager:
    """
    代理管理器 - 统一管理所有网络请求的代理配置
    
    功能：
    1. 自动从 config.json 读取代理配置
    2. 支持 HTTP/HTTPS/SOCKS4/SOCKS5 代理
    3. 自动检测 SOCKS 支持库
    4. 为 requests.Session 配置代理
    5. 代理健康检查
    """
    
    def __init__(self, proxy_config: Dict):
        """
        初始化代理管理器
        
        Args:
            proxy_config: 代理配置字典
            {
                "enabled": bool,
                "proxy_address": str,     # http://ip:port 或 socks5://ip:port
                "proxy_username": str,     # 可选
                "proxy_password": str      # 可选
            }
        """
        self.enabled = proxy_config.get('enabled', False)
        self.proxy_address = proxy_config.get('proxy_address', '')
        self.proxy_username = proxy_config.get('proxy_username', '')
        self.proxy_password = proxy_config.get('proxy_password', '')
        
        # 解析代理配置
        self.proxy_dict = None
        self.protocol = None
        self.is_socks = False
        
        if self.enabled and self.proxy_address:
            self._parse_and_build_proxy()
    
    def _parse_and_build_proxy(self):
        """解析并构建代理配置"""
        try:
            parsed = urlparse(self.proxy_address)
            self.protocol = parsed.scheme.lower()  # http, https, socks4, socks5
            
            if not self.protocol:
                logger.error(f"代理地址格式错误，缺少协议: {self.proxy_address}")
                self.enabled = False
                return
            
            # 检查是否为 SOCKS 代理
            self.is_socks = self.protocol in ['socks4', 'socks5']
            
            if self.is_socks:
                # 检查 SOCKS 支持
                if not self._check_socks_support():
                    logger.error("SOCKS 代理需要安装 pysocks 库")
                    logger.error("请运行: pip install pysocks")
                    logger.error("代理已禁用")
                    self.enabled = False
                    return
            
            # 构建完整的代理 URL（带认证）
            if self.proxy_username and self.proxy_password:
                # 构建带认证的代理 URL
                proxy_url = f"{self.protocol}://{self.proxy_username}:{self.proxy_password}@{parsed.netloc}"
            else:
                proxy_url = self.proxy_address
            
            # 构建代理字典
            self.proxy_dict = {
                'http': proxy_url,
                'https': proxy_url
            }
            
            logger.info(f"代理配置解析成功: {self.protocol}://{parsed.netloc}")
            
            # 如果有认证信息，不显示密码
            if self.proxy_username:
                logger.info(f"代理认证: 用户名={self.proxy_username}")
                
        except Exception as e:
            logger.error(f"解析代理配置失败: {e}")
            logger.error("代理已禁用")
            self.enabled = False
    
    def _check_socks_support(self) -> bool:
        """检查是否支持 SOCKS 代理"""
        try:
            import socks
            logger.debug("检测到 pysocks 库，SOCKS 代理支持已启用")
            return True
        except ImportError:
            logger.debug("未检测到 pysocks 库，SOCKS 代理不可用")
            return False
    
    def is_enabled(self) -> bool:
        """检查代理是否启用"""
        return self.enabled and self.proxy_dict is not None
    
    def get_proxies_dict(self) -> Optional[Dict[str, str]]:
        """
        获取代理配置字典
        
        Returns:
            代理字典，格式如：
            {'http': 'http://user:pass@host:port', 'https': '...'}
            或 None（未启用代理）
        """
        if not self.is_enabled():
            return None
        return self.proxy_dict.copy()
    
    def configure_session(self, session: requests.Session):
        """
        为 requests.Session 配置代理
        
        Args:
            session: requests.Session 对象
        """
        if not self.is_enabled():
            logger.debug("代理未启用，跳过配置")
            return
        
        try:
            session.proxies.update(self.proxy_dict)
            logger.debug(f"已为 Session 配置代理: {self.protocol}")
        except Exception as e:
            logger.error(f"配置 Session 代理失败: {e}")
            logger.error("代理已禁用")
            self.enabled = False
    
    def health_check(self, test_url: str = 'https://api.telegram.org', 
                    timeout: int = 15) -> Tuple[bool, str, float]:
        """
        代理健康检查
        
        Args:
            test_url: 测试 URL（默认使用 Telegram API）
            timeout: 超时时间（秒）
        
        Returns:
            (is_healthy, error_message, latency_ms)
        """
        if not self.is_enabled():
            return True, "代理未启用", 0.0
        
        logger.info(f"开始代理健康检查: {test_url}")
        
        try:
            start_time = time.time()
            response = requests.get(
                test_url,
                proxies=self.proxy_dict,
                timeout=timeout
            )
            latency = (time.time() - start_time) * 1000  # 转换为毫秒
            
            if response.status_code == 200:
                logger.info(f"✅ 代理健康检查成功，延迟: {latency:.1f}ms")
                logger.info(f"代理可以正常访问 Telegram API")
                return True, "", latency
            else:
                error_msg = f"HTTP {response.status_code}"
                logger.error(f"❌ 代理健康检查失败: {error_msg}")
                logger.error("代理已禁用")
                self.enabled = False
                return False, error_msg, latency
                
        except requests.exceptions.ProxyError as e:
            error_msg = f"代理连接错误: {str(e)}"
            logger.error(f"❌ {error_msg}")
            logger.error("代理已禁用")
            self.enabled = False
            return False, error_msg, 0.0
            
        except requests.exceptions.ConnectTimeout as e:
            error_msg = "代理连接超时"
            logger.error(f"❌ {error_msg}")
            logger.error("代理已禁用")
            self.enabled = False
            return False, error_msg, 0.0
            
        except requests.exceptions.Timeout as e:
            error_msg = "代理请求超时"
            logger.error(f"❌ {error_msg}")
            logger.error("代理已禁用")
            self.enabled = False
            return False, error_msg, 0.0
            
        except Exception as e:
            error_msg = f"代理检查异常: {str(e)}"
            logger.error(f"❌ {error_msg}")
            logger.error("代理已禁用")
            self.enabled = False
            return False, error_msg, 0.0
    
    def get_info(self) -> Dict[str, any]:
        """获取代理信息（用于显示）"""
        if not self.is_enabled():
            return {'enabled': False}
        
        try:
            parsed = urlparse(self.proxy_address)
            return {
                'enabled': True,
                'protocol': self.protocol,
                'host': parsed.hostname,
                'port': parsed.port,
                'is_socks': self.is_socks,
                'has_auth': bool(self.proxy_username)
            }
        except:
            return {'enabled': False}


def create_proxy_manager(config: Dict) -> ProxyManager:
    """
    创建代理管理器（工厂函数）
    
    Args:
        config: 完整的配置字典
    
    Returns:
        ProxyManager 实例
    """
    proxy_config = config.get('proxy', {})
    return ProxyManager(proxy_config)

