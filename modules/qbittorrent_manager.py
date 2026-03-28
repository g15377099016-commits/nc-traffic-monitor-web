#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
qBittorrent管理模块
用于连接qBittorrent WebUI API，执行种子删除等操作
"""

import requests
import json
import time
from typing import List, Dict, Optional, Tuple
from urllib.parse import urljoin
from .shared import LogManager

# 创建日志管理器
logger = LogManager.setup_module_logger('qbittorrent')

class QBittorrentManager:
    """qBittorrent WebUI API管理器"""
    
    def __init__(self, qb_url: str, username: str, password: str, proxy_manager=None):
        """
        初始化qBittorrent管理器
        
        Args:
            qb_url: qBittorrent WebUI地址 (如: http://192.168.1.100:8080)
            username: 登录用户名
            password: 登录密码
            proxy_manager: 代理管理器（可选）
        """
        self.qb_url = qb_url.rstrip('/')  # 移除末尾斜杠
        self.username = username
        self.password = password
        self.session = requests.Session()
        self.session.timeout = 30
        
        # 配置代理
        if proxy_manager and proxy_manager.is_enabled():
            proxy_manager.configure_session(self.session)
            logger.debug(f"qBittorrent管理器已配置代理")
        
        self.is_logged_in = False
        
        logger.info(f"初始化qBittorrent管理器: {self.qb_url}")
    
    def login(self) -> bool:
        """
        登录qBittorrent WebUI
        
        Returns:
            bool: 登录是否成功
        """
        try:
            login_url = urljoin(self.qb_url, '/api/v2/auth/login')
            
            login_data = {
                'username': self.username,
                'password': self.password
            }
            
            logger.debug(f"尝试登录qBittorrent: {login_url}")
            response = self.session.post(login_url, data=login_data)
            
            if response.status_code == 200:
                response_text = response.text.strip()
                if response_text == 'Ok.':
                    self.is_logged_in = True
                    logger.info("qBittorrent登录成功")
                    return True
                else:
                    logger.error(f"qBittorrent登录失败: {response_text}")
                    return False
            else:
                logger.error(f"qBittorrent登录请求失败: HTTP {response.status_code}")
                return False
                
        except requests.exceptions.RequestException as e:
            logger.error(f"qBittorrent登录网络错误: {e}")
            return False
        except Exception as e:
            logger.error(f"qBittorrent登录异常: {e}")
            return False
    
    def get_torrents(self) -> Optional[List[Dict]]:
        """
        获取所有种子列表
        
        Returns:
            List[Dict]: 种子列表，每个种子包含hash、name、category等信息
            None: 获取失败
        """
        if not self.is_logged_in:
            logger.error("未登录qBittorrent，无法获取种子列表")
            return None
        
        try:
            torrents_url = urljoin(self.qb_url, '/api/v2/torrents/info')
            
            logger.debug("获取qBittorrent种子列表")
            response = self.session.get(torrents_url)
            
            if response.status_code == 200:
                torrents = response.json()
                logger.info(f"成功获取 {len(torrents)} 个种子信息")
                return torrents
            else:
                logger.error(f"获取种子列表失败: HTTP {response.status_code}")
                return None
                
        except requests.exceptions.RequestException as e:
            logger.error(f"获取种子列表网络错误: {e}")
            return None
        except json.JSONDecodeError as e:
            logger.error(f"解析种子列表JSON失败: {e}")
            return None
        except Exception as e:
            logger.error(f"获取种子列表异常: {e}")
            return None
    
    def get_torrent_properties(self, hash: str) -> Optional[Dict]:
        """
        获取种子属性
        
        API: GET /api/v2/torrents/properties?hash={hash}
        
        Args:
            hash: 种子hash值
        
        Returns:
            Dict: 种子属性，包含 save_path, content_path, name 等
            None: 获取失败
        """
        if not self.is_logged_in:
            logger.error("未登录qBittorrent，无法获取种子属性")
            return None
        
        try:
            properties_url = urljoin(self.qb_url, f'/api/v2/torrents/properties?hash={hash}')
            
            logger.debug(f"获取种子属性: {hash}")
            response = self.session.get(properties_url)
            
            if response.status_code == 200:
                properties = response.json()
                logger.debug(f"成功获取种子 {hash} 的属性信息")
                return properties
            else:
                logger.error(f"获取种子属性失败: HTTP {response.status_code}")
                return None
                
        except requests.exceptions.RequestException as e:
            logger.error(f"获取种子属性网络错误: {e}")
            return None
        except json.JSONDecodeError as e:
            logger.error(f"解析种子属性JSON失败: {e}")
            return None
        except Exception as e:
            logger.error(f"获取种子属性异常: {e}")
            return None
    
    def _build_torrent_file_path(self, torrent_info: Dict) -> Optional[str]:
        """
        构建种子的完整文件路径
        
        Args:
            torrent_info: 种子信息字典（可从 get_torrents 或 get_torrent_properties 获取）
        
        Returns:
            str: 完整文件路径
            None: 无法构建路径
        """
        try:
            # 优先使用 content_path（如果存在且有效）
            content_path = torrent_info.get('content_path') or ''
            if isinstance(content_path, str) and content_path.strip():
                logger.debug(f"使用 content_path: {content_path}")
                return content_path.strip()
            
            # 否则使用 save_path + name
            save_path = torrent_info.get('save_path') or ''
            name = torrent_info.get('name') or ''
            
            if isinstance(save_path, str) and isinstance(name, str):
                if save_path.strip() and name.strip():
                    # 确保路径正确拼接
                    save_path = save_path.rstrip('/')
                    file_path = f"{save_path}/{name}"
                    logger.debug(f"使用 save_path + name: {file_path}")
                    return file_path
            
            logger.warning("无法构建文件路径：缺少必要的路径信息")
            logger.debug(f"  content_path: {repr(torrent_info.get('content_path'))}")
            logger.debug(f"  save_path: {repr(torrent_info.get('save_path'))}")
            logger.debug(f"  name: {repr(torrent_info.get('name'))}")
            return None
            
        except Exception as e:
            logger.error(f"构建文件路径异常: {e}")
            return None
    
    def _create_ssh_connection(self, ssh_config: Dict):
        """
        创建SSH连接
        
        Args:
            ssh_config: SSH配置 {host, port, username, password, timeout}
        
        Returns:
            paramiko.SSHClient: SSH客户端对象
        
        Raises:
            Exception: 连接失败时抛出异常
        """
        try:
            import paramiko
            
            ssh_client = paramiko.SSHClient()
            ssh_client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
            
            ssh_client.connect(
                hostname=ssh_config['host'],
                port=ssh_config.get('port', 22),
                username=ssh_config['username'],
                password=ssh_config['password'],
                timeout=ssh_config.get('timeout', 30),
                allow_agent=False,
                look_for_keys=False
            )
            
            logger.debug(f"SSH连接成功: {ssh_config['host']}:{ssh_config.get('port', 22)}")
            return ssh_client
            
        except Exception as e:
            logger.error(f"创建SSH连接失败 {ssh_config['host']}:{ssh_config.get('port', 22)} - {e}")
            raise
    
    def _convert_container_path_to_host_path(
        self, 
        container_path: str, 
        path_mapping: Dict[str, str]
    ) -> str:
        """
        将容器内路径转换为宿主机路径
        
        Args:
            container_path: 容器内路径（从 qBittorrent API 获取）
            path_mapping: 路径映射配置
        
        Returns:
            str: 宿主机路径
        
        示例：
            container_path: /downloads1/movie.mkv
            path_mapping: {"/downloads1": "/volume1/Media/Movies"}
            返回: /volume1/Media/Movies/movie.mkv
        """
        # 如果 path_mapping 为空，直接返回原路径
        if not path_mapping:
            logger.debug(f"path_mapping 为空，使用原路径: {container_path}")
            return container_path
        
        try:
            # 按照键的长度降序排序（最长匹配优先）
            sorted_mappings = sorted(
                path_mapping.items(), 
                key=lambda x: len(x[0]), 
                reverse=True
            )
            
            # 遍历找到匹配的容器路径前缀
            for container_prefix, host_prefix in sorted_mappings:
                # 确保前缀匹配（注意路径分隔符）
                if container_path.startswith(container_prefix):
                    # 确保是完整路径组件的匹配，而不是部分匹配
                    # 例如：/downloads1 应该匹配 /downloads1/file，但不应匹配 /downloads10/file
                    if (len(container_path) == len(container_prefix) or 
                        container_path[len(container_prefix)] == '/'):
                        
                        # 获取相对路径部分
                        relative_path = container_path[len(container_prefix):].lstrip('/')
                        
                        # 构建宿主机路径
                        host_prefix = host_prefix.rstrip('/')
                        if relative_path:
                            host_path = f"{host_prefix}/{relative_path}"
                        else:
                            host_path = host_prefix
                        
                        logger.info(f"路径转换: {container_path} -> {host_path}")
                        logger.debug(f"使用映射: {container_prefix} -> {host_prefix}")
                        return host_path
            
            # 未找到匹配的映射关系
            logger.warning(f"未找到匹配的路径映射: {container_path}")
            logger.warning(f"使用原路径进行操作: {container_path}")
            return container_path
            
        except Exception as e:
            logger.error(f"路径转换异常: {e}，使用原路径")
            return container_path
    
    def _check_file_exists_via_ssh(self, ssh_client, file_path: str) -> bool:
        """
        通过已建立的SSH连接检查文件是否存在
        
        Args:
            ssh_client: 已建立的SSH客户端对象
            file_path: 文件路径
        
        Returns:
            bool: True表示文件存在，False表示不存在或检查失败
        """
        try:
            # 执行检查命令（支持文件和目录）
            command = f'test -e "{file_path}" && echo "exists" || echo "not_exists"'
            stdin, stdout, stderr = ssh_client.exec_command(command, timeout=10)
            
            output = stdout.read().decode('utf-8').strip()
            
            exists = (output == 'exists')
            logger.debug(f"文件存在性检查: {file_path} -> {'存在' if exists else '不存在'}")
            return exists
            
        except Exception as e:
            logger.error(f"SSH检查文件存在性失败: {e}")
            return False
    
    def _delete_file_via_ssh(self, ssh_client, file_path: str) -> Tuple[bool, str]:
        """
        通过已建立的SSH连接删除文件或目录
        
        Args:
            ssh_client: 已建立的SSH客户端对象
            file_path: 文件路径
        
        Returns:
            Tuple[bool, str]: (是否成功, 错误信息)
        """
        try:
            # 执行删除命令
            command = f'rm -rf "{file_path}"'
            logger.info(f"执行SSH删除命令: {command}")
            
            stdin, stdout, stderr = ssh_client.exec_command(command, timeout=30)
            
            # 获取返回码
            exit_status = stdout.channel.recv_exit_status()
            error_output = stderr.read().decode('utf-8').strip()
            
            if exit_status == 0:
                logger.info(f"SSH删除成功: {file_path}")
                return True, ""
            else:
                error_msg = f"删除命令返回非零状态码 {exit_status}: {error_output}"
                logger.error(f"SSH删除失败: {error_msg}")
                return False, error_msg
            
        except Exception as e:
            error_msg = f"SSH删除异常: {str(e)}"
            logger.error(error_msg)
            return False, error_msg
    
    def verify_and_cleanup_files(
        self, 
        file_deletion_records: List[Dict],
        ssh_config: Optional[Dict] = None,
        path_mapping: Optional[Dict[str, str]] = None
    ) -> Dict:
        """
        验证文件是否被删除，如果未删除则通过SSH删除
        
        使用长连接优化：建立一次SSH连接，复用该连接处理所有文件，最后才关闭
        
        Args:
            file_deletion_records: 文件删除记录列表，每个记录包含：
                {
                    'hash': '种子hash',
                    'name': '种子名称',
                    'file_path': '完整文件路径',
                    'category': '分类'
                }
            ssh_config: SSH配置，如果为None则跳过验证
            path_mapping: 路径映射配置（Docker 部署时需要）
        
        Returns:
            Dict: {
                'total': 总文件数,
                'path_converted': 路径转换成功数,
                'verified_deleted': 确认已删除数,
                'manually_deleted': 手动删除数,
                'failed': 删除失败数,
                'failed_files': [失败文件列表]
            }
        """
        result = {
            'total': len(file_deletion_records),
            'path_converted': 0,
            'verified_deleted': 0,
            'manually_deleted': 0,
            'failed': 0,
            'failed_files': []
        }
        
        # 如果没有SSH配置，记录警告并返回
        if not ssh_config:
            logger.warning("未提供SSH配置，跳过文件删除验证")
            return result
        
        if not file_deletion_records:
            logger.info("没有需要验证的文件")
            return result
        
        logger.info(f"开始验证 {len(file_deletion_records)} 个文件的删除情况")
        
        # 等待文件系统完成删除操作
        logger.info("等待3秒让文件系统完成删除操作...")
        time.sleep(3)
        
        # 【优化】建立一次SSH连接，复用该连接处理所有文件
        ssh_client = None
        try:
            logger.info(f"建立SSH连接: {ssh_config['host']}:{ssh_config.get('port', 22)}")
            ssh_client = self._create_ssh_connection(ssh_config)
            logger.info("SSH连接建立成功，开始处理文件...")
            
            # 遍历每个文件记录，复用同一个SSH连接
            for record in file_deletion_records:
                hash_value = record.get('hash', '')
                name = record.get('name', '未知')
                container_path = record.get('file_path', '')
                category = record.get('category', '')
                
                try:
                    # 路径转换（如果需要）
                    host_path = self._convert_container_path_to_host_path(
                        container_path, 
                        path_mapping or {}
                    )
                    
                    if host_path != container_path:
                        result['path_converted'] += 1
                    
                    # 检查文件是否存在（复用SSH连接）
                    logger.debug(f"检查文件是否存在: {host_path}")
                    file_exists = self._check_file_exists_via_ssh(ssh_client, host_path)
                    
                    if not file_exists:
                        # 文件已删除
                        result['verified_deleted'] += 1
                        logger.info(f"✓ 文件已删除: {name}")
                    else:
                        # 文件仍存在，尝试手动删除
                        logger.warning(f"✗ 文件仍存在，尝试手动删除: {name}")
                        logger.warning(f"  路径: {host_path}")
                        
                        # 删除文件（复用SSH连接）
                        success, error_msg = self._delete_file_via_ssh(ssh_client, host_path)
                        
                        if success:
                            # 删除后再次确认（复用SSH连接）
                            time.sleep(1)
                            still_exists = self._check_file_exists_via_ssh(ssh_client, host_path)
                            
                            if not still_exists:
                                result['manually_deleted'] += 1
                                logger.info(f"✓ 手动删除成功: {name}")
                            else:
                                result['failed'] += 1
                                result['failed_files'].append({
                                    'hash': hash_value,
                                    'name': name,
                                    'file_path': host_path,
                                    'category': category,
                                    'reason': '删除后文件仍存在'
                                })
                                logger.error(f"✗ 手动删除失败（文件仍存在）: {name}")
                        else:
                            result['failed'] += 1
                            result['failed_files'].append({
                                'hash': hash_value,
                                'name': name,
                                'file_path': host_path,
                                'category': category,
                                'reason': error_msg
                            })
                            logger.error(f"✗ 手动删除失败: {name}, 原因: {error_msg}")
                    
                except Exception as e:
                    result['failed'] += 1
                    result['failed_files'].append({
                        'hash': hash_value,
                        'name': name,
                        'file_path': container_path,
                        'category': category,
                        'reason': f'验证过程异常: {str(e)}'
                    })
                    logger.error(f"✗ 文件验证异常: {name}, {e}")
        
        except Exception as e:
            # SSH连接创建失败
            logger.error(f"创建SSH连接失败: {e}")
            logger.error("所有文件验证操作将被跳过")
            # 将所有文件标记为失败
            for record in file_deletion_records:
                result['failed'] += 1
                result['failed_files'].append({
                    'hash': record.get('hash', ''),
                    'name': record.get('name', '未知'),
                    'file_path': record.get('file_path', ''),
                    'category': record.get('category', ''),
                    'reason': f'SSH连接失败: {str(e)}'
                })
        
        finally:
            # 关闭SSH连接
            if ssh_client:
                try:
                    ssh_client.close()
                    logger.info("SSH连接已关闭")
                except Exception as e:
                    logger.warning(f"关闭SSH连接时出错: {e}")
        
        # 输出统计信息
        logger.info(f"文件删除验证完成:")
        logger.info(f"  总数: {result['total']}")
        logger.info(f"  路径转换: {result['path_converted']}")
        logger.info(f"  已删除: {result['verified_deleted']}")
        logger.info(f"  手动删除: {result['manually_deleted']}")
        logger.info(f"  失败: {result['failed']}")
        
        return result
    
    def delete_torrents(self, hashes: List[str], delete_files: bool = True) -> bool:
        """
        批量删除种子
        
        Args:
            hashes: 要删除的种子hash列表
            delete_files: 是否同时删除下载的文件
            
        Returns:
            bool: 删除是否成功
        """
        if not self.is_logged_in:
            logger.error("未登录qBittorrent，无法删除种子")
            return False
        
        if not hashes:
            logger.warning("没有提供要删除的种子hash")
            return True
        
        try:
            delete_url = urljoin(self.qb_url, '/api/v2/torrents/delete')
            
            # 将hash列表用|连接
            hashes_str = '|'.join(hashes)
            
            delete_data = {
                'hashes': hashes_str,
                'deleteFiles': 'true' if delete_files else 'false'
            }
            
            logger.info(f"开始删除 {len(hashes)} 个种子 (删除文件: {delete_files})")
            logger.debug(f"删除种子hash: {hashes_str}")
            
            response = self.session.post(delete_url, data=delete_data)
            
            if response.status_code == 200:
                logger.info(f"成功删除 {len(hashes)} 个种子")
                return True
            else:
                logger.error(f"删除种子失败: HTTP {response.status_code}")
                return False
                
        except requests.exceptions.RequestException as e:
            logger.error(f"删除种子网络错误: {e}")
            return False
        except Exception as e:
            logger.error(f"删除种子异常: {e}")
            return False
    
    def _should_preserve_files(self, target_torrent: Dict, all_torrents: List[Dict], excluded_categories: List[str]) -> bool:
        """
        检查是否应该保留文件
        
        保护条件：
        1. 有其他种子与目标种子同名、同大小、同保存路径
        2. 且该其他种子不会被删除（在excluded_categories中）
        
        Args:
            target_torrent: 目标种子
            all_torrents: 所有种子列表
            excluded_categories: 排除分类列表
            
        Returns:
            bool: True表示应该保留文件，False表示可以删除文件
        """
        target_name = target_torrent.get('name', '')
        target_size = target_torrent.get('size', 0)
        target_hash = target_torrent.get('hash', '')
        target_save_path = target_torrent.get('save_path', '')
        
        for other_torrent in all_torrents:
            other_hash = other_torrent.get('hash', '')
            other_category = other_torrent.get('category', '')
            
            # 检查4个关键条件
            if (other_torrent.get('name', '') == target_name and           # 同名
                other_torrent.get('size', 0) == target_size and            # 同大小  
                other_hash != target_hash and                               # 不同hash
                other_torrent.get('save_path', '') == target_save_path):    # 同路径
                
                # 如果这个其他种子在保护分类中，则需要保留文件
                if other_category in excluded_categories:
                    logger.debug(f"检测到文件保护: 种子 '{target_name}' 有同名种子在保护分类 '{other_category}' 中")
                    return True
                    
        return False

    def filter_torrents_to_delete(self, torrents: List[Dict], excluded_categories: List[str]) -> Tuple[List[str], List[str], Dict]:
        """
        筛选需要删除的种子，区分是否需要删除文件
        
        Args:
            torrents: 种子列表
            excluded_categories: 排除的分类列表
            
        Returns:
            Tuple[List[str], List[str], Dict]: 
            - 删除种子和文件的hash列表
            - 只删除种子的hash列表  
            - 统计信息
        """
        delete_with_files = []      # 删除种子和文件
        delete_torrent_only = []    # 只删除种子，保留文件
        
        stats = {
            'total': len(torrents),
            'keep': 0,
            'delete_with_files': 0,
            'delete_torrent_only': 0,
            'keep_details': [],
            'delete_with_files_details': [],
            'delete_torrent_only_details': []
        }
        
        logger.info(f"开始筛选种子，总数: {stats['total']}, 排除分类: {excluded_categories}")
        
        for torrent in torrents:
            torrent_hash = torrent.get('hash', '')
            torrent_name = torrent.get('name', '未知')
            category = torrent.get('category', '')  # 获取分类，默认为空字符串
            
            if category in excluded_categories:
                # 1. 排除分类保护
                stats['keep'] += 1
                stats['keep_details'].append({
                    'name': torrent_name,
                    'category': category,
                    'hash': torrent_hash
                })
                logger.debug(f"保留种子: {torrent_name} (分类: {category})")
            else:
                # 2. 文件保护检查
                category_display = category if category else "无分类"
                
                if self._should_preserve_files(torrent, torrents, excluded_categories):
                    # 有其他种子使用相同文件，只删种子
                    delete_torrent_only.append(torrent_hash)
                    stats['delete_torrent_only'] += 1
                    stats['delete_torrent_only_details'].append({
                        'name': torrent_name,
                        'category': category_display,
                        'hash': torrent_hash
                    })
                    logger.info(f"待删除种子(保留文件): {torrent_name} (分类: {category_display})")
                else:
                    # 没有其他种子使用，删除种子和文件
                    delete_with_files.append(torrent_hash)
                    stats['delete_with_files'] += 1
                    stats['delete_with_files_details'].append({
                    'name': torrent_name,
                    'category': category_display,
                    'hash': torrent_hash
                })
                    logger.info(f"待删除种子(含文件): {torrent_name} (分类: {category_display})")
        
        total_delete = stats['delete_with_files'] + stats['delete_torrent_only']
        logger.info(f"种子筛选完成: 保留 {stats['keep']} 个，删除 {total_delete} 个 "
                   f"(含文件: {stats['delete_with_files']}, 仅种子: {stats['delete_torrent_only']})")
        
        return delete_with_files, delete_torrent_only, stats
    
    def cleanup_torrents_except_categories(
        self, 
        excluded_categories: List[str],
        ssh_config: Optional[Dict] = None,
        path_mapping: Optional[Dict[str, str]] = None
    ) -> Tuple[bool, Dict]:
        """
        清理种子，保留指定分类的种子，删除其他所有种子
        
        Args:
            excluded_categories: 要保留的分类列表
            ssh_config: SSH配置（用于文件删除验证）
            path_mapping: 路径映射配置（Docker 部署时需要）
            
        Returns:
            Tuple[bool, Dict]: (操作是否成功, 详细统计信息)
        """
        operation_start_time = time.time()
        
        logger.info(f"开始qBittorrent种子清理操作，保留分类: {excluded_categories}")
        
        # 1. 登录
        if not self.login():
            return False, {'error': 'qBittorrent登录失败'}
        
        # 2. 获取种子列表
        torrents = self.get_torrents()
        if torrents is None:
            return False, {'error': '获取种子列表失败'}
        
        # 3. 筛选待删除种子，区分删除方式
        delete_with_files, delete_torrent_only, stats = self.filter_torrents_to_delete(torrents, excluded_categories)
        
        # 3.5. 【新增】删除前记录需要删除文件的种子信息
        file_deletion_records = []
        if delete_with_files:
            logger.info(f"开始记录 {len(delete_with_files)} 个种子的文件路径信息")
            
            # 创建 hash 到种子信息的映射（直接从已获取的种子列表中）
            torrents_dict = {t['hash']: t for t in torrents}
            
            for hash_value in delete_with_files:
                try:
                    # 直接从种子列表中获取信息（无需调用 properties API）
                    torrent_info = torrents_dict.get(hash_value)
                    if torrent_info:
                        # 构建文件路径（使用种子列表数据）
                        file_path = self._build_torrent_file_path(torrent_info)
                        if file_path:
                            file_deletion_records.append({
                                'hash': hash_value,
                                'name': torrent_info.get('name', '未知'),
                                'file_path': file_path,
                                'category': torrent_info.get('category', '')
                            })
                            logger.debug(f"记录文件路径: {file_path} (种子: {torrent_info.get('name', '未知')})")
                        else:
                            logger.warning(f"无法构建种子 {hash_value} 的文件路径")
                    else:
                        logger.warning(f"无法在种子列表中找到种子 {hash_value} 的信息")
                except Exception as e:
                    logger.warning(f"记录种子 {hash_value} 文件路径时出错: {e}")
            
            logger.info(f"成功记录 {len(file_deletion_records)} 个种子的文件路径信息")
        
        # 4. 分别执行删除操作
        delete_success = True
        
        # 删除种子和文件
        if delete_with_files:
            logger.info(f"开始删除 {len(delete_with_files)} 个种子及其文件")
            delete_success &= self.delete_torrents(delete_with_files, delete_files=True)
            if not delete_success:
                return False, {'error': '删除种子和文件失败', 'stats': stats}
        
        # 4.5. 【新增】验证文件删除并清理遗漏文件
        if file_deletion_records:
            logger.info(f"开始验证 {len(file_deletion_records)} 个种子的文件删除情况")
            file_verification_results = self.verify_and_cleanup_files(
                file_deletion_records,
                ssh_config=ssh_config,
                path_mapping=path_mapping
            )
            stats['file_verification'] = file_verification_results
            
            # 记录验证结果
            if file_verification_results['failed'] > 0:
                logger.warning(f"文件删除验证: {file_verification_results['total']} 个文件, "
                              f"已删除 {file_verification_results['verified_deleted']} 个, "
                              f"手动删除 {file_verification_results['manually_deleted']} 个, "
                              f"失败 {file_verification_results['failed']} 个")
                
                # 记录失败的文件详情
                if file_verification_results.get('failed_files'):
                    logger.warning(f"文件删除失败列表:")
                    for failed_file in file_verification_results['failed_files']:
                        logger.warning(f"  - {failed_file.get('name', '未知')}: {failed_file.get('file_path', '未知路径')}")
                        logger.warning(f"    原因: {failed_file.get('reason', '未知')}")
            else:
                logger.info(f"文件删除验证: 所有 {file_verification_results['total']} 个文件已成功删除")
                if file_verification_results['manually_deleted'] > 0:
                    logger.info(f"  其中 {file_verification_results['manually_deleted']} 个通过SSH手动删除")
        
        # 只删除种子，保留文件
        if delete_torrent_only:
            logger.info(f"开始删除 {len(delete_torrent_only)} 个种子(保留文件)")
            delete_success &= self.delete_torrents(delete_torrent_only, delete_files=False)
            if not delete_success:
                return False, {'error': '删除种子失败(保留文件)', 'stats': stats}
        
        # 如果没有需要删除的种子
        if not delete_with_files and not delete_torrent_only:
            logger.info("没有需要删除的种子")
        
        # 5. 可选：验证删除结果
        try:
            time.sleep(2)  # 等待删除操作完成
            updated_torrents = self.get_torrents()
            if updated_torrents is not None:
                remaining_hashes = [t['hash'] for t in updated_torrents]
                failed_deletes = []
                
                # 检查所有应该被删除的种子
                all_deleted_hashes = delete_with_files + delete_torrent_only
                for deleted_hash in all_deleted_hashes:
                    if deleted_hash in remaining_hashes:
                        failed_deletes.append(deleted_hash)
                
                if failed_deletes:
                    logger.warning(f"检测到 {len(failed_deletes)} 个种子可能删除未完成")
                    stats['failed_deletes'] = failed_deletes
                else:
                    logger.info("种子删除操作验证通过")
        except Exception as e:
            logger.warning(f"删除验证检查失败: {e}")
        
        operation_time = time.time() - operation_start_time
        stats['operation_time'] = round(operation_time, 2)
        
        logger.info(f"qBittorrent种子清理完成，耗时: {stats['operation_time']}秒")
        return True, stats
    
    def get_version(self) -> Optional[str]:
        """
        获取qBittorrent版本信息
        
        Returns:
            str: 版本号
            None: 获取失败
        """
        if not self.is_logged_in:
            return None
        
        try:
            version_url = urljoin(self.qb_url, '/api/v2/app/version')
            response = self.session.get(version_url)
            
            if response.status_code == 200:
                return response.text.strip()
            else:
                return None
        except Exception:
            return None
    
    def close(self):
        """关闭会话"""
        try:
            if self.is_logged_in:
                logout_url = urljoin(self.qb_url, '/api/v2/auth/logout')
                self.session.post(logout_url)
                logger.debug("qBittorrent会话已登出")
        except Exception:
            pass
        finally:
            self.session.close()
            self.is_logged_in = False


def create_qbittorrent_manager(server_config: Dict, proxy_manager=None) -> Optional[QBittorrentManager]:
    """
    根据服务器配置创建qBittorrent管理器
    
    Args:
        server_config: 服务器配置字典，包含qb_url, qb_username, qb_password等
        proxy_manager: 代理管理器（可选）
        
    Returns:
        QBittorrentManager: qB管理器实例
        None: 配置不完整
    """
    required_fields = ['qb_url', 'qb_username', 'qb_password']
    
    for field in required_fields:
        if field not in server_config:
            logger.error(f"服务器配置缺少必需字段: {field}")
            return None
    
    return QBittorrentManager(
        qb_url=server_config['qb_url'],
        username=server_config['qb_username'],
        password=server_config['qb_password'],
        proxy_manager=proxy_manager
    )
