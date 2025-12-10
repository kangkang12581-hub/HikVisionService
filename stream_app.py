import asyncio
import threading
import time
import os
import sys
from typing import Optional, Dict, Any
import weakref
import gc

import cv2
import numpy as np
from fastapi import FastAPI, Response, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from collections import deque
from contextlib import asynccontextmanager


# 将 HCNetSDK 目录加入路径，便于导入 DevClass
CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
HC_DIR = os.path.join(CURRENT_DIR, "HCNetSDK")
HC_LIB_DIR = os.path.join(HC_DIR, "lib")
HC_LIB_LINUX_DIR = os.path.join(HC_LIB_DIR, "linux")
HC_COM_DIR = os.path.join(HC_LIB_DIR, "HCNetSDKCom")
# Demo 取流示例自带依赖库（备用路径）
HC_DEMO_LIB_DIR = os.path.join(HC_DIR, "Demo/3-Python开发示例/1-预览取流解码Demo/lib")

# 预置运行时库搜索路径（对HCNetSDK至关重要）
ld_paths = [HC_LIB_DIR, HC_LIB_LINUX_DIR, HC_COM_DIR, HC_DEMO_LIB_DIR]
existing_ld = os.environ.get("LD_LIBRARY_PATH", "")
for p in ld_paths:
    if p and p not in existing_ld:
        existing_ld = (existing_ld + ":" + p) if existing_ld else p
os.environ["LD_LIBRARY_PATH"] = existing_ld

if HC_DIR not in sys.path:
    sys.path.insert(0, HC_DIR)

# 预加载关键依赖库，使用 RTLD_GLOBAL 以确保符号可见
try:
    import ctypes
    RTLD_GLOBAL = getattr(ctypes, "RTLD_GLOBAL", 0x100)
    for libname in [
        "libcrypto.so.1.1",
        "libssl.so.1.1",
        "libz.so",
        "libhpr.so",
        "libHCCore.so",
        "libHCGeneralCfgMgr.so",
        "libHCPreview.so",
        "libStreamTransClient.so",
        "libPlayCtrl.so",
        "libSuperRender.so",
        "libhcnetsdk.so",
    ]:
        candidates = [
            os.path.join(HC_LIB_DIR, libname),
            os.path.join(HC_LIB_LINUX_DIR, libname),
            os.path.join(HC_COM_DIR, libname),
            os.path.join(HC_DEMO_LIB_DIR, libname),
        ]
        full = next((p for p in candidates if os.path.exists(p)), None)
        if not full:
            continue
        try:
            ctypes.CDLL(full, mode=RTLD_GLOBAL)
        except OSError:
            pass
except Exception:
    pass

# 使用常规导入；已将 HC_DIR 插入 sys.path 首位，确保优先从该目录加载
from devClass import DevClass  # type: ignore


class FrameCache:
    """多级帧缓存系统"""
    def __init__(self, max_size: int = 5):
        self.cache: Dict[str, bytes] = {}
        self.max_size = max_size
        self.access_times: Dict[str, float] = {}
        self.lock = threading.Lock()
    
    def put(self, quality: str, frame_data: bytes):
        with self.lock:
            if len(self.cache) >= self.max_size:
                # 移除最旧的缓存
                oldest_key = min(self.access_times.keys(), key=lambda k: self.access_times[k])
                self.cache.pop(oldest_key, None)
                self.access_times.pop(oldest_key, None)
            
            self.cache[quality] = frame_data
            self.access_times[quality] = time.time()
    
    def get(self, quality: str) -> Optional[bytes]:
        with self.lock:
            if quality in self.cache:
                self.access_times[quality] = time.time()
                return self.cache[quality]
            return None
    
    def clear(self):
        with self.lock:
            self.cache.clear()
            self.access_times.clear()


