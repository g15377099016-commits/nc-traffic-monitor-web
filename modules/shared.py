#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
共享通信模块 - 负责模块间通信和数据文件安全访问
"""

import os
import json
import threading
import queue
import time
import fcntl
import logging
from typing import Dict, Any, Optional
from datetime import datetime

logger = logging.getLogger(__name__)


class EventManager:
    """事件管理器 - 负责模块间事件通知"""
    
    def __init__(self):
        self.refresh_queue = queue.Queue()
        self.whitelist_change_event = threading.Event()
        self.shutdown_event = threading.Event()
        self._lock = threading.Lock()
        
    def trigger_refresh(self, source: str = "unknown"):
        """触发状态刷新请求"""
        try:
            refresh_request = {
                "action": "refresh",
                "source": source,
                "timestamp": time.time()
            }
            self.refresh_queue.put(refresh_request, timeout=1)
            logger.info(f"触发状态刷新请求，来源: {source}")
            return True
        except queue.Full:
            logger.warning("刷新请求队列已满，跳过本次请求")
            return False
    
    def wait_for_refresh_request(self, timeout: float = 1.0) -> Optional[Dict]:
        """等待刷新请求"""
        try:
            return self.refresh_queue.get(timeout=timeout)
        except queue.Empty:
            return None
    
    def notify_whitelist_change(self):
        """通知白名单发生变化"""
        with self._lock:
            self.whitelist_change_event.set()
            logger.info("白名单变化事件已触发")
    
    def wait_for_whitelist_change(self, timeout: float = 1.0) -> bool:
        """等待白名单变化事件"""
        return self.whitelist_change_event.wait(timeout)
    
    def clear_whitelist_change_event(self):
        """清除白名单变化事件"""
        with self._lock:
            self.whitelist_change_event.clear()
    
    def trigger_shutdown(self):
        """触发程序关闭"""
        self.shutdown_event.set()
        logger.info("程序关闭事件已触发")
    
    def is_shutdown_requested(self) -> bool:
        """检查是否请求关闭"""
        return self.shutdown_event.is_set()


class SafeFileManager:
    """安全文件管理器 - 提供带锁的文件读写操作"""
    
    @staticmethod
    def read_json_with_lock(filepath: str, default_value: Any = None) -> Any:
        """使用文件锁安全读取JSON文件"""
        try:
            if not os.path.exists(filepath):
                logger.warning(f"文件不存在: {filepath}")
                return default_value
                
            with open(filepath, 'r', encoding='utf-8') as f:
                fcntl.flock(f.fileno(), fcntl.LOCK_SH)  # 共享锁
                data = json.load(f)
                logger.debug(f"成功读取文件: {filepath}")
                return data
        except Exception as e:
            logger.error(f"读取文件失败 {filepath}: {e}")
            return default_value
    
    @staticmethod
    def write_json_with_lock(filepath: str, data: Any) -> bool:
        """使用文件锁安全写入JSON文件"""
        try:
            # 确保目录存在
            os.makedirs(os.path.dirname(filepath), exist_ok=True)
            
            with open(filepath, 'w', encoding='utf-8') as f:
                fcntl.flock(f.fileno(), fcntl.LOCK_EX)  # 排他锁
                json.dump(data, f, ensure_ascii=False, indent=2)
                logger.debug(f"成功写入文件: {filepath}")
                return True
        except Exception as e:
            logger.error(f"写入文件失败 {filepath}: {e}")
            return False
    
    @staticmethod
    def get_file_mtime(filepath: str) -> float:
        """获取文件修改时间"""
        try:
            return os.path.getmtime(filepath)
        except OSError:
            return 0.0


class ConfigManager:
    """配置管理器 - 统一管理配置文件"""
    
    def __init__(self, config_path: str = 'config.json'):
        self.config_path = config_path
        self.config = self.load_config()
        
    def load_config(self) -> Dict:
        """加载配置文件"""
        config = SafeFileManager.read_json_with_lock(self.config_path, {})
        if not config:
            raise ValueError(f"无法加载配置文件: {self.config_path}")
        
        # 验证必要的配置项
        self._validate_config(config)
        return config

    def reload_config(self) -> Dict:
        """重新加载配置文件"""
        self.config = self.load_config()
        return self.config

    def save_config(self, config: Dict) -> bool:
        """保存配置文件并更新内存中的配置"""
        self._validate_config(config)
        success = SafeFileManager.write_json_with_lock(self.config_path, config)
        if success:
            self.config = config
        return success
    
    def _validate_config(self, config: Dict):
        """验证配置文件结构"""
        required_sections = ['monitoring', 'accounts', 'notifications']
        for section in required_sections:
            if section not in config:
                raise ValueError(f"配置文件缺少必要部分: {section}")
        
        # 检查Web配置，如果不存在则使用默认值
        if 'web' not in config:
            config['web'] = {
                'username': 'admin',
                'password': 'password'
            }
            logger.warning("配置文件中未找到web配置，使用默认值")
    
    def get_monitoring_config(self) -> Dict:
        """获取监控配置"""
        return self.config.get('monitoring', {})
    
    def get_accounts_config(self) -> list:
        """获取账户配置"""
        return self.config.get('accounts', [])
    
    def get_notifications_config(self) -> Dict:
        """获取通知配置"""
        return self.config.get('notifications', {})
    
    def get_web_config(self) -> Dict:
        """获取Web配置"""
        return self.config.get('web', {'username': 'admin', 'password': 'password'})


class LogManager:
    """日志管理器 - 为不同模块设置独立的日志文件"""
    
    @staticmethod
    def setup_module_logger(module_name: str, log_level: str = 'INFO') -> logging.Logger:
        """为模块设置独立的日志记录器"""
        logger = logging.getLogger(module_name)
        logger.setLevel(getattr(logging, log_level.upper(), logging.INFO))
        
        # 清除现有处理器
        logger.handlers.clear()
        
        # 日志格式
        formatter = logging.Formatter('%(asctime)s - %(name)s - %(levelname)s - %(message)s')
        
        # 控制台处理器
        console_handler = logging.StreamHandler()
        console_handler.setLevel(logging.INFO)
        console_handler.setFormatter(formatter)
        logger.addHandler(console_handler)
        
        # 文件处理器
        try:
            os.makedirs('data', exist_ok=True)
            log_file = f'data/{module_name}.log'
            file_handler = logging.FileHandler(log_file, encoding='utf-8')
            file_handler.setLevel(logging.DEBUG)
            file_handler.setFormatter(formatter)
            logger.addHandler(file_handler)
            logger.info(f"日志文件创建成功: {log_file}")
        except (PermissionError, OSError) as e:
            logger.warning(f"无法创建日志文件: {e}")
        
        return logger


# 全局事件管理器实例
event_manager = EventManager()

# 全局配置管理器实例
config_manager = None

def initialize_shared_components(config_path: str = 'config.json'):
    """初始化共享组件"""
    global config_manager
    try:
        config_manager = ConfigManager(config_path)
        print("共享组件初始化成功")  # 使用print而不是logger，因为logger可能还没初始化
        return True
    except Exception as e:
        print(f"共享组件初始化失败: {e}")
        return False
