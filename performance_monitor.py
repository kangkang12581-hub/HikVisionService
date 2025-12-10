#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
性能监控和优化工具
用于监控300+用户并发时的系统性能
"""

import psutil
import time
import asyncio
import aiohttp
import json
from typing import Dict, List
import logging

class PerformanceMonitor:
    def __init__(self):
        self.logger = logging.getLogger(__name__)
        self.monitoring = False
        self.metrics = {
            'cpu_usage': [],
            'memory_usage': [],
            'network_io': [],
            'active_connections': [],
            'frame_rate': [],
            'timestamp': []
        }
    
    async def get_system_metrics(self) -> Dict:
        """获取系统性能指标"""
        cpu_percent = psutil.cpu_percent(interval=1)
        memory = psutil.virtual_memory()
        network = psutil.net_io_counters()
        
        return {
            'cpu_usage': cpu_percent,
            'memory_usage': memory.percent,
            'memory_available': memory.available / (1024**3),  # GB
            'network_bytes_sent': network.bytes_sent,
            'network_bytes_recv': network.bytes_recv,
            'timestamp': time.time()
        }
    
    async def get_service_metrics(self) -> Dict:
        """获取服务性能指标"""
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get('http://localhost:5500/api/stream/info') as response:
                    if response.status == 200:
                        data = await response.json()
                        return data.get('streaming_service', {}).get('service_stats', {})
        except Exception as e:
            self.logger.error(f"获取服务指标失败: {e}")
            return {}
    
    async def monitor_performance(self, duration: int = 300):
        """监控系统性能"""
        self.monitoring = True
        start_time = time.time()
        
        self.logger.info(f"开始性能监控，持续 {duration} 秒")
        
        while self.monitoring and (time.time() - start_time) < duration:
            try:
                # 获取系统指标
                system_metrics = await self.get_system_metrics()
                
                # 获取服务指标
                service_metrics = await self.get_service_metrics()
                
                # 记录指标
                self.metrics['cpu_usage'].append(system_metrics['cpu_usage'])
                self.metrics['memory_usage'].append(system_metrics['memory_usage'])
                self.metrics['active_connections'].append(service_metrics.get('active_users', 0))
                self.metrics['timestamp'].append(system_metrics['timestamp'])
                
                # 输出当前状态
                print(f"CPU: {system_metrics['cpu_usage']:.1f}% | "
                      f"内存: {system_metrics['memory_usage']:.1f}% | "
                      f"活跃连接: {service_metrics.get('active_users', 0)} | "
                      f"可用内存: {system_metrics['memory_available']:.1f}GB")
                
                # 性能警告
                if system_metrics['cpu_usage'] > 80:
                    self.logger.warning(f"CPU使用率过高: {system_metrics['cpu_usage']:.1f}%")
                
                if system_metrics['memory_usage'] > 85:
                    self.logger.warning(f"内存使用率过高: {system_metrics['memory_usage']:.1f}%")
                
                await asyncio.sleep(5)  # 每5秒监控一次
                
            except Exception as e:
                self.logger.error(f"监控过程中出错: {e}")
                await asyncio.sleep(5)
        
        self.monitoring = False
        self.logger.info("性能监控结束")
    
    def generate_report(self) -> Dict:
        """生成性能报告"""
        if not self.metrics['cpu_usage']:
            return {"error": "没有监控数据"}
        
        report = {
            'monitoring_duration': self.metrics['timestamp'][-1] - self.metrics['timestamp'][0],
            'avg_cpu_usage': sum(self.metrics['cpu_usage']) / len(self.metrics['cpu_usage']),
            'max_cpu_usage': max(self.metrics['cpu_usage']),
            'avg_memory_usage': sum(self.metrics['memory_usage']) / len(self.metrics['memory_usage']),
            'max_memory_usage': max(self.metrics['memory_usage']),
            'avg_active_connections': sum(self.metrics['active_connections']) / len(self.metrics['active_connections']),
            'max_active_connections': max(self.metrics['active_connections']),
            'total_samples': len(self.metrics['cpu_usage'])
        }
        
        return report
    
    def save_metrics(self, filename: str = None):
        """保存监控数据到文件"""
        if filename is None:
            filename = f"performance_metrics_{int(time.time())}.json"
        
        with open(filename, 'w', encoding='utf-8') as f:
            json.dump(self.metrics, f, indent=2, ensure_ascii=False)
        
        self.logger.info(f"监控数据已保存到: {filename}")


class LoadBalancer:
    """简单的负载均衡器配置建议"""
    
    @staticmethod
    def get_nginx_config():
        """生成Nginx负载均衡配置"""
        config = """