class FrameDispatcher:
    """高效的帧分发器"""
    def __init__(self):
        self.subscribers: Dict[str, asyncio.Queue] = {}
        self.lock = asyncio.Lock()
        self.frame_cache = FrameCache(max_size=10)
        self.last_broadcast_time = 0
        self.broadcast_interval = 0.033  # 30fps限制
    
    async def subscribe(self, client_id: str) -> asyncio.Queue:
        async with self.lock:
            if client_id not in self.subscribers:
                self.subscribers[client_id] = asyncio.Queue(maxsize=5)  # 小队列减少内存占用
            return self.subscribers[client_id]
    
    async def unsubscribe(self, client_id: str):
        async with self.lock:
            if client_id in self.subscribers:
                try:
                    # 清空队列
                    while not self.subscribers[client_id].empty():
                        self.subscribers[client_id].get_nowait()
                except asyncio.QueueEmpty:
                    pass
                del self.subscribers[client_id]
    
    async def broadcast_frame(self, frame_data: bytes, quality: str):
        current_time = time.time()
        
        # 限制广播频率
        if current_time - self.last_broadcast_time < self.broadcast_interval:
            return
        
        self.last_broadcast_time = current_time
        
        # 缓存帧数据
        self.frame_cache.put(quality, frame_data)
        
        async with self.lock:
            if not self.subscribers:
                return
            
            # 批量处理订阅者
            tasks = []
            for client_id, queue in list(self.subscribers.items()):
                if not queue.full():
                    try:
                        queue.put_nowait(frame_data)
                    except asyncio.QueueFull:
                        # 队列满，移除该订阅者
                        tasks.append(self.unsubscribe(client_id))
            
            # 异步清理满队列的订阅者
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)
    
    def get_subscriber_count(self) -> int:
        return len(self.subscribers)


