#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
@author: huangjunjie
@file: step3.py
@time: 2025/12/10
功能：专门爬取missing_files_2024_accept_poster_t2.txt中的缺失文件
"""
import logging
import os
import time
import json
import argparse
import random
import socket
import ssl
import urllib.request
from urllib.error import URLError, HTTPError
import re
import traceback
import subprocess
import shlex
from dataclasses import dataclass
from typing import Optional, List, Tuple

import lxml.html as html

import asyncio
from playwright.async_api import async_playwright, TimeoutError as PlaywrightTimeoutError, Error as PlaywrightError, Page

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

parser = argparse.ArgumentParser()
parser.add_argument(
    '--dirpath', default='', help='保存文件的目录（与 --missing_file 搭配使用）')
parser.add_argument('--missing_file', default='', help='缺失文件列表（通常是 list.txt）')
parser.add_argument('--proxy', default=os.environ.get('OPENREVIEW_PROXY', ''), help='HTTP代理设置，格式：http://账号:密码@域名:端口')
parser.add_argument('--use-edge', action='store_true', help='使用系统已安装的Edge浏览器')
parser.add_argument('--edge-path', default=r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe', help='Edge浏览器可执行文件路径')
parser.add_argument('--headless', action='store_false', default=True, help='是否使用无头模式运行浏览器')
parser.add_argument('--max-concurrent', type=int, default=8, help='最大并发数，默认8个')
parser.add_argument('--retry-times', type=int, default=5, help='重试次数，默认5次')
parser.add_argument('--max-retry-delay', type=float, default=30.0, help='指数退避最大等待秒数，默认30秒')
parser.add_argument('--max-tasks', type=int, default=0, help='每个类别最多处理任务数（0表示不限制）')
parser.add_argument('--page-timeout', type=int, default=60, help='页面加载超时时间(秒)，默认60秒')
parser.add_argument('--network-check-url', default='https://openreview.net', help='网络连接检查URL（优先检查目标站点）')
parser.add_argument('--disable-proxy', action='store_true', help='禁用代理')
parser.add_argument('--scroll-times', type=int, default=3, help='页面滚动次数，模拟真实浏览行为')
parser.add_argument('--scroll-delay', type=float, default=1.0, help='页面滚动间隔(秒)')
parser.add_argument('--dynamic-content-wait', type=float, default=3.0, help='动态内容等待时间(秒)')
parser.add_argument('--rate-limit', type=float, default=0.0, help='全局速率限制（每分钟请求数，<=0 表示不限制）')
parser.add_argument('--request-parallel-limit', type=int, default=0, help='全局请求并发上限（0 表示等于 max-concurrent）')
parser.add_argument('--venue-prefix', default='NeurIPS', help='自动发现目录时使用的会议前缀')
parser.add_argument('--years', default='2022,2023,2024,2025', help='自动发现目录时使用的年份列表，如 2022,2023')
parser.add_argument('--categories-file', default='', help='类别配置文件，每行一个目录名或 dirpath|missing_file')
parser.add_argument('--disable-auto-discover', action='store_true', help='禁用自动发现目录')
# parser.add_argument('--proxy-update-url', default='https://exclusive.proxy.qg.net/replace?key=C2F1B0BE&pwd=2B76B779FE70&num=1&area=&isp=0&format=txt&seq=&distinct=true&keep_alive=1440', help='获取新代理的API地址')
args = parser.parse_args()

# 配置日志
logging.basicConfig(
    level=logging.DEBUG,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler(f'{__file__}.log'),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)

OPEN_REVIEW_BASE = 'https://openreview.net'

# 模拟真实浏览器的User-Agent列表
USER_AGENTS = [
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/119.0.0.0 Safari/537.36',
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/118.0.0.0 Safari/537.36',
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:121.0) Gecko/20100101 Firefox/121.0',
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Edge/120.0.0.0 Safari/537.36',
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36 Edg/120.0.0.0',
]

@dataclass
class ProxyInfo:
    """代理信息封装类"""
    server: str  # 代理服务器地址（ip:port）
    username: Optional[str] = None  # 代理账号
    password: Optional[str] = None  # 代理密码
    full_url: Optional[str] = None  # 完整代理URL（http://账号:密码@ip:port）
    
    def to_playwright_config(self):
        """转换为Playwright的代理配置格式"""
        config = {"server": f"http://{self.server}"}
        if self.username and self.password:
            config["username"] = self.username
            config["password"] = self.password
        return config

class ProxyManager:
    """代理管理类：测试代理有效性、fallback本地"""
    def __init__(self, initial_proxy: str):
        self.initial_proxy = initial_proxy
        self.current_proxy: Optional[ProxyInfo] = None
        self.use_local = False  # 是否使用本地网络
        self.proxy_pool: List[ProxyInfo] = []  # 代理IP池
        self.pool_index = 0  # 当前使用的代理池索引
        self.last_ip_rotation = time.time()  # 上次IP轮换时间
        self.failure_count = 0  # 连续失败计数
        self.max_consecutive_failures = 5  # 最大连续失败次数
        self.last_proxy_change = time.time()  # 上次代理更换时间
        self.min_proxy_lifetime = 30  # 代理最小使用时间(秒)
        
    def parse_proxy_url(self, proxy_url: str) -> Optional[ProxyInfo]:
        """解析代理URL，支持格式：http://账号:密码@ip:port"""
        try:
            if not proxy_url or proxy_url.strip() == '':
                return None
            
            # 处理基础格式
            if not proxy_url.startswith('http'):
                proxy_url = f'http://{proxy_url}'
            
            # 解析账号密码和服务器地址
            from urllib.parse import urlparse
            parsed = urlparse(proxy_url)
            
            server = f"{parsed.hostname}:{parsed.port}" if parsed.port else parsed.hostname
            username = parsed.username
            password = parsed.password
            
            # 兼容没有账号密码的情况
            if not username and '@' in proxy_url:
                # 手动解析格式：http://账号:密码@ip:port
                auth_part, server_part = proxy_url.split('@')
                auth_part = auth_part.replace('http://', '').replace('https://', '')
                if ':' in auth_part:
                    username, password = auth_part.split(':', 1)
                server = server_part.split('/')[0]
            
            return ProxyInfo(
                server=server,
                username=username,
                password=password,
                full_url=proxy_url
            )
        except Exception as e:
            logger.error(f"解析代理URL失败: {e}")
            return None
    
    async def test_proxy_curl(self, proxy_info: ProxyInfo, test_url: str = 'https://openreview.net') -> bool:
        """使用curl测试代理有效性（模拟用户提供的curl命令）"""
        try:
            # 构建curl命令
            cmd = [
                'curl',
                '-x', proxy_info.full_url or f'http://{proxy_info.server}',
                '-m', '10',  # 超时10秒
                '-s',  # 静默模式
                '-o', '/dev/null',  # 忽略输出
                '-w', '%{http_code}',  # 只输出状态码
                test_url
            ]
            
            # Windows兼容：替换/dev/null为NUL
            if os.name == 'nt':
                cmd[cmd.index('/dev/null')] = 'NUL'
            
            logger.info(f"测试代理有效性: {' '.join(shlex.quote(c) for c in cmd)}")
            
            # 执行curl命令
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=15
            )
            
            # 检查结果
            http_code = result.stdout.strip()
            if http_code and http_code.startswith('2'):
                logger.info(f"代理测试成功，HTTP状态码: {http_code}")
                return True
            else:
                logger.warning(f"代理测试失败，HTTP状态码: {http_code} (返回: {result.stdout}, 错误: {result.stderr})")
                return False
        except subprocess.TimeoutExpired:
            logger.warning("代理测试超时")
            return False
        except Exception as e:
            logger.error(f"代理测试异常: {e}")
            return False
    
    async def test_proxy_playwright(self, proxy_info: ProxyInfo, test_url: str = 'https://openreview.net') -> bool:
        """使用Playwright测试代理有效性（更贴近实际爬取环境）"""
        try:
            async with async_playwright() as p:
                browser = await p.chromium.launch(
                    headless=True,
                    args=['--no-sandbox', '--disable-dev-shm-usage'],
                    proxy=proxy_info.to_playwright_config() if proxy_info else None
                )
                page = await browser.new_page()
                page.set_default_timeout(10000)
                
                # 测试访问目标站点
                response = await page.goto(test_url, wait_until='domcontentloaded')
                await browser.close()
                
                if response and response.status == 200:
                    logger.info("Playwright代理测试成功")
                    return True
                else:
                    logger.warning(f"Playwright代理测试失败，状态码: {response.status if response else 'None'}")
                    return False
        except Exception as e:
            logger.error(f"Playwright代理测试异常: {e}")
            return False
    

    
    async def initialize(self) -> bool:
        """初始化代理：测试初始代理，无效则fallback本地"""
        # 禁用代理的情况
        if args.disable_proxy:
            self.use_local = True
            logger.info("已禁用代理，将使用本地网络")
            return True
        
        # 解析初始代理
        self.current_proxy = self.parse_proxy_url(self.initial_proxy)
        if not self.current_proxy:
            logger.warning("初始代理解析失败，尝试使用本地网络")
            self.use_local = True
            return True
        
        # 测试初始代理有效性
        logger.info(f"测试初始代理: {self.current_proxy.full_url}")
        proxy_valid = await self.test_proxy_curl(self.current_proxy)
        
        if not proxy_valid:
            logger.warning("初始代理无效，尝试使用Playwright再次验证")
            try:
                # 增加超时保护
                import asyncio
                proxy_valid = await asyncio.wait_for(
                    self.test_proxy_playwright(self.current_proxy),
                    timeout=15  # 15秒超时
                )
            except asyncio.TimeoutError:
                logger.warning("Playwright代理测试超时")
                proxy_valid = False
            except Exception as e:
                logger.error(f"Playwright代理测试失败: {e}")
                proxy_valid = False
        
        if proxy_valid:
            # 初始化代理池（只包含当前有效代理）
            self.proxy_pool.append(self.current_proxy)
            logger.info("初始代理有效，将使用该代理")
            return True
        
        # 初始代理无效，使用本地网络
        logger.warning("代理无效，将使用本地网络")
        self.use_local = True
        self.current_proxy = None
        return True
    
    def get_current_proxy_config(self) -> Optional[dict]:
        """获取当前有效的Playwright代理配置"""
        if self.use_local or not self.current_proxy:
            return None
        return self.current_proxy.to_playwright_config()
    
    async def refresh_proxy(self, full_refresh: bool = False) -> bool:
        """强制刷新代理：从代理池获取代理
        
        Args:
            full_refresh: 是否完全刷新代理池（清空现有代理）
        """
        logger.info("强制刷新代理...")
        
        # 如果需要完全刷新，清空代理池
        if full_refresh:
            logger.info("执行完全刷新，清空现有代理池")
            self.proxy_pool = []
            self.pool_index = 0
        
        # 检查代理池是否有可用代理（非完全刷新情况下）
        if self.proxy_pool and not full_refresh:
            # 循环使用代理池
            self.pool_index = (self.pool_index + 1) % len(self.proxy_pool)
            new_proxy = self.proxy_pool[self.pool_index]
            logger.info(f"从代理池获取新代理: {new_proxy.full_url}")
            self.current_proxy = new_proxy
            self.use_local = False
            self.last_ip_rotation = time.time()
            return True
        
        logger.warning("代理刷新失败，继续使用本地网络")
        self.use_local = True
        return False

