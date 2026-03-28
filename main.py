#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Netcup Traffic Monitor - 主程序
统一管理监控、Web服务和Telegram机器人模块
"""

import os
import sys
import time
import signal
import threading
from typing import Optional
import logging

# 添加模块路径
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from modules.shared import initialize_shared_components, event_manager, LogManager
import modules.shared
from modules.monitor import MonitorModule
from modules.web_server import WebServerModule
from modules.telegram_bot import TelegramBotModule

# 设置主程序日志
logger = LogManager.setup_module_logger('main')


class NetcupMonitorMain:
    """Netcup监控器主程序"""
    
    def __init__(self, config_path: str = 'config.json'):
        self.config_path = config_path
        self.config = None
        
        # 模块实例
        self.monitor_module: Optional[MonitorModule] = None
        self.web_module: Optional[WebServerModule] = None
        self.telegram_module: Optional[TelegramBotModule] = None
        
        # 运行状态
        self.running = False
        self.shutdown_event = threading.Event()
        
        # 注册信号处理器
        self._setup_signal_handlers()
        
        logger.info("Netcup监控器主程序初始化完成")
    
    def _setup_signal_handlers(self):
        """设置信号处理器"""
        def signal_handler(signum, frame):
            logger.info(f"收到信号 {signum}，开始关闭程序...")
            self.shutdown()
        
        signal.signal(signal.SIGINT, signal_handler)
        signal.signal(signal.SIGTERM, signal_handler)
    
    def initialize(self) -> bool:
        """初始化所有组件"""
        try:
            logger.info("开始初始化组件...")
            
            # 初始化共享组件
            if not initialize_shared_components(self.config_path):
                logger.error("共享组件初始化失败")
                return False
            
            # 获取配置
            if modules.shared.config_manager is None:
                logger.error("配置管理器未初始化")
                return False
            self.config = modules.shared.config_manager.config
            logger.info("配置文件加载成功")
            
            return True
            
        except Exception as e:
            logger.error(f"初始化失败: {e}")
            return False
    
    def start_monitor_module(self) -> bool:
        """启动监控模块"""
        try:
            logger.info("正在启动监控模块...")
            self.monitor_module = MonitorModule(self.config)
            self.monitor_module.start()
            logger.info("✅ 监控模块启动成功")
            return True
        except Exception as e:
            logger.error(f"❌ 监控模块启动失败: {e}")
            return False
    
    def start_web_module(self) -> bool:
        """启动Web服务模块"""
        try:
            logger.info("正在启动Web服务模块...")
            
            # 检查Flask是否可用
            try:
                import flask
            except ImportError:
                logger.error("Flask未安装，跳过Web服务模块")
                return True  # 不是致命错误，继续运行其他模块
            
            self.web_module = WebServerModule(self.config, self.monitor_module, self.config_path)
            
            # 从配置获取端口，默认4949
            web_config = self.config.get('web', {})
            port = web_config.get('port', 4949)
            
            self.web_module.start(port=port)
            logger.info("✅ Web服务模块启动成功")
            return True
            
        except Exception as e:
            logger.error(f"❌ Web服务模块启动失败: {e}")
            return False
    
    def start_telegram_module(self) -> bool:
        """启动Telegram机器人模块"""
        try:
            # 检查是否启用Telegram功能
            notifications_config = self.config.get('notifications', {})
            telegram_config = notifications_config.get('telegram', {})
            
            if not telegram_config.get('enabled', False):
                logger.info("Telegram功能未启用，跳过Telegram模块")
                return True
            
            logger.info("正在启动Telegram机器人模块...")
            
            # 检查pyTelegramBotAPI是否可用
            try:
                import telebot
            except ImportError:
                logger.error("pyTelegramBotAPI未安装，跳过Telegram模块")
                return True  # 不是致命错误，继续运行其他模块
            
            # 将telegram配置传递给模块
            config_with_telegram = self.config.copy()
            config_with_telegram['telegram'] = telegram_config
            
            self.telegram_module = TelegramBotModule(config_with_telegram, self.monitor_module)
            self.telegram_module.start()
            logger.info("✅ Telegram机器人模块启动成功")
            return True
            
        except Exception as e:
            logger.error(f"❌ Telegram机器人模块启动失败: {e}")
            return False
    
    def start_all_modules(self) -> bool:
        """按顺序启动所有模块"""
        logger.info("开始启动所有模块...")
        
        # 1. 启动监控模块（必须成功）
        if not self.start_monitor_module():
            logger.error("监控模块启动失败，程序退出")
            return False
        
        # 等待监控模块稳定
        time.sleep(2)
        
        # 2. 启动Web服务模块
        if not self.start_web_module():
            logger.error("Web服务模块启动失败，程序退出")
            return False
        
        # 3. 启动Telegram机器人模块
        if not self.start_telegram_module():
            logger.error("Telegram机器人模块启动失败，程序退出")
            return False
        
        logger.info("🎉 所有模块启动完成")
        return True
    
    def monitor_modules(self):
        """监控模块运行状态"""
        logger.info("开始监控模块状态...")
        
        while self.running and not event_manager.is_shutdown_requested():
            try:
                # 检查监控模块状态
                if self.monitor_module and not self.monitor_module.running:
                    logger.error("监控模块异常停止，触发程序关闭")
                    event_manager.trigger_shutdown()
                    break
                
                # 检查Web模块状态
                if self.web_module and not self.web_module.is_running():
                    logger.warning("Web服务模块异常停止")
                    # Web模块停止不是致命错误，记录警告即可
                
                # 检查Telegram模块状态
                if self.telegram_module and not self.telegram_module.running:
                    logger.warning("Telegram机器人模块异常停止")
                    # Telegram模块停止不是致命错误，记录警告即可
                
                # 检查是否收到关闭信号
                if event_manager.is_shutdown_requested():
                    logger.info("收到关闭信号，开始停止程序")
                    break
                
                time.sleep(5)  # 每5秒检查一次
                
            except Exception as e:
                logger.error(f"模块监控出错: {e}")
                time.sleep(5)
    
    def stop_all_modules(self):
        """停止所有模块"""
        logger.info("开始停止所有模块...")
        
        # 停止Telegram模块
        if self.telegram_module:
            try:
                self.telegram_module.stop()
                logger.info("Telegram机器人模块已停止")
            except Exception as e:
                logger.error(f"停止Telegram机器人模块失败: {e}")
        
        # 停止Web模块
        if self.web_module:
            try:
                self.web_module.stop()
                logger.info("Web服务模块已停止")
            except Exception as e:
                logger.error(f"停止Web服务模块失败: {e}")
        
        # 停止监控模块
        if self.monitor_module:
            try:
                self.monitor_module.stop()
                logger.info("监控模块已停止")
            except Exception as e:
                logger.error(f"停止监控模块失败: {e}")
        
        logger.info("所有模块已停止")
    
    def run(self):
        """运行主程序"""
        try:
            logger.info("🚀 Netcup流量监控器启动")
            
            # 初始化组件
            if not self.initialize():
                logger.error("初始化失败，程序退出")
                return False
            
            # 启动所有模块
            if not self.start_all_modules():
                logger.error("模块启动失败，程序退出")
                return False
            
            self.running = True
            
            # 发送启动通知
            self._send_startup_notification()
            
            # 智能等待监控模块收集初始数据
            self._wait_for_initial_data()
            
            # 发送初始全局状态通知
            self._send_initial_status_notification()
            
            # 监控模块状态
            self.monitor_modules()
            
            return True
            
        except KeyboardInterrupt:
            logger.info("收到中断信号，正在关闭...")
        except Exception as e:
            logger.error(f"程序运行时发生错误: {e}")
            return False
        finally:
            self.shutdown()
    
    def shutdown(self):
        """关闭程序"""
        if not self.running:
            return
        
        logger.info("开始关闭程序...")
        self.running = False
        
        # 触发关闭事件
        event_manager.trigger_shutdown()
        
        # 停止所有模块
        self.stop_all_modules()
        
        # 等待一段时间确保所有线程结束
        time.sleep(2)
        
        logger.info("程序已关闭")
    
    def _send_startup_notification(self):
        """发送启动通知"""
        try:
            if self.telegram_module and self.telegram_module.notification_manager:
                # 构建启动消息
                message = """🚀 <b>Netcup监控器启动</b>