class CameraWorker:
    def __init__(self, channel: int = 1, sub_stream: bool = True):
        self.channel = channel
        self.sub_stream = sub_stream
        self.frame_deque: deque[np.ndarray] = deque(maxlen=200)  # 增加缓存帧数
        self.frame_lock = threading.Lock()
        self.dev: Optional[DevClass] = None
        self.thread: Optional[threading.Thread] = None
        self.running = False
        self.active_users = 0
        self.stop_requested = False
        self.frame_task: Optional[asyncio.Task] = None  # 帧处理任务
        
        # 帧分发器
        self.frame_dispatcher = FrameDispatcher()
        
        # 自适应质量配置
        self.quality_levels = {
            'high': {'width': 1280, 'quality': 85, 'max_users': 50},
            'medium': {'width': 960, 'quality': 70, 'max_users': 150},
            'low': {'width': 640, 'quality': 50, 'max_users': 300},
            'very_low': {'width': 480, 'quality': 30, 'max_users': 500}
        }
        self.current_quality = 'high'
        # 摄像头配置（默认空，必须通过配置接口设置）
        self.camera_ip: Optional[str] = None
        self.username: Optional[str] = None
        self.password: str = ""

    def update_config(self, ip: Optional[str] = None, username: Optional[str] = None, password: Optional[str] = None,
                      channel: Optional[int] = None, sub_stream: Optional[bool] = None):
        if ip:
            self.camera_ip = ip
        if username:
            self.username = username
        if password:
            self.password = password
        if channel is not None:
            self.channel = channel
        if sub_stream is not None:
            self.sub_stream = sub_stream

    def start(self):
        if self.running:
            return
        # 未配置IP则拒绝启动
        if not self.camera_ip:
            raise RuntimeError("camera ip not configured")
        self.stop_requested = False
        self.running = True
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()
        
        # 尝试启动帧处理任务（如果事件循环可用）
        try:
            loop = asyncio.get_event_loop()
            if loop.is_running():
                if self.frame_task is None or self.frame_task.done():
                    self.frame_task = loop.create_task(self.process_and_broadcast_frames())
        except RuntimeError:
            # 没有事件循环，任务将在 ensure_started() 中创建
            pass

    def stop(self):
        # 标记停止，促使采集循环尽快退出
        self.stop_requested = True
        self.running = False
        if self.thread and self.thread.is_alive():
            self.thread.join(timeout=2.0)
        # 取消帧处理任务
        if self.frame_task and not self.frame_task.done():
            self.frame_task.cancel()
        self.frame_task = None
        # 彻底释放设备资源，便于再次启动
        try:
            if self.dev:
                self.dev.stopPlay()
                self.dev.LogoutDev()
                self.dev.hikSDK.NET_DVR_Cleanup()
        except Exception:
            pass
        self.dev = None

    def ensure_started(self):
        # 若未运行或设备句柄丢失，强制重启
        if not self.running or self.dev is None:
            try:
                self.stop()
            except Exception:
                pass
            self.start()
        
        # 确保帧处理任务正在运行（在异步上下文中）
        if self.running and (self.frame_task is None or self.frame_task.done()):
            try:
                loop = asyncio.get_event_loop()
                if loop.is_running():
                    self.frame_task = loop.create_task(self.process_and_broadcast_frames())
                    print(f"[HikVisionService] 帧处理任务已启动, running={self.running}, dev={self.dev is not None}")
                else:
                    print(f"[HikVisionService] 警告: 事件循环未运行，无法启动帧处理任务")
            except RuntimeError as e:
                print(f"[HikVisionService] 无法获取事件循环: {e}")
    
    def get_adaptive_quality(self):
        """根据用户数量自适应调整质量"""
        user_count = self.active_users
        
        for level in ['high', 'medium', 'low', 'very_low']:
            if user_count <= self.quality_levels[level]['max_users']:
                self.current_quality = level
                return self.quality_levels[level]
        
        # 如果超过最大用户数，使用最低质量
        self.current_quality = 'very_low'
        return self.quality_levels['very_low']

    def _run(self):
        try:
            # 确保在 HCNetSDK 目录下运行，便于相对路径加载依赖
            try:
                os.chdir(HC_DIR)
            except Exception:
                pass
            self.dev = DevClass(self.frame_deque, self.frame_lock)
            self.dev.SetSDKInitCfg()
            self.dev.hikSDK.NET_DVR_Init()
            self.dev.GeneralSetting()

            # 设备登录参数（可通过 /api/stream/config 动态配置）
            ip_bytes = (self.camera_ip or "").encode('utf-8')
            user_bytes = (self.username or "").encode('utf-8')
            pwd_bytes = (self.password or "").encode('utf-8')
            if not ip_bytes:
                raise RuntimeError("camera ip not configured")
            self.dev.LoginDev(ip=ip_bytes, username=user_bytes, pwd=pwd_bytes)
            self.dev.startPlay()

            start_log_time = time.time()
            while self.running and not self.stop_requested:
                # 取流与解码在 SDK 回调中完成，这里只做保活/节流
                if time.time() - start_log_time > 5.0:
                    with self.frame_lock:
                        q_len = len(self.frame_deque)
                    print(f"[HikVisionService] frame deque size: {q_len}, active_users: {self.active_users}, subscribers: {self.frame_dispatcher.get_subscriber_count()}")
                    start_log_time = time.time()
                time.sleep(0.01)
        except Exception as e:
            print(f"[HikVisionService] camera worker error: {e}")
        finally:
            try:
                if self.dev:
                    self.dev.stopPlay()
                    self.dev.LogoutDev()
                    self.dev.hikSDK.NET_DVR_Cleanup()
            except Exception:
                pass
            print("[HikVisionService] camera worker stopped")

    async def process_and_broadcast_frames(self):
        """处理帧并广播给所有订阅者"""
        print(f"[HikVisionService] 帧处理任务开始运行")
        frame_count = 0
        last_log_time = time.time()
        
        while self.running and not self.stop_requested:
            try:
                frame = self.get_latest_frame()
                if frame is None:
                    # 每5秒记录一次无帧日志
                    if time.time() - last_log_time > 5.0:
                        with self.frame_lock:
                            deque_len = len(self.frame_deque)
                        print(f"[HikVisionService] 等待帧数据... frame_deque长度={deque_len}, running={self.running}, dev={self.dev is not None}")
                        last_log_time = time.time()
                    await asyncio.sleep(0.01)
                    continue
                
                # 获取当前质量配置
                quality_config = self.get_adaptive_quality()
                target_w = quality_config['width']
                quality = quality_config['quality']
                
                # 调整分辨率
                h, w = frame.shape[:2]
                if w > target_w:
                    scale = target_w / float(w)
                    frame = cv2.resize(frame, (target_w, int(h * scale)))
                
                # 编码为JPEG
                ok, buf = cv2.imencode('.jpg', frame, [int(cv2.IMWRITE_JPEG_QUALITY), quality])
                if not ok:
                    continue
                
                jpg_bytes = buf.tobytes()
                
                # 广播给所有订阅者
                await self.frame_dispatcher.broadcast_frame(jpg_bytes, self.current_quality)
                
                frame_count += 1
                if frame_count % 100 == 0:
                    print(f"[HikVisionService] 已处理 {frame_count} 帧, 订阅者数量={self.frame_dispatcher.get_subscriber_count()}")
                
            except Exception as e:
                print(f"[HikVisionService] frame processing error: {e}")
                import traceback
                traceback.print_exc()
                await asyncio.sleep(0.1)

    def get_latest_frame(self) -> Optional[np.ndarray]:
        with self.frame_lock:
            if not self.frame_deque:
                return None
            # 取最新帧（从右侧取，保持最新）
            try:
                return self.frame_deque.pop()
            except IndexError:
                return None