class TunnelRequest:
    """隧道IP统一请求入口类"""
    def __init__(self, proxy_manager: ProxyManager):
        self.proxy_manager = proxy_manager
        self.default_timeout = 30  # 默认超时时间(秒)
        self.default_retry_times = 3  # 默认重试次数
        self.default_retry_delay = 1.0  # 默认重试延迟(秒)
        self.session = None  # aiohttp会话
        self.request_stats = {  # 请求统计
            'total': 0,
            'success': 0,
            'failed': 0,
            'retries': 0
        }
        self.recent_fails = []  # 最近失败记录，用于检测IP池异常
        self.max_recent_fails = 10  # 最大最近失败记录数
        self.failure_threshold = 0.7  # 失败率阈值(超过该值触发IP池异常兜底)
        self.degraded_mode = False  # 是否进入降级模式
        self.degrade_timeout = 300  # 降级模式持续时间(秒)
        self.last_degrade_time = 0  # 上次进入降级模式的时间
    
    async def __aenter__(self):
        """上下文管理器入口，创建aiohttp会话"""
        import aiohttp
        self.session = aiohttp.ClientSession()
        return self
    
    async def __aexit__(self, exc_type, exc_val, exc_tb):
        """上下文管理器出口，关闭aiohttp会话"""
        if self.session:
            await self.session.close()
    
    def _check_ip_pool_exception(self):
        """检查IP池是否异常"""
        if len(self.recent_fails) < 5:  # 至少需要5个记录才能判断
            return False
        
        # 计算最近失败率
        recent_fail_rate = sum(self.recent_fails) / len(self.recent_fails)
        return recent_fail_rate > self.failure_threshold
    
    def _record_request_result(self, success: bool):
        """记录请求结果"""
        self.recent_fails.append(0 if success else 1)
        if len(self.recent_fails) > self.max_recent_fails:
            self.recent_fails.pop(0)
    
    async def _handle_ip_pool_exception(self):
        """处理IP池异常，实现兜底策略"""
        logger.warning("检测到IP池异常，执行兜底策略")
        
        # 1. 清空当前代理池，重新获取新代理
        await self.proxy_manager.refresh_proxy(full_refresh=True)
        
        # 2. 短暂暂停所有请求
        await asyncio.sleep(5)
        
        # 3. 检查是否需要进入降级模式
        current_time = time.time()
        if current_time - self.last_degrade_time > self.degrade_timeout:
            # 如果超过降级超时时间，退出降级模式
            self.degraded_mode = False
        
        return True
    
    async def request(self, url: str, method: str = 'GET', **kwargs):
        """
        发送HTTP请求（通过隧道IP）
        
        Args:
            url: 请求URL
            method: 请求方法
            **kwargs: 其他请求参数（headers, data, json等）
                - timeout: 超时时间(秒)
                - retry_times: 重试次数
                - retry_delay: 重试延迟(秒)
                - rotate_ip: 是否每次请求换IP
                - ip_rotate_interval: IP轮换间隔(秒)
        
        Returns:
            aiohttp.ClientResponse: 请求响应
        """
        # 检查是否处于降级模式
        current_time = time.time()
        if self.degraded_mode and current_time - self.last_degrade_time < self.degrade_timeout:
            # 降级模式下减少并发，增加延迟
            await asyncio.sleep(random.uniform(0.5, 1.5))
        
        # 检查IP池是否异常
        if self._check_ip_pool_exception():
            await self._handle_ip_pool_exception()
        
        # 参数处理
        timeout = kwargs.pop('timeout', self.default_timeout)
        retry_times = kwargs.pop('retry_times', self.default_retry_times)
        retry_delay = kwargs.pop('retry_delay', self.default_retry_delay)
        rotate_ip = kwargs.pop('rotate_ip', False)
        ip_rotate_interval = kwargs.pop('ip_rotate_interval', 0)
        
        # 标准化请求头
        headers = kwargs.pop('headers', {})
        headers.setdefault('User-Agent', random.choice(USER_AGENTS))
        headers.setdefault('Accept', 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8')
        headers.setdefault('Accept-Language', 'zh-CN,zh;q=0.9,en;q=0.8')
        
        # IP轮换策略
        if rotate_ip:
            await self.proxy_manager.refresh_proxy()
        
        # 获取当前代理配置
        proxy_config = self.proxy_manager.get_current_proxy_config()
        proxy_url = None
        if proxy_config:
            server = proxy_config['server']
            username = proxy_config.get('username')
            password = proxy_config.get('password')
            if username and password:
                # 提取主机名和端口
                import re
                match = re.match(r'http://(.+?):(\d+)', server)
                if match:
                    host, port = match.groups()
                    proxy_url = f'http://{username}:{password}@{host}:{port}'
            else:
                proxy_url = server
        
        # 发送请求
        for attempt in range(retry_times + 1):
            try:
                self.request_stats['total'] += 1
                
                logger.debug(f"请求URL: {url} (尝试 {attempt+1}/{retry_times+1})")
                
                response = await self.session.request(
                    method=method,
                    url=url,
                    headers=headers,
                    proxy=proxy_url,
                    timeout=timeout,
                    **kwargs
                )
                
                if response.status == 403:
                    logger.warning(f"请求被拒绝(403)，尝试换IP重试: {url}")
                    # 403错误时强制换IP
                    if attempt < retry_times:
                        await self.proxy_manager.refresh_proxy()
                        # 更新代理URL
                        proxy_config = self.proxy_manager.get_current_proxy_config()
                        if proxy_config:
                            server = proxy_config['server']
                            username = proxy_config.get('username')
                            password = proxy_config.get('password')
                            if username and password:
                                import re
                                match = re.match(r'http://(.+?):(\d+)', server)
                                if match:
                                    host, port = match.groups()
                                    proxy_url = f'http://{username}:{password}@{host}:{port}'
                            else:
                                proxy_url = server
                        await asyncio.sleep(retry_delay * (attempt + 1))
                        continue
                
                # 其他成功状态码
                if response.status >= 200 and response.status < 300:
                    self.request_stats['success'] += 1
                    self._record_request_result(True)
                    return response
                else:
                    logger.warning(f"请求返回非成功状态码: {response.status} ({url})")
                    self.request_stats['failed'] += 1
                    self._record_request_result(False)
                    
                    if attempt < retry_times:
                        logger.warning(f"状态码异常，将重试 ({attempt+1}/{retry_times})")
                        await self.proxy_manager.refresh_proxy()
                        await asyncio.sleep(retry_delay * (attempt + 1))
                        continue
                    return response
                
            except Exception as e:
                self.request_stats['failed'] += 1
                self._record_request_result(False)
                
                if attempt < retry_times:
                    self.request_stats['retries'] += 1
                    logger.warning(f"请求失败，将重试 ({attempt+1}/{retry_times}): {e}")
                    # 失败时尝试换IP
                    await self.proxy_manager.refresh_proxy()
                    await asyncio.sleep(retry_delay * (attempt + 1))
                    continue
                else:
                    logger.error(f"请求最终失败: {e}")
                    
                    # 检查是否需要进入降级模式
                    if not self.degraded_mode:
                        current_time = time.time()
                        if current_time - self.last_degrade_time > self.degrade_timeout:
                            logger.warning("请求连续失败，进入降级模式")
                            self.degraded_mode = True
                            self.last_degrade_time = current_time
                    
                    raise
    
    async def get(self, url: str, **kwargs):
        """发送GET请求"""
        return await self.request(url, method='GET', **kwargs)
    
    async def post(self, url: str, **kwargs):
        """发送POST请求"""
        return await self.request(url, method='POST', **kwargs)
    
    def get_stats(self):
        """获取请求统计信息"""
        return self.request_stats

# 任务管理器类，实现任务层与请求层解耦
class TaskManager:
    def __init__(
        self,
        max_concurrent,
        retry_times=0,
        min_concurrent=1,
        dynamic_threshold=0.9,
        rate_limit_per_min=0.0,
        request_parallel_limit=0
    ):
        """
        初始化任务管理器
        
        Args:
            max_concurrent: 最大并发数
            retry_times: 重试次数
            min_concurrent: 最小并发数
            dynamic_threshold: 动态调整阈值（成功率低于此值时降低并发）
        """
        self.max_concurrent = max_concurrent
        self.min_concurrent = min_concurrent
        self.current_concurrent = max_concurrent
        self.dynamic_threshold = dynamic_threshold
        self.retry_times = retry_times
        self.success_count = 0
        self.failed_tasks = []
        self.start_time = None
        self.batch_results = []  # 保存历史批次结果用于动态调整并发
        self._batch_error_rate = 0.0  # 当前批次错误率
        self.consecutive_slow_batches = 0  # 连续慢批次计数
        self.max_consecutive_slow_batches = 3  # 最大连续慢批次
        self.rate_limit_per_min = max(rate_limit_per_min, 0.0)
        self.min_request_interval = (60.0 / self.rate_limit_per_min) if self.rate_limit_per_min > 0 else 0.0
        self._rate_limit_lock = asyncio.Lock()
        self._last_request_time = 0.0
        parallel_limit = request_parallel_limit if request_parallel_limit > 0 else max_concurrent
        self.request_semaphore = asyncio.Semaphore(max(1, parallel_limit))
        
    async def run_tasks(self, tasks, task_func, *args, **kwargs):
        """
        运行任务列表
        
        Args:
            tasks: 任务列表
            task_func: 任务处理函数
            args: 任务处理函数的位置参数
            kwargs: 任务处理函数的关键字参数
            
        Returns:
            成功任务数
        """
        self.start_time = time.time()
        self.success_count = 0
        self.failed_tasks = []
        
        if not tasks:
            logger.info("没有任务需要处理")
            return 0
            
        logger.info(f"开始处理 {len(tasks)} 个任务，最大并发数: {self.max_concurrent}")
        
        # 持续任务池模式，而非严格批处理
        task_queue = asyncio.Queue()
        
        # 将所有任务加入队列
        for task in tasks:
            await task_queue.put(task)
        
        # 创建工作协程
        workers = []
        for _ in range(self.current_concurrent):
            worker = asyncio.create_task(self._worker(task_queue, task_func, *args, **kwargs))
            workers.append(worker)
        
        # 等待所有任务完成
        await task_queue.join()
        
        # 取消所有工作协程
        for worker in workers:
            worker.cancel()
        
        await asyncio.gather(*workers, return_exceptions=True)
        
        logger.info(f"所有任务处理完成！成功: {self.success_count}, 失败: {len(self.failed_tasks)}")
        return self.success_count
    
    async def _worker(self, task_queue, task_func, *args, **kwargs):
        """
        工作协程，从队列中获取任务并执行
        
        Args:
            task_queue: 任务队列
            task_func: 任务处理函数
            args: 任务处理函数的位置参数
            kwargs: 任务处理函数的关键字参数
        """
        while True:
            try:
                task = await task_queue.get()
                try:
                    await self._throttle_request()
                    # 执行任务
                    async with self.request_semaphore:
                        result = await task_func(task, *args, **kwargs)
                    if result:
                        self.success_count += 1
                    else:
                        self.failed_tasks.append(task)
                except Exception as e:
                    logger.error(f"任务执行异常: {e}")
                    self.failed_tasks.append(task)
                finally:
                    # 标记任务完成
                    task_queue.task_done()
                    
                    # 添加小延迟避免请求过于密集
                    await asyncio.sleep(random.uniform(0.05, 0.1))
            except asyncio.CancelledError:
                break

    async def _throttle_request(self):
        """全局节流，避免请求风暴触发限流。"""
        if self.min_request_interval <= 0:
            return
        async with self._rate_limit_lock:
            now = time.time()
            wait_seconds = self.min_request_interval - (now - self._last_request_time)
            if wait_seconds > 0:
                await asyncio.sleep(wait_seconds)
            self._last_request_time = time.time()
    
    def _process_batch_results(self, results, batch_tasks):
        """
        处理批次任务结果
        
        Args:
            results: 任务结果列表
            batch_tasks: 对应的任务列表
        """
        batch_success = 0
        batch_fail = 0
        
        for i, (result, task) in enumerate(zip(results, batch_tasks)):
            if isinstance(result, Exception):
                logger.error(f"任务 {i+1} 失败: {result}")
                self.failed_tasks.append(task)
                batch_fail += 1
            elif result:
                self.success_count += 1
                batch_success += 1
            else:
                logger.warning(f"任务 {i+1} 未成功完成")
                self.failed_tasks.append(task)
                batch_fail += 1
        
        # 计算错误率
        batch_total = batch_success + batch_fail
        self._batch_error_rate = batch_fail / batch_total if batch_total > 0 else 0
        
        logger.info(f"批次处理完成: 成功 {batch_success}, 失败 {batch_fail}, 错误率 {self._batch_error_rate:.1%}")
        
        # 保存批次结果用于历史分析
        self.batch_results.append({
            'success': batch_success,
            'fail': batch_fail,
            'error_rate': self._batch_error_rate,
            'timestamp': time.time()
        })
        
        # 只保留最近10个批次的结果
        if len(self.batch_results) > 10:
            self.batch_results.pop(0)
        
        return batch_success
        
    async def retry_failed_tasks(self, task_func, *args, **kwargs):
        """
        重试失败的任务
        
        Args:
            task_func: 任务处理函数
            args: 任务处理函数的位置参数
            kwargs: 任务处理函数的关键字参数
            
        Returns:
            重试成功任务数
        """
        if not self.failed_tasks:
            logger.info("没有失败任务需要重试")
            return 0, []
            
        tasks_to_retry = list(dict.fromkeys(self.failed_tasks))
        logger.info(f"开始重试 {len(tasks_to_retry)} 个失败任务")
        
        # 使用较低的并发数进行重试
        retry_concurrent = max(1, self.current_concurrent // 2)
        logger.info(f"重试并发数: {retry_concurrent}")
        
        retry_tasks = []
        retry_success_count = 0
        still_failed = []
        
        for i, task in enumerate(tasks_to_retry):
            if i % retry_concurrent == 0 and i > 0:
                # 等待当前批次任务完成
                results = await asyncio.gather(*retry_tasks, return_exceptions=True)
                
                # 处理重试结果
                batch_start = i - len(results)
                batch_tasks = tasks_to_retry[batch_start:i]
                for result, failed_task in zip(results, batch_tasks):
                    if result is True:
                        retry_success_count += 1
                    else:
                        still_failed.append(failed_task)
                
                retry_tasks = []
                
                # 重试间隔更长的延迟
                delay = random.uniform(2.0, 4.0)
                logger.debug(f"重试批次间延迟 {delay:.2f} 秒")
                await asyncio.sleep(delay)
            
            # 创建重试任务
            retry_tasks.append(
                asyncio.create_task(
                    task_func(task, *args, **kwargs, retry_count=0)
                )
            )
        
        # 处理剩余重试任务
        if retry_tasks:
            results = await asyncio.gather(*retry_tasks, return_exceptions=True)
            batch_start = len(tasks_to_retry) - len(results)
            batch_tasks = tasks_to_retry[batch_start:len(tasks_to_retry)]
            for result, failed_task in zip(results, batch_tasks):
                if result is True:
                    retry_success_count += 1
                else:
                    still_failed.append(failed_task)
        
        self.failed_tasks = still_failed
        logger.info(f"重试完成，成功 {retry_success_count} 个任务")
        return retry_success_count, still_failed
    
    def _process_batch_results(self, results, batch_tasks):
        """
        处理批次任务结果
        
        Args:
            results: 任务结果列表
            batch_tasks: 对应的任务列表
        """
        batch_success = 0
        batch_failed = 0
        
        for i, (result, task) in enumerate(zip(results, batch_tasks)):
            if result is True:
                self.success_count += 1
                batch_success += 1
            else:
                self.failed_tasks.append(task)
                batch_failed += 1
                if isinstance(result, Exception):
                    logger.error(f"任务 {task} 异常: {str(result)}")
        
        # 计算批次成功率和错误率
        batch_total = len(results)
        batch_success_rate = batch_success / batch_total if batch_total > 0 else 0
        self._batch_error_rate = 1.0 - batch_success_rate  # 更新当前批次错误率
        
        # 保存批次结果
        self.batch_results.append((batch_success, batch_failed, batch_success_rate))
        
        # 动态调整并发数
        self._adjust_concurrent()
        
        logger.info(f"批次完成，成功 {batch_success} 个，失败 {batch_failed} 个，成功率: {batch_success_rate:.2f}，当前并发: {self.current_concurrent}")
        
    def _adjust_concurrent(self):
        """
        根据历史批次结果动态调整并发数
        """
        if len(self.batch_results) < 3:
            return  # 至少需要3个批次的数据来调整
            
        # 计算最近5个批次的平均成功率
        recent_batches = self.batch_results[-5:]
        total_success = sum(batch[0] for batch in recent_batches)
        total_failed = sum(batch[1] for batch in recent_batches)
        avg_success_rate = total_success / (total_success + total_failed) if (total_success + total_failed) > 0 else 0
        
        # 动态调整并发数
        if avg_success_rate < self.dynamic_threshold:
            # 成功率低于阈值，降低并发数
            new_concurrent = max(self.min_concurrent, self.current_concurrent - 2)
            if new_concurrent < self.current_concurrent:
                logger.info(f"平均成功率 {avg_success_rate:.2f} 低于阈值 {self.dynamic_threshold}，降低并发数: {self.current_concurrent} -> {new_concurrent}")
                self.current_concurrent = new_concurrent
        elif avg_success_rate > self.dynamic_threshold + 0.1 and self.current_concurrent < self.max_concurrent:
            # 成功率高于阈值，增加并发数
            new_concurrent = min(self.max_concurrent, self.current_concurrent + 2)
            if new_concurrent > self.current_concurrent:
                logger.info(f"平均成功率 {avg_success_rate:.2f} 高于阈值 {self.dynamic_threshold}，增加并发数: {self.current_concurrent} -> {new_concurrent}")
                self.current_concurrent = new_concurrent
    
    def get_statistics(self):
        """
        获取统计信息
        
        Returns:
            统计信息字典
        """
        if not self.start_time:
            return {}
            
        total_time = time.time() - self.start_time
        return {
            'total_time': total_time,
            'success_count': self.success_count,
            'failed_count': len(self.failed_tasks),
            'average_speed': self.success_count / total_time if total_time > 0 else 0
        }

# 全局代理管理器
proxy_manager = ProxyManager(args.proxy)

def is_network_error(e):
    """判断是否为网络错误"""
    error_types = (
        URLError, socket.timeout, socket.error, ssl.SSLError,
        PlaywrightTimeoutError, PlaywrightError
    )
    return isinstance(e, error_types)

def is_http_error(e):
    """判断是否为HTTP错误"""
    return isinstance(e, HTTPError)

def is_timeout_error(e):
    """判断是否为超时错误"""
    return isinstance(e, (socket.timeout, PlaywrightTimeoutError))

def is_server_error(e):
    """判断是否为服务器错误"""
    if isinstance(e, HTTPError):
        return e.code >= 500 and e.code < 600
    return False

def is_client_error(e):
    """判断是否为客户端错误"""
    if isinstance(e, HTTPError):
        return e.code >= 400 and e.code < 500
    return False

def should_retry_error(e):
    """判断是否应该重试该错误"""
    # 检查是否为页面未完全加载的异常
    if hasattr(e, 'args') and len(e.args) > 0:
        error_msg = str(e.args[0])
        if "页面未完全加载" in error_msg or "spinner undefined" in error_msg:
            return True
    # 服务器错误(5xx)应该重试
    if is_server_error(e):
        return True
    # 网络错误应该重试
    if is_network_error(e):
        return True
    # 客户端错误中，只有429(Too Many Requests)应该重试
    if is_client_error(e) and hasattr(e, 'code') and e.code == 429:
        return True
    # 其他客户端错误(如404, 403等)不重试
    return False

def get_error_type(e):
    """获取错误类型描述"""
    if is_http_error(e):
        if e.code == 404:
            return "页面不存在(404)"
        elif e.code == 403:
            return "权限错误(403)"
        elif e.code == 429:
            return "请求过于频繁(429)"
        elif is_server_error(e):
            return f"服务器错误({e.code})"
        elif is_client_error(e):
            return f"客户端错误({e.code})"
        else:
            return f"HTTP错误({e.code})"
    if is_network_error(e):
        if is_timeout_error(e):
            return "网络超时"
        return "网络错误"
    elif isinstance(e, Exception):
        return f"其他错误({type(e).__name__})"
    return "未知错误"

async def simulate_user_browsing(page: Page):
    """增强版用户行为模拟，确保能触发动态内容加载"""
    # 获取页面高度，确保能滚动到页面底部
    page_height = await page.evaluate('document.body.scrollHeight')
    
    # 多次滚动操作，确保触发所有动态加载
    scroll_steps = max(args.scroll_times, 3)  # 至少滚动3次
    for i in range(scroll_steps):
        # 滚动到页面的不同位置，包括底部
        if i == scroll_steps - 1:
            # 最后一次滚动到底部
            scroll_position = page_height
            await page.evaluate(f'window.scrollTo(0, {scroll_position})')
        else:
            # 随机滚动到页面的某个位置
            scroll_position = random.randint(0, page_height)
            await page.evaluate(f'window.scrollTo(0, {scroll_position})')
        
        # 适当的等待时间，让内容有时间加载
        await asyncio.sleep(random.uniform(0.5, 1.0))
    
    # 滚动回顶部，模拟用户重新浏览
    await page.evaluate('window.scrollTo(0, 0)')
    await asyncio.sleep(random.uniform(0.3, 0.5))
    
    # 模拟点击页面，可能触发某些交互事件
    try:
        # 点击页面空白区域
        await page.click('body', force=True)
        await asyncio.sleep(random.uniform(0.1, 0.3))
    except:
        pass
    
    return

async def wait_for_dynamic_content(page: Page, args):
    """等待动态内容加载 - 极简版"""
    logger = logging.getLogger(__name__)
    
    # 只保留最关键的页面元素检查
    key_selectors = [
        'h1#forum-title',        # 标题 - 最基本的页面存在标识
        '.post-content'          # 帖子内容 - 核心内容
    ]
    
    logger.debug("[动态内容检查] 开始检查关键页面元素")
    
    # 尝试等待关键元素加载，每个最多等待3秒
    for selector in key_selectors:
        try:
            await page.wait_for_selector(selector, timeout=3000)
            logger.debug(f"[动态内容检查] 关键元素 {selector} 已加载")
            break  # 只要有一个关键元素加载成功就可以继续
        except Exception as e:
            logger.debug(f"[动态内容检查] 元素 {selector} 未找到: {e}")
    
    # 大幅减少默认等待时间
    wait_time = args.dynamic_content_wait if hasattr(args, 'dynamic_content_wait') and args.dynamic_content_wait > 0 else 0.5
    logger.debug(f"[动态内容检查] 等待 {wait_time} 秒后继续")
    await asyncio.sleep(wait_time)
    
    return True

async def download_missing_paper(paper_id, dirpath, browser, proxy_mgr: ProxyManager, retry_count=0):
    """下载单个缺失的论文页面，支持重试和网络错误处理"""
    # 构造完整URL
    url = f"{OPEN_REVIEW_BASE}/forum?id={paper_id}"
    fname = f"forum{paper_id}.html"
    fpath = os.path.join(dirpath, fname)
    
    # 检查文件是否已存在
    if os.path.exists(fpath):
        logger.info(f"{paper_id} 已存在，跳过下载！")
        return True
    
    # 生成唯一的请求ID用于日志追踪
    request_id = f"{paper_id}-{retry_count+1}"
    logger.info(f"[{request_id}] 开始下载论文页面，URL: {url}")
    
    try:
        # 创建页面配置
        page_config = {
            'user_agent': random.choice(USER_AGENTS),
            # 禁用WebDriver检测
            'viewport': {
                'width': random.randint(1200, 1600),
                'height': random.randint(800, 1080)
            }
        }
        
        # 配置代理（使用全局代理管理器的配置）
        proxy_config = proxy_mgr.get_current_proxy_config()
        if proxy_config:
            page_config['proxy'] = proxy_config
            logger.debug(f"[{request_id}] 使用代理: {proxy_config['server']}")
        else:
            logger.debug(f"[{request_id}] 使用本地网络")
        
        # 创建新页面
        page = await browser.new_page(**page_config)
        
        # 设置页面超时，随重试次数增加而延长
        timeout = args.page_timeout * 1000 * (1 + 0.2 * retry_count)
        page.set_default_timeout(timeout)
        page.set_default_navigation_timeout(timeout)
        logger.debug(f"[{request_id}] 设置页面超时为 {timeout/1000:.1f} 秒")
        
        # 监听网络请求和响应（用于调试）
        page.on('request', lambda request: logger.debug(f"[{request_id}] 请求: {request.method} {request.url}"))
        page.on('response', lambda response: logger.debug(f"[{request_id}] 响应: {response.status} {response.url}"))
        
        # 访问页面，使用更灵活的等待策略
        logger.debug(f"[{request_id}] 访问页面，等待domcontentloaded...")
        response = await page.goto(url, wait_until='domcontentloaded', timeout=timeout)
        if response is not None:
            status = response.status
            if status in (429, 503) or status >= 500:
                raise HTTPError(url, status, f"HTTP状态码异常: {status}", hdrs=None, fp=None)
        
        # 等待页面加载完成
        logger.debug(f"[{request_id}] 等待页面加载完成...")
        await page.wait_for_load_state('load', timeout=timeout)
        
        # 等待网络空闲 - 增加超时时间
        logger.debug(f"[{request_id}] 等待网络空闲...")
        await page.wait_for_load_state('networkidle', timeout=timeout * 1.5)
        
        # 模拟用户浏览行为
        logger.debug(f"[{request_id}] 模拟用户浏览行为...")
        await simulate_user_browsing(page)
        
        # 等待动态内容加载
        logger.debug(f"[{request_id}] 等待动态内容加载...")
        await wait_for_dynamic_content(page, args)
        
        # 再次等待网络空闲 - 进一步增加超时时间
        logger.debug(f"[{request_id}] 再次等待网络空闲...")
        await page.wait_for_load_state('networkidle', timeout=timeout * 2)
        
        # 检查页面内容长度
        page_content = await page.content()
        page_content_length = len(page_content)
        
        # 如果页面内容过短，不保存
        if page_content_length < 15000:
            logger.warning(f"[{request_id}] 保存前检测到页面内容过短 ({page_content_length} 字节)，页面未完全加载，将重试下载")
            await page.close()
            raise Exception(f"页面未完全加载：页面内容过短 ({page_content_length} 字节)")
        else:
            logger.debug(f"[{request_id}] 保存前确认：页面内容长度 {page_content_length} 字节，足够完整")
        
        # 保存页面内容
        content = await page.content()
        with open(fpath, 'w', encoding='utf-8') as f:
            f.write(content)
        
        await page.close()
        # 简化成功输出，只显示关键信息
        logger.info(f"[{request_id}] 下载完成")
        return True
    except Exception as e:
        error_type = get_error_type(e)
        # 简化失败输出，只显示关键信息
        logger.error(f"[{request_id}] 第{retry_count+1}次下载失败 ({error_type})")
        # 详细错误信息仅记录到debug级别
        logger.debug(f"[{request_id}] 错误详情: {str(e)}")
        logger.debug(f"[{request_id}] 错误堆栈: {traceback.format_exc()}")
        
        try:
            # 简化页面状态检查和部分内容保存逻辑
            if 'page' in locals() and page:
                try:
                    content = await page.content()
                    # 保存部分内容以便分析
                    partial_fpath = fpath + '.partial'
                    with open(partial_fpath, 'w', encoding='utf-8') as f:
                        f.write(content)
                    logger.debug(f"[{request_id}] 已保存部分内容")
                except:
                    pass  # 简化错误处理
                finally:
                    # 确保页面被关闭
                    try:
                        await page.close()
                    except:
                        pass
        except Exception as save_error:
            logger.debug(f"[{request_id}] 保存部分内容异常: {str(save_error)}")
        
        # 判断是否应该重试该错误
        if should_retry_error(e):
            max_retries = min(args.retry_times, 5)  # 最多尝试5次
            logger.debug(f"[{request_id}] 最大重试次数: {max_retries}")
            
            if retry_count < max_retries:
                # 实现指数退避策略，随重试次数增加延迟
                base_delay = 2 ** (retry_count + 1)
                jitter = random.uniform(0.5, 1.5)  # 添加抖动，避免请求风暴
                
                if is_timeout_error(e):
                    # 超时错误使用更长的延迟和更大的抖动
                    retry_delay = (base_delay * 2) * jitter
                    logger.info(f"[{request_id}] 超时错误，等待更长时间")
                    # 超时可能是代理问题，尝试刷新代理
                    if retry_count >= 2 and not proxy_mgr.use_local:
                        logger.info(f"[{request_id}] 多次超时，尝试刷新代理...")
                        await proxy_mgr.refresh_proxy()
                elif is_network_error(e):
                    # 网络错误使用较长延迟
                    retry_delay = (base_delay * 1.5) * jitter
                    logger.info(f"[{request_id}] 网络错误，等待较长时间")
                    # 网络错误尝试刷新代理
                    if not proxy_mgr.use_local:
                        logger.info(f"[{request_id}] 网络错误，尝试刷新代理...")
                        await proxy_mgr.refresh_proxy()
                elif is_server_error(e):
                    # 服务器错误使用中等延迟
                    retry_delay = base_delay * jitter
                elif is_client_error(e) and hasattr(e, 'code') and e.code == 429:
                    # 请求过于频繁(429)，使用更长的延迟
                    retry_delay = (base_delay * 3) * jitter
                    # 429错误尝试刷新代理
                    logger.info(f"[{request_id}] 请求过于频繁，尝试刷新代理...")
                    await proxy_mgr.refresh_proxy()
                else:
                    # 其他错误使用普通延迟
                    retry_delay = base_delay * jitter
                
                # 限制最大延迟
                retry_delay = min(retry_delay, max(1.0, args.max_retry_delay))
                
                logger.info(f"[{request_id}] 准备第{retry_count+2}次重试，间隔: {retry_delay:.2f}秒")
                await asyncio.sleep(retry_delay)
                
                # 重试前检查网络连接
                if is_network_error(e) or is_timeout_error(e):
                    logger.info(f"[{request_id}] 重试前检查网络连接...")
                    if not await check_network_connection_async(proxy_mgr):
                        logger.error(f"[{request_id}] 网络连接失败，无法重试！")
                        return False
                
                return await download_missing_paper(paper_id, dirpath, browser, proxy_mgr, retry_count + 1)
        else:
            # 不应该重试的错误，直接返回失败
            logger.error(f"[{request_id}] 此错误类型不适合重试，放弃下载: {url}")
            return False
        
        logger.error(f"[{request_id}] 所有重试都失败，放弃下载: {url}")
        return False

async def check_network_connection_async(proxy_mgr: ProxyManager, url=None, timeout=60):
    """异步检查网络连接是否正常（简化版）"""
    try:
        import socket
        import asyncio
        # 只保留最基本的DNS解析检查
        await asyncio.get_event_loop().getaddrinfo('openreview.net', 443)
        logger.info("✅ 网络基本连通性检查通过")
        return True
    except Exception as e:
        logger.warning(f"⚠️  网络连接检查失败: {str(e)}")
        return False

def parse_years(years_text: str):
    years = []
    for item in years_text.split(','):
        item = item.strip()
        if not item:
            continue
        if item.isdigit():
            years.append(item)
    return years

def build_categories():
    """构建待抓取类别，优先级：显式参数 > 配置文件 > 自动发现。"""
    def normalize_path(path_value: str):
        return path_value if os.path.isabs(path_value) else os.path.join(BASE_DIR, path_value)

    if args.dirpath and args.missing_file:
        return [{
            'dirpath': normalize_path(args.dirpath),
            'missing_file': normalize_path(args.missing_file)
        }]

    categories = []
    if args.categories_file:
        if not os.path.exists(args.categories_file):
            logger.warning(f"类别配置文件不存在: {args.categories_file}")
        else:
            with open(args.categories_file, 'r', encoding='utf-8') as f:
                for raw in f:
                    line = raw.strip()
                    if not line or line.startswith('#'):
                        continue
                    if '|' in line:
                        dirpath, missing_file = [v.strip() for v in line.split('|', 1)]
                    else:
                        dirpath = line
                        missing_file = os.path.join(BASE_DIR, dirpath, 'list.txt')
                    categories.append({'dirpath': normalize_path(dirpath), 'missing_file': normalize_path(missing_file)})
        return categories

    if args.disable_auto_discover:
        return categories

    years = parse_years(args.years)
    year_prefixes = tuple(f"{args.venue_prefix}{year}-" for year in years) if years else (f"{args.venue_prefix}",)
    for entry in sorted(os.listdir(BASE_DIR)):
        full_path = os.path.join(BASE_DIR, entry)
        if not os.path.isdir(full_path):
            continue
        if not entry.startswith(year_prefixes):
            continue
        list_path = os.path.join(full_path, 'list.txt')
        categories.append({
            'dirpath': full_path,
            'missing_file': list_path
        })
    return categories

async def main():
    """主函数"""
    categories = build_categories()
    if not categories:
        logger.error("未找到任何可处理的类别。请提供 --dirpath/--missing_file 或准备好 list.txt 目录。")
        return 0
    
    total_success = 0
    total_failed = 0
    
    # 遍历所有类别进行爬取
    for category in categories:
        missing_file = category['missing_file']
        dirpath = category['dirpath']
        max_concurrent = args.max_concurrent
        
        # 跳过不存在的文件列表
        if not os.path.exists(missing_file):
            logger.warning(f"类别 {dirpath} 的文件列表 {missing_file} 不存在，跳过该类别爬取")
            continue
        
        logger.info(f"\n=== 开始爬取类别: {dirpath} ===")
    
        # 确保目录存在
        if not os.path.exists(dirpath):
            os.makedirs(dirpath)
    
        # 初始化代理管理器
        logger.info("初始化代理管理器...")
        await proxy_manager.initialize()
    
        # 读取缺失文件列表
        all_files = []
        with open(missing_file, 'r') as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        # 尝试解析JSON格式的数据结构
                        data = json.loads(line)
                        if isinstance(data, list) and len(data) >= 2:
                            links = data[1]
                            if isinstance(links, list) and links:
                                # 从第一个链接中提取id
                                first_link = links[0]
                                if '/forum?id=' in first_link:
                                    paper_id = first_link.split('/forum?id=')[-1]
                                    all_files.append(paper_id)
                    except json.JSONDecodeError:
                        # 如果不是JSON格式，尝试解析旧格式：forumXXXX.html
                        if line.startswith('forum') and line.endswith('.html'):
                            paper_id = line[5:-5]  # 去掉'forum'前缀和'.html'后缀
                            all_files.append(paper_id)
    
        # 检查已下载的文件，只保留未下载的
        missing_files = []
        existing_files = []
        for paper_id in all_files:
            fname = f"forum{paper_id}.html"
            fpath = os.path.join(dirpath, fname)
            if not os.path.exists(fpath):
                missing_files.append(paper_id)
            else:
                existing_files.append(paper_id)
        
        # 去重并保持顺序
        missing_files = list(dict.fromkeys(missing_files))
        existing_files = list(dict.fromkeys(existing_files))
        
        logger.info(f"共需要下载 {len(missing_files)} 个缺失文件")
        if args.max_tasks > 0:
            missing_files = missing_files[:args.max_tasks]
            logger.info(f"启用 max-tasks={args.max_tasks}，实际下载任务数: {len(missing_files)}")
        logger.info(f"最大并发数: {max_concurrent}")
        logger.info(f"重试次数: {args.retry_times}")
        logger.info(f"页面超时: {args.page_timeout}秒")
        logger.info(f"是否使用Edge: {args.use_edge}")
        logger.info(f"是否无头模式: {args.headless}")
        logger.info(f"当前代理模式: {'本地网络' if proxy_manager.use_local else '代理服务器'}")
        
        # 检查网络连接
        logger.info("检查网络连接...")
        try:
            network_available = await check_network_connection_async(proxy_manager)
            if network_available:
                logger.info("✅ 网络连接检查成功")
            else:
                logger.warning("⚠️  网络连接检查失败，但仍将尝试下载")
                logger.info("可能原因：网络不稳定、代理延迟或网站响应慢")
        except Exception as e:
            logger.error(f"❌ 网络连接检查出错: {e}")
            logger.info("⚠️  将继续尝试下载")
        
        # 创建任务管理器
        task_manager = TaskManager(
            max_concurrent=max_concurrent,
            retry_times=args.retry_times,
            rate_limit_per_min=args.rate_limit,
            request_parallel_limit=args.request_parallel_limit
        )
        
        # 浏览器启动配置
        browser_config = {
            'headless': args.headless,
            'slow_mo': 0,  # 移除慢动作设置，提高速度
            'args': [
                '--disable-blink-features=AutomationControlled',
                '--disable-features=IsolateOrigins,site-per-process',
                '--disable-extensions',
                '--disable-dev-shm-usage',
                '--no-sandbox',
                '--disable-gpu',
                '--window-size=1920,1080',
            ],
            'ignore_default_args': ['--enable-automation'],
        }
        
        # 使用playwright下载文件
        async with async_playwright() as p:
            # 应用全局代理配置（浏览器级别的代理）
            proxy_config = proxy_manager.get_current_proxy_config()
            if proxy_config:
                browser_config['proxy'] = proxy_config
                logger.info(f"浏览器级别代理配置: {proxy_config['server']}")
            
            if args.use_edge:
                # 使用系统已安装的Edge浏览器
                browser_config['executable_path'] = args.edge_path
                browser = await p.chromium.launch(**browser_config)
                logger.info(f"使用系统Edge浏览器: {args.edge_path}")
            else:
                # 使用Playwright内置的Chromium浏览器
                browser = await p.chromium.launch(**browser_config)
                logger.info(f"使用Playwright内置Chromium浏览器")
            
            # 运行任务
            success_count = await task_manager.run_tasks(
                tasks=missing_files,
                task_func=download_missing_paper,
                dirpath=dirpath,
                browser=browser,
                proxy_mgr=proxy_manager
            )
            
            await browser.close()
        
        # 重试失败的任务
        retry_success_count = 0
        final_failed_tasks = list(task_manager.failed_tasks)
        if task_manager.failed_tasks:
            logger.info(f"\n共有 {len(task_manager.failed_tasks)} 个任务下载失败，准备进行额外重试...")
            try:
                async with async_playwright() as p:
                    retry_browser_config = {
                        'headless': args.headless,
                        'slow_mo': random.randint(100, 200),
                        'args': [
                            '--disable-blink-features=AutomationControlled',
                            '--disable-extensions',
                            '--disable-dev-shm-usage',
                            '--no-sandbox',
                            '--disable-gpu',
                        ],
                    }

                    # 应用代理配置
                    proxy_config = proxy_manager.get_current_proxy_config()
                    if proxy_config:
                        retry_browser_config['proxy'] = proxy_config

                    if args.use_edge:
                        retry_browser_config['executable_path'] = args.edge_path
                        browser = await p.chromium.launch(**retry_browser_config)
                    else:
                        browser = await p.chromium.launch(**retry_browser_config)

                    # 重试任务
                    retry_success_count, final_failed_tasks = await task_manager.retry_failed_tasks(
                        task_func=download_missing_paper,
                        dirpath=dirpath,
                        browser=browser,
                        proxy_mgr=proxy_manager
                    )

                    await browser.close()
            except Exception as e:
                logger.exception(f"额外重试阶段启动或执行失败，将保留初始失败列表: {e}")
                retry_success_count = 0
                final_failed_tasks = list(dict.fromkeys(task_manager.failed_tasks))
    
        # 统计当前类别的信息
        stats = task_manager.get_statistics()
        cat_success = task_manager.success_count + retry_success_count
        cat_failed = len(final_failed_tasks)
        cat_time = stats.get('total_time', 0)
        
        logger.info(f"\n=== {dirpath} 类别爬取完成统计 ===")
        logger.info(f"总任务数: {len(missing_files)}")
        logger.info(f"初始成功: {task_manager.success_count}")
        logger.info(f"重试成功: {retry_success_count}")
        logger.info(f"最终成功: {cat_success}")
        logger.info(f"最终失败: {cat_failed}")
        logger.info(f"总耗时: {cat_time:.2f}秒")
        logger.info(f"平均速度: {len(missing_files) / cat_time:.2f}个/秒" if cat_time > 0 else "平均速度: 0个/秒")
        logger.info(f"当前代理模式: {'本地网络' if proxy_manager.use_local else '代理服务器'}")
        
        if cat_failed > 0:
            # 保存当前类别的失败列表
            failed_list_path = os.path.join(dirpath, 'failed_downloads.txt')
            with open(failed_list_path, 'w', encoding='utf-8') as f:
                for paper_id in final_failed_tasks:
                    f.write(f"{paper_id}\n")
            logger.warning(f"{dirpath} 类别仍有 {cat_failed} 个文件下载失败，详情见 {failed_list_path}")
        
        # 累计总数
        total_success += cat_success
        total_failed += cat_failed
    
    # 输出所有类别的总统计
    logger.info(f"\n=== 所有类别爬取完成总统计 ===")
    logger.info(f"总成功数: {total_success}")
    logger.info(f"总失败数: {total_failed}")
    logger.info(f"最终使用网络: {'本地网络' if proxy_manager.use_local else '代理服务器'}")
    
    print(f"\n所有类别爬取完成！共下载 {total_success} 个文件，失败 {total_failed} 个")
    return total_success

if __name__ == '__main__':
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("爬取过程被用户中断")
        print("爬取过程被中断！")
    except Exception as e:
        logger.error(f"程序发生严重错误: {str(e)}")
        logger.debug(f"错误详情: {traceback.format_exc()}")
        print(f"程序发生错误: {str(e)}")
        time.sleep(3)