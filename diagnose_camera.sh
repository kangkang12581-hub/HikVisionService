#!/bin/bash
# 海康威视摄像头连接诊断脚本

CAMERA_IP="192.168.10.65"
CAMERA_PORT="8000"

echo "========================================="
echo "海康威视摄像头连接诊断"
echo "========================================="
echo ""

# 1. 检查网络连通性
echo "[1] 检查网络连通性 (ping)"
echo "----------------------------------------"
ping -c 4 $CAMERA_IP
PING_RESULT=$?
if [ $PING_RESULT -eq 0 ]; then
    echo "✓ Ping 成功 - 网络可达"
else
    echo "✗ Ping 失败 - 网络不可达或摄像头离线"
fi
echo ""

# 2. 检查端口连通性
echo "[2] 检查端口连通性 (telnet/nc)"
echo "----------------------------------------"
# 尝试使用 nc (netcat)
if command -v nc &> /dev/null; then
    timeout 5 nc -zv $CAMERA_IP $CAMERA_PORT 2>&1
    NC_RESULT=$?
    if [ $NC_RESULT -eq 0 ]; then
        echo "✓ 端口 $CAMERA_PORT 开放"
    else
        echo "✗ 端口 $CAMERA_PORT 无法访问 (可能被防火墙阻止或摄像头服务未运行)"
    fi
elif command -v telnet &> /dev/null; then
    echo "quit" | timeout 5 telnet $CAMERA_IP $CAMERA_PORT 2>&1 | head -n 5
else
    echo "⚠ nc/telnet 命令不可用，跳过端口检查"
fi
echo ""

# 3. 检查路由跟踪
echo "[3] 路由跟踪 (traceroute)"
echo "----------------------------------------"
if command -v traceroute &> /dev/null; then
    traceroute -m 10 -w 2 $CAMERA_IP 2>&1 | head -n 15
else
    echo "⚠ traceroute 命令不可用，跳过"
fi
echo ""

# 4. 检查本地网络配置
echo "[4] 本地网络配置"
echo "----------------------------------------"
echo "本机IP地址:"
ip addr show | grep "inet " | grep -v "127.0.0.1"
echo ""
echo "路由表:"
ip route | grep "192.168.10"
echo ""

# 5. 检查防火墙规则
echo "[5] 防火墙规则检查"
echo "----------------------------------------"
if command -v iptables &> /dev/null; then
    sudo iptables -L -n | grep -i "$CAMERA_IP\|$CAMERA_PORT" || echo "无相关防火墙规则"
else
    echo "⚠ iptables 不可用"
fi
echo ""

# 6. TCP连接测试
echo "[6] TCP连接测试 (curl)"
echo "----------------------------------------"
if command -v curl &> /dev/null; then
    echo "尝试HTTP连接..."
    timeout 5 curl -v --connect-timeout 3 http://$CAMERA_IP:$CAMERA_PORT/ 2>&1 | head -n 20
else
    echo "⚠ curl 不可用"
fi
echo ""

# 7. 建议
echo "========================================="
echo "诊断建议"
echo "========================================="
echo ""
if [ $PING_RESULT -ne 0 ]; then
    echo "❌ 主要问题: 网络不通"
    echo "   建议:"
    echo "   1. 检查摄像头是否开机"
    echo "   2. 检查网线是否连接"
    echo "   3. 检查IP地址配置是否正确"
    echo "   4. 检查路由器/交换机配置"
else
    echo "✓ 网络连通"
    echo "   可能问题:"
    echo "   1. 端口被防火墙阻止"
    echo "   2. 摄像头SDK服务未启动"
    echo "   3. 用户名/密码错误"
    echo "   4. 摄像头并发连接数达到上限"
    echo "   5. SDK超时设置太短 (当前3.5秒)"
    echo ""
    echo "   建议尝试:"
    echo "   - 使用海康官方客户端测试连接"
    echo "   - 检查摄像头Web管理界面是否可访问: http://$CAMERA_IP"
    echo "   - 增加SDK连接超时时间"
    echo "   - 重启摄像头设备"
fi

echo ""
echo "========================================="