@asynccontextmanager
async def lifespan(app: FastAPI):
    # startup: nothing special, lazy start when clients connect
    try:
        yield
    finally:
        # shutdown: ensure worker is stopped
        try:
            worker.stop()
        except Exception:
            pass


app = FastAPI(title="HikVision Stream Service", lifespan=lifespan)

# 允许前端开发端口跨域（可按需扩展）
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost",
        "http://127.0.0.1",
        "*"  # 如需严格控制，请去掉通配并只保留需要的域
    ],
    allow_credentials=True,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)
worker = CameraWorker()


## on_event deprecated; handled in lifespan above


@app.get("/api/stream/info")
async def stream_info():
    data = {
        "streaming_service": {
            "service": "HikVisionService",
            "service_stats": {
                "active_users": worker.active_users,
                "running": worker.running,
            }
        }
    }
    return JSONResponse(data)


# 更新摄像头配置
@app.post("/api/stream/config")
async def update_stream_config(request: Request):
    try:
        try:
            data = await request.json()
        except Exception as e:
            print(f"[HikVisionService] 解析请求 JSON 失败: {e}")
            data = {}

        ip = (data.get("ip") or data.get("cameraIp") or data.get("camera_ip") or "").strip()
        username = (data.get("username") or "").strip() or None
        password = (data.get("password") or "").strip() or None
        channel = data.get("channel")
        sub_stream = data.get("subStream") if "subStream" in data else data.get("sub_stream")

        # 应用新配置
        try:
            worker.update_config(
                ip=ip or None,
                username=username,
                password=password,
                channel=channel if isinstance(channel, int) else None,
                sub_stream=bool(sub_stream) if sub_stream is not None else None,
            )
        except Exception as e:
            print(f"[HikVisionService] 更新配置失败: {e}")
            return JSONResponse({
                "status": "error",
                "message": f"更新配置失败: {str(e)}"
            }, status_code=500)

        # 若服务正在运行，为确保切换到新摄像头，执行一次快速重启
        if worker.running:
            try:
                before = worker.active_users
                worker.stop()
                # 若仍有用户，立即重启
                if before > 0:
                    worker.active_users = before
                    worker.start()
            except Exception as e:
                # 记录重启异常，但仍返回配置已更新
                print(f"[HikVisionService] 重启服务时出错（忽略）: {e}")

        return JSONResponse({
            "status": "ok",
            "applied": {
                "ip": worker.camera_ip,
                "username": worker.username,
                "channel": worker.channel,
                "subStream": worker.sub_stream,
                "running": worker.running
            }
        })
    except Exception as e:
        print(f"[HikVisionService] 配置接口异常: {e}")
        import traceback
        traceback.print_exc()
        return JSONResponse({
            "status": "error",
            "message": f"配置接口异常: {str(e)}"
        }, status_code=500)


async def mjpeg_generator(request: Request):
    boundary = "frame"
    last_log_time = time.time()
    client_id = f"mjpeg_{id(request)}"
    
    # 订阅帧分发器
    frame_queue = await worker.frame_dispatcher.subscribe(client_id)
    
    try:
        while True:
            # 客户端已断开则退出生成器
            try:
                if await request.is_disconnected():
                    break
            except Exception:
                break

            # 如果没有运行且存在订阅者，则启动
            if not worker.running and worker.active_users > 0:
                worker.start()

            try:
                # 从队列获取帧数据，设置超时
                frame_data = await asyncio.wait_for(frame_queue.get(), timeout=1.0)
                
                yield (
                    b"--" + boundary.encode() + b"\r\n"
                    + b"Content-Type: image/jpeg\r\n"
                    + f"Content-Length: {len(frame_data)}\r\n\r\n".encode()
                    + frame_data + b"\r\n"
                )

                # 限频日志
                if time.time() - last_log_time > 5.0:
                    try:
                        print(f"[HikVisionService] mjpeg sent frame to {client_id}, active_users: {worker.active_users}")
                    except Exception:
                        pass
                    last_log_time = time.time()
                    
            except asyncio.TimeoutError:
                # 超时，继续等待
                continue
            except Exception as e:
                print(f"[HikVisionService] mjpeg generator error: {e}")
                await asyncio.sleep(0.1)
                continue
                
    finally:
        # 清理订阅
        await worker.frame_dispatcher.unsubscribe(client_id)