📊 系统状态: 正常运行
⏰ 启动时间: """ + time.strftime('%Y-%m-%d %H:%M:%S')
                
                # 发送通知
                if self.telegram_module.notification_manager.telegram_notifier:
                    self.telegram_module.notification_manager.telegram_notifier.send_message(message)
                
                logger.info("启动通知已发送")
        except Exception as e:
            logger.warning(f"发送启动通知失败: {e}")
    
    def _wait_for_initial_data(self):
        """智能等待监控模块收集初始数据"""
        max_wait_time = 30  # 最大等待30秒
        check_interval = 2  # 每2秒检查一次
        waited_time = 0
        
        logger.info("等待监控模块收集初始数据...")
        
        while waited_time < max_wait_time:
            if self.monitor_module:
                current_status = self.monitor_module.get_current_status()
                if current_status:
                    logger.info(f"监控数据已就绪，等待时间: {waited_time}秒")
                    return
            
            time.sleep(check_interval)
            waited_time += check_interval
            
        logger.warning(f"等待监控数据超时({max_wait_time}秒)，继续启动流程")
    
    def _send_initial_status_notification(self):
        """发送初始全局状态通知"""
        try:
            if self.monitor_module and self.telegram_module and self.telegram_module.notification_manager:
                # 获取当前服务器状态
                current_status = self.monitor_module.get_current_status()
                
                if current_status:
                    # 发送全局状态通知
                    self.telegram_module.notification_manager.send_global_status_notification(
                        current_status, "startup"
                    )
                    logger.info("初始全局状态通知已发送")
                else:
                    logger.warning("无法获取服务器状态，跳过初始状态通知")
        except Exception as e:
            logger.warning(f"发送初始状态通知失败: {e}")


def main():
    """主函数"""
    try:
        # 检查配置文件
        config_path = 'config.json'
        if not os.path.exists(config_path):
            print(f"❌ 配置文件 {config_path} 不存在")
            print("请参考 config.json.example 创建配置文件")
            return 1
        
        # 创建并运行主程序
        monitor = NetcupMonitorMain(config_path)
        success = monitor.run()
        
        return 0 if success else 1
        
    except Exception as e:
        print(f"❌ 程序启动失败: {e}")
        return 1


if __name__ == '__main__':
    sys.exit(main())