upstream hikvision_backend {
    server 127.0.0.1:5500 weight=1 max_fails=3 fail_timeout=30s;
    # 可以添加更多后端服务器
    # server 127.0.0.1:5501 weight=1 max_fails=3 fail_timeout=30s;
}

server {
    listen 80;
    server_name your-domain.com;
    
    # 增加连接限制
    limit_conn_zone $binary_remote_addr zone=conn_limit_per_ip:10m;
    limit_conn conn_limit_per_ip 20;
    
    # 限制请求频率
    limit_req_zone $binary_remote_addr zone=req_limit_per_ip:10m rate=10r/s;
    limit_req zone=req_limit_per_ip burst=20 nodelay;
    
    location /api/stream/ {
        proxy_pass http://hikvision_backend;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        
        # 优化代理设置
        proxy_buffering off;
        proxy_cache off;
        proxy_read_timeout 300s;
        proxy_send_timeout 300s;
        
        # 支持长连接
        proxy_http_version 1.1;
        proxy_set_header Connection "";
    }
}
"""
        return config
    
    @staticmethod
    def get_system_optimization():
        """系统优化建议"""
        return {
            "系统参数优化": {
                "文件描述符限制": "ulimit -n 65536",
                "TCP连接优化": """
echo 'net.core.somaxconn = 65536' >> /etc/sysctl.conf
echo 'net.core.netdev_max_backlog = 5000' >> /etc/sysctl.conf
echo 'net.ipv4.tcp_max_syn_backlog = 65536' >> /etc/sysctl.conf
sysctl -p
""",
                "内存优化": "增加swap空间，调整vm.swappiness参数"
            },
            "应用优化": {
                "工作进程数": "根据CPU核心数设置，建议为CPU核心数*2",
                "连接池大小": "根据内存大小调整，建议每个进程最多500连接",
                "缓存策略": "启用多级缓存，减少重复编码"
            }
        }


async def main():
    """主函数"""
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
    )
    
    monitor = PerformanceMonitor()
    
    print("=== 海康威视视频流性能监控工具 ===")
    print("1. 开始性能监控")
    print("2. 生成Nginx配置")
    print("3. 显示系统优化建议")
    
    choice = input("请选择操作 (1-3): ").strip()
    
    if choice == "1":
        duration = int(input("监控时长（秒，默认300）: ") or "300")
        await monitor.monitor_performance(duration)
        
        # 生成报告
        report = monitor.generate_report()
        print("\n=== 性能报告 ===")
        for key, value in report.items():
            print(f"{key}: {value}")
        
        # 保存数据
        monitor.save_metrics()
        
    elif choice == "2":
        lb = LoadBalancer()
        config = lb.get_nginx_config()
        print("\n=== Nginx负载均衡配置 ===")
        print(config)
        
        with open("nginx_hikvision.conf", "w") as f:
            f.write(config)
        print("配置已保存到 nginx_hikvision.conf")
        
    elif choice == "3":
        lb = LoadBalancer()
        suggestions = lb.get_system_optimization()
        print("\n=== 系统优化建议 ===")
        for category, items in suggestions.items():
            print(f"\n{category}:")
            for key, value in items.items():
                print(f"  {key}: {value}")


if __name__ == "__main__":
    asyncio.run(main())