@app.get("/api/stream/mjpeg")
async def stream_mjpeg(request: Request):
    # 记录用户连接数
    worker.active_users += 1
    print(f"[HikVisionService] MJPEG 客户端连接, active_users={worker.active_users}")
    worker.ensure_started()
    
    # 确保帧处理任务正在运行
    if worker.running and (worker.frame_task is None or worker.frame_task.done()):
        try:
            loop = asyncio.get_event_loop()
            if loop.is_running():
                worker.frame_task = loop.create_task(worker.process_and_broadcast_frames())
                print(f"[HikVisionService] 在 MJPEG 连接时启动帧处理任务")
        except Exception as e:
            print(f"[HikVisionService] 启动帧处理任务失败: {e}")

    async def streamer():
        try:
            async for chunk in mjpeg_generator(request):
                yield chunk
        finally:
            worker.active_users = max(0, worker.active_users - 1)
            # 如果无人观看，稍后停止
            async def delayed_stop():
                await asyncio.sleep(3.0)
                if worker.active_users == 0:
                    worker.stop()
            asyncio.create_task(delayed_stop())

    headers = {
        "Cache-Control": "no-cache, no-store, must-revalidate",
        "Pragma": "no-cache",
        "Connection": "keep-alive",
        "X-Accel-Buffering": "no",
        "Access-Control-Allow-Origin": "*",
        "Access-Control-Expose-Headers": "Content-Length"
    }
    try:
        print("[HikVisionService] mjpeg client connected")
    except Exception:
        pass
    return StreamingResponse(
        streamer(),
        media_type="multipart/x-mixed-replace; boundary=frame",
        headers=headers,
    )


# 获取当前快照（单帧）
@app.get("/api/stream/snapshot")
async def stream_snapshot():
    # 若未运行，先启动并等待一帧
    if not worker.running or worker.dev is None:
        worker.active_users += 1
        worker.ensure_started()

    # 等待获取一帧，最多 2 秒
    deadline = time.time() + 2.0
    frame = None
    while time.time() < deadline:
        frame = worker.get_latest_frame()
        if frame is not None:
            break
        await asyncio.sleep(0.02)

    if frame is None:
        return JSONResponse({"error": "no frame"}, status_code=503)

    # 编码 JPEG 返回
    try:
        h, w = frame.shape[:2]
        target_w = 1280
        if w > target_w:
            scale = target_w / float(w)
            frame = cv2.resize(frame, (target_w, int(h * scale)))
        ok, buf = cv2.imencode('.jpg', frame, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
        if not ok:
            return JSONResponse({"error": "encode failed"}, status_code=500)
        return Response(content=buf.tobytes(), media_type="image/jpeg")
    finally:
        # 如果是由于快照而临时启动的，减少计数并考虑停止
        if worker.active_users > 0:
            worker.active_users -= 1
        if worker.active_users == 0 and worker.running:
            # 异步延迟关闭，避免频繁启停
            async def delayed_stop():
                await asyncio.sleep(1.0)
                if worker.active_users == 0:
                    worker.stop()
            asyncio.create_task(delayed_stop())


# 显式启动（可选）
@app.post("/api/stream/start")
async def api_stream_start():
    if not worker.camera_ip:
        return JSONResponse({"status": "error", "message": "camera ip not configured"}, status_code=400)
    if not worker.username:
        return JSONResponse({"status": "error", "message": "camera username not configured"}, status_code=400)
    try:
        worker.ensure_started()
        return JSONResponse({"status": "started", "running": worker.running})
    except Exception as e:
        return JSONResponse({"status": "error", "message": str(e)}, status_code=500)


# 显式停止：清零活跃用户并停止后台取流
@app.post("/api/stream/stop")
async def api_stream_stop():
    try:
        before = worker.active_users
        worker.active_users = 0
        worker.stop()
        print(f"[HikVisionService] stop endpoint called: before_active={before}, after_active={worker.active_users}, running={worker.running}")
        return JSONResponse({"status": "stopped", "running": worker.running, "active_users": worker.active_users})
    except Exception as e:
        return JSONResponse({"status": "error", "message": str(e)}, status_code=500)

# 兼容占位的 WebRTC 接口（尚未实现）
@app.post("/webrtc/offer")
async def webrtc_offer():
    return JSONResponse({"error": "WebRTC not implemented; use /api/stream/mjpeg"}, status_code=501)

# 新增：截取当前帧作为图片（用于报警邮件）
@app.get("/api/snapshot")
async def get_snapshot():
    """
    获取当前视频流的快照
    Get current frame snapshot for alarm notifications
    """
    try:
        if not worker or not worker.running:
            return JSONResponse({"error": "Stream not running"}, status_code=503)
        
        # 获取最新的一帧
        latest_frame = worker.get_latest_frame()
        
        if latest_frame is None:
            return JSONResponse({"error": "No frame available"}, status_code=503)
        
        # 编码为 JPEG
        success, buffer = cv2.imencode('.jpg', latest_frame, [cv2.IMWRITE_JPEG_QUALITY, 90])
        
        if not success:
            return JSONResponse({"error": "Failed to encode frame"}, status_code=500)
        
        # 返回图片
        return Response(
            content=buffer.tobytes(),
            media_type="image/jpeg",
            headers={
                "Content-Disposition": f"inline; filename=snapshot_{int(time.time())}.jpg"
            }
        )
    except Exception as e:
        print(f"[ERROR] Snapshot failed: {e}")
        return JSONResponse({"error": str(e)}, status_code=500)


@app.post("/api/snapshot/direct")
async def get_direct_snapshot(request: Request):
    """
    直接从指定摄像头获取截图（使用直接抓图API，不启动视频流）
    Get snapshot directly from specified camera using NET_DVR_CaptureJPEGPicture_NEW API
    
    请求参数:
    {
        "ip": "192.168.1.100",
        "username": "admin",
        "password": "password123",
        "channel": 1  // 可选，默认1
    }
    """
    import base64
    
    try:
        # 解析请求参数
        try:
            data = await request.json()
        except Exception as e:
            return JSONResponse({
                "error": "Invalid JSON",
                "message": str(e)
            }, status_code=400)
        
        camera_ip = data.get("ip", "").strip()
        username = data.get("username", "admin").strip()
        password = data.get("password", "").strip()
        channel = data.get("channel", 1)
        
        if not camera_ip:
            return JSONResponse({
                "error": "Missing required parameter: ip"
            }, status_code=400)
        
        print(f"[HikVisionService] 直接抓图API: IP={camera_ip}, User={username}, Channel={channel}")
        
        # 创建临时设备实例（不启动视频流）
        temp_deque = deque(maxlen=1)  # 不需要帧队列
        temp_lock = threading.Lock()
        temp_dev = DevClass(temp_deque, temp_lock)
        
        try:
            # 初始化SDK
            try:
                os.chdir(HC_DIR)
            except Exception:
                pass
            
            temp_dev.SetSDKInitCfg()
            temp_dev.hikSDK.NET_DVR_Init()
            temp_dev.GeneralSetting()
            
            # 登录设备
            ip_bytes = camera_ip.encode('utf-8')
            user_bytes = username.encode('utf-8')
            pwd_bytes = password.encode('utf-8')
            
            temp_dev.LoginDev(ip=ip_bytes, username=user_bytes, pwd=pwd_bytes)
            
            if temp_dev.iUserID < 0:
                error_code = temp_dev.hikSDK.NET_DVR_GetLastError()
                return JSONResponse({
                    "error": "Login failed",
                    "message": f"设备登录失败，错误码: {error_code}"
                }, status_code=503)
            
            print(f"[HikVisionService] 设备登录成功: {camera_ip}")
            
            # 使用直接抓图API（不启动视频流）
            image_data = temp_dev.captureSnapshotDirect(channel=channel, pic_size=255, pic_quality=0)
            
            if image_data is None or len(image_data) == 0:
                return JSONResponse({
                    "error": "Capture failed",
                    "message": "抓图失败，请检查摄像头连接和通道号"
                }, status_code=503)
            
            print(f"[HikVisionService] 直接抓图成功: {camera_ip}, 大小={len(image_data)} bytes")
            
            # 返回图片
            return Response(
                content=image_data,
                media_type="image/jpeg",
                headers={
                    "Content-Disposition": f"inline; filename=snapshot_{camera_ip}_{int(time.time())}.jpg"
                }
            )
            
        finally:
            # 清理资源
            try:
                temp_dev.LogoutDev()
                temp_dev.hikSDK.NET_DVR_Cleanup()
                print(f"[HikVisionService] 临时设备已清理: {camera_ip}")
            except Exception as e:
                print(f"[HikVisionService] 清理临时设备失败: {e}")
                
    except Exception as e:
        print(f"[HikVisionService] 直接抓图失败: {e}")
        import traceback
        traceback.print_exc()
        return JSONResponse({
            "error": "Snapshot failed",
            "message": str(e)
        }, status_code=500)


@app.post("/api/snapshot/site")
async def get_site_snapshots(request: Request):
    """
    获取指定站点的所有摄像头截图（使用直接抓图API，支持多摄像头）
    Get snapshots from all cameras for a specific site using direct capture API
    
    请求参数:
    {
        "site_id": 1,
        "cameras": [
            {
                "camera_type": "internal",  // 摄像头类型：internal（机内）或 global（全局）
                "ip": "192.168.1.100",
                "username": "admin",
                "password": "password123",
                "channel": 1  // 可选，默认1
            },
            {
                "camera_type": "global",
                "ip": "192.168.1.101",
                "username": "admin",
                "password": "password123"
            }
        ]
    }
    
    返回:
    {
        "site_id": 1,
        "timestamp": "2024-01-01T12:00:00",
        "snapshots": [
            {
                "camera_type": "internal",
                "camera_ip": "192.168.1.100",
                "success": true,
                "image_data": "base64_encoded_image_data",
                "size_bytes": 12345,
                "error": null
            },
            {
                "camera_type": "global",
                "camera_ip": "192.168.1.101",
                "success": false,
                "image_data": null,
                "size_bytes": 0,
                "error": "Connection timeout"
            }
        ],
        "total_cameras": 2,
        "successful_snapshots": 1,
        "failed_snapshots": 1
    }
    """
    import base64
    
    try:
        # 解析请求参数
        try:
            data = await request.json()
        except Exception as e:
            return JSONResponse({
                "error": "Invalid JSON",
                "message": str(e)
            }, status_code=400)
        
        site_id = data.get("site_id")
        cameras = data.get("cameras", [])
        
        if not site_id:
            return JSONResponse({
                "error": "Missing required parameter: site_id"
            }, status_code=400)
        
        if not cameras or not isinstance(cameras, list):
            return JSONResponse({
                "error": "Missing or invalid parameter: cameras (must be a non-empty array)"
            }, status_code=400)
        
        print(f"[HikVisionService] 站点 {site_id} 请求直接抓图，摄像头数量: {len(cameras)}")
        
        # 存储所有截图结果
        snapshots = []
        successful_count = 0
        failed_count = 0
        
        # 为每个摄像头获取截图（并发处理）
        def capture_single_camera_sync(camera_config):
            """单个摄像头抓图任务（同步函数）"""
            camera_type = camera_config.get("camera_type", "unknown")
            camera_ip = camera_config.get("ip", "").strip()
            username = camera_config.get("username", "admin").strip()
            password = camera_config.get("password", "").strip()
            channel = camera_config.get("channel", 1)
            
            snapshot_result = {
                "camera_type": camera_type,
                "camera_ip": camera_ip,
                "success": False,
                "image_data": None,
                "size_bytes": 0,
                "error": None
            }
            
            if not camera_ip:
                snapshot_result["error"] = "Missing camera IP address"
                return snapshot_result
            
            print(f"[HikVisionService] 正在获取 {camera_type} 摄像头直接抓图: {camera_ip}")
            
            # 创建临时设备实例（不启动视频流）
            temp_deque = deque(maxlen=1)
            temp_lock = threading.Lock()
            temp_dev = None
            
            try:
                temp_dev = DevClass(temp_deque, temp_lock)
                
                # 初始化SDK
                try:
                    os.chdir(HC_DIR)
                except Exception:
                    pass
                
                temp_dev.SetSDKInitCfg()
                temp_dev.hikSDK.NET_DVR_Init()
                temp_dev.GeneralSetting()
                
                # 登录设备
                ip_bytes = camera_ip.encode('utf-8')
                user_bytes = username.encode('utf-8')
                pwd_bytes = password.encode('utf-8')
                
                temp_dev.LoginDev(ip=ip_bytes, username=user_bytes, pwd=pwd_bytes)
                
                if temp_dev.iUserID < 0:
                    error_code = temp_dev.hikSDK.NET_DVR_GetLastError()
                    snapshot_result["error"] = f"设备登录失败，错误码: {error_code}"
                    print(f"[HikVisionService] {camera_type} 摄像头登录失败: {camera_ip}, 错误码: {error_code}")
                    return snapshot_result
                
                print(f"[HikVisionService] {camera_type} 摄像头登录成功: {camera_ip}")
                
                # 使用直接抓图API（不启动视频流）
                image_data = temp_dev.captureSnapshotDirect(channel=channel, pic_size=255, pic_quality=0)
                
                if image_data is None or len(image_data) == 0:
                    snapshot_result["error"] = "抓图失败，请检查摄像头连接和通道号"
                    print(f"[HikVisionService] {camera_type} 摄像头抓图失败: {camera_ip}")
                else:
                    # 转换为 base64
                    image_base64 = base64.b64encode(image_data).decode('utf-8')
                    
                    snapshot_result["success"] = True
                    snapshot_result["image_data"] = image_base64
                    snapshot_result["size_bytes"] = len(image_data)
                    
                    print(f"[HikVisionService] {camera_type} 摄像头直接抓图成功: {camera_ip}, 大小={len(image_data)} bytes")
                
            except Exception as e:
                snapshot_result["error"] = str(e)
                print(f"[HikVisionService] {camera_type} 摄像头抓图异常: {camera_ip}, 错误: {e}")
                import traceback
                traceback.print_exc()
            
            finally:
                # 清理资源
                if temp_dev:
                    try:
                        temp_dev.LogoutDev()
                        temp_dev.hikSDK.NET_DVR_Cleanup()
                    except Exception as e:
                        print(f"[HikVisionService] 清理 {camera_type} 摄像头资源失败: {e}")
            
            return snapshot_result
        
        # 并发处理所有摄像头（使用线程池执行同步函数）
        loop = asyncio.get_event_loop()
        capture_tasks = [
            loop.run_in_executor(None, capture_single_camera_sync, cam) 
            for cam in cameras
        ]
        snapshot_results = await asyncio.gather(*capture_tasks, return_exceptions=True)
        
        # 处理结果
        for result in snapshot_results:
            if isinstance(result, Exception):
                # 任务异常
                snapshots.append({
                    "camera_type": "unknown",
                    "camera_ip": "unknown",
                    "success": False,
                    "image_data": None,
                    "size_bytes": 0,
                    "error": str(result)
                })
                failed_count += 1
            else:
                snapshots.append(result)
                if result["success"]:
                    successful_count += 1
                else:
                    failed_count += 1
        
        # 构建响应
        response_data = {
            "site_id": site_id,
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "snapshots": snapshots,
            "total_cameras": len(cameras),
            "successful_snapshots": successful_count,
            "failed_snapshots": failed_count
        }
        
        print(f"[HikVisionService] 站点 {site_id} 直接抓图完成: 成功 {successful_count}/{len(cameras)}")
        
        return JSONResponse(response_data)
        
    except Exception as e:
        print(f"[HikVisionService] 站点直接抓图接口异常: {e}")
        import traceback
        traceback.print_exc()
        return JSONResponse({
            "error": "Site snapshot failed",
            "message": str(e)
        }, status_code=500)


if __name__ == "__main__":
    import uvicorn
    
    # 优化配置以支持300+用户
    uvicorn.run(
        app, 
        host="0.0.0.0",
        port=5500,
        workers=1,  # 单进程避免共享状态问题
        loop="uvloop",  # 使用更高效的事件循环
        http="httptools",  # 使用更高效的HTTP解析器
        limit_concurrency=500,  # 提高并发连接限制
        limit_max_requests=1000,  # 限制每个worker的最大请求数
        timeout_keep_alive=30,  # 保持连接超时时间
        backlog=2048,  # 增加监听队列大小
        access_log=False  # 关闭访问日志以提高性能
    )


