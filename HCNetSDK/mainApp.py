import cv2
import threading
import time
import asyncio
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.templating import Jinja2Templates
from fastapi.staticfiles import StaticFiles
from fastapi.responses import HTMLResponse, FileResponse
import socketio
from collections import deque
from io import BytesIO
from PIL import Image
import logging
from contextlib import asynccontextmanager
from devClass import DevClass

# 配置日志
logging.basicConfig(level=logging.DEBUG)
logger = logging.getLogger(__name__)

main_event_loop = None

# 添加任务管理器类
class TaskManager:
    def __init__(self):
        self.tasks = {}
        self.lock = asyncio.Lock()
    
    async def add_task(self, sid, coro):
        async with self.lock:
            if sid in self.tasks:
                # 如果任务已存在，先取消它
                self.tasks[sid].cancel()
            
            # 创建新任务
            task = asyncio.create_task(coro)
            self.tasks[sid] = task
            
            # 添加完成回调以清理任务
            task.add_done_callback(lambda t: self._remove_task(sid, t))
    
    def _remove_task(self, sid, task):
        async def _remove():
            async with self.lock:
                if sid in self.tasks and self.tasks[sid] == task:
                    del self.tasks[sid]
        
        # 在事件循环中执行删除操作
        asyncio.create_task(_remove())
    
    async def cancel_task(self, sid):
        async with self.lock:
            if sid in self.tasks:
                self.tasks[sid].cancel()
                del self.tasks[sid]
    
    async def cancel_all(self):
        async with self.lock:
            for sid, task in self.tasks.items():
                task.cancel()
            self.tasks.clear()

# 添加帧分发器
class FrameDispatcher:
    def __init__(self):
        self.subscribers = {}  # sid -> asyncio.Queue
        self.lock = asyncio.Lock()
    
    async def subscribe(self, sid):
        async with self.lock:
            if sid not in self.subscribers:
                self.subscribers[sid] = asyncio.Queue(maxsize=10)
            return self.subscribers[sid]
    
    async def unsubscribe(self, sid):
        async with self.lock:
            if sid in self.subscribers:
                try:
                    while True:
                        self.subscribers[sid].get_nowait()
                        self.subscribers[sid].task_done()
                except asyncio.QueueEmpty:
                    pass
                del self.subscribers[sid]
    
    async def broadcast_frame(self, frame):
        async with self.lock:
            disconnected_sids = []
            
            for sid, queue in self.subscribers.items():
                try:
                    # 非阻塞方式放入队列
                    if queue.full():
                        # 队列已满，丢弃最旧的帧
                        try:
                            queue.get_nowait()
                            queue.task_done()
                        except asyncio.QueueEmpty:
                            pass
                    
                    queue.put_nowait(frame)
                except asyncio.QueueFull:
                    # 队列已满，跳过此订阅者
                    logger.warning(f"队列已满，跳过订阅者 {sid}")
                except Exception as e:
                    logger.error(f"向订阅者 {sid} 分发帧时出错: {e}")
                    # 标记为需要断开连接
                    disconnected_sids.append(sid)
            
            # 移除断开连接的订阅者
            for sid in disconnected_sids:
                if sid in self.subscribers:
                    del self.subscribers[sid]

# 全局状态
class CameraState:
    def __init__(self):
        self.camera_active = False
        self.flag_signal = False
        self.frame_queue_emit = deque([], 50)
        self.frame_deque_dev = deque([], 100)
        self.active_sessions = {}
        self.frame_lock = threading.Lock()
        self.dev_lock = threading.Lock()
        self.camera_thread = None
        self.dev = None

# 生命周期管理
@asynccontextmanager
async def lifespan(app: FastAPI):
    global main_event_loop
    main_event_loop = asyncio.get_event_loop()
    # 启动应用
    logger.info("应用启动完成")
    yield
    # 关闭应用
    if camera_state.camera_thread and camera_state.camera_thread.is_alive():
        camera_state.flag_signal = False
        camera_state.camera_thread.join(timeout=2.0)
        logger.info("摄像头线程已停止")
    logger.info("应用关闭完成")


sio = socketio.AsyncServer(async_mode='asgi', cors_allowed_origins="*")
camera_state = CameraState()

# 创建FastAPI应用
app = FastAPI(title="Quincy多用户摄像头服务器", lifespan=lifespan)

# test only

# 配置模板和静态文件
templates = Jinja2Templates(directory="templates")
app.mount("/static", StaticFiles(directory="static"), name="static")

# 创建Socket.IO服务器
#sio_app = ASGIApp(sio, socketio_path='socket.io')
#app.mount('/', sio_app)

task_manager = TaskManager()
# 初始化帧分发器
frame_dispatcher = FrameDispatcher()

class UserSession:
    def __init__(self, sid):
        self.sid = sid
        self.active = False
        self.last_active = time.time()
        self.room = sid

def process_img(img,quality):
    flip_img = cv2.flip(img, 0)
    pil_image = Image.fromarray(flip_img)
    buffer = BytesIO()
    pil_image.save(buffer, format="WEBP", quality=quality)
    jpeg_data = buffer.getvalue()
    return jpeg_data

def capture_frames():
    """全局摄像头捕获线程"""
    logger.info("摄像头线程启动")
    
    # 初始化设备
    camera_state.dev = DevClass(camera_state.frame_deque_dev, camera_state.dev_lock)
    camera_state.dev.SetSDKInitCfg()
    camera_state.dev.hikSDK.NET_DVR_Init()
    camera_state.dev.GeneralSetting()
    camera_state.dev.LoginDev(ip=b'192.168.30.102', username=b"adobeking", pwd=b"pozhi316@123")
    camera_state.dev.startPlay()
    
    time.sleep(1)
    if camera_state.dev.lRealPlayHandle > -1:
        logger.info(f"预览已启动, 句柄: {camera_state.dev.lRealPlayHandle}")
    
    start_time = time.time()
    while camera_state.flag_signal:
        if not camera_state.camera_active:
            time.sleep(0.5)
            continue
        
        try:
            nparry = camera_state.dev.get_frame()
            if time.time() - start_time > 2.0:
                logger.info(f"帧队列长度: {len(camera_state.dev.frame_deque)}")
                start_time = time.time()

            if nparry is None:
                time.sleep(0.01)
                continue
                
            resized_frame = cv2.resize(nparry, (640, 480))

            # adjust the quality based on connection users quantity
            active_connections=sum(1 for s in camera_state.active_sessions.values() if s['active'])
            quality = max(30,100 - active_connections*10)
            frame_data = process_img(resized_frame,quality)

            # 使用帧分发器广播帧
            if main_event_loop and not main_event_loop.is_closed():
                asyncio.run_coroutine_threadsafe(
                    frame_dispatcher.broadcast_frame(frame_data),
                    main_event_loop
                )
        except asyncio.CancelledError:
            logger.add_card_info(f'Task is cancelled: {sid}')
        except IndexError:
            time.sleep(0.01)
            continue
        except TypeError as e:
            logger.error(f'类型错误: {e}')
            time.sleep(0.01)
            continue
        except cv2.error as e:
            time.sleep(0.01)
            logger.error(f'OpenCV错误: {e}')
            continue
        except AttributeError as e:
            logger.error(f'属性错误: {e}')
        except Exception as e:
            time.sleep(0.1)
            logger.exception(f'others error: {e}')
            continue

        time.sleep(0.01)

    # 清理资源
    camera_state.dev.stopPlay()
    camera_state.dev.LogoutDev()
    camera_state.dev.hikSDK.NET_DVR_Cleanup()
    logger.info("摄像头线程退出")

async def send_frame_to_session(sid):
    """向特定会话发送帧"""
    session = camera_state.active_sessions.get(sid)
    if not session:
        return
    logger.info(f"开始向会话 {sid} 发送帧")
    try:
        # 订阅帧
        frame_queue = await frame_dispatcher.subscribe(sid)
        
        while session['active']:
            try:
                # 从订阅队列获取帧
                frame = await asyncio.wait_for(frame_queue.get(), timeout=1.0)
                await sio.emit('video_frame', {'image': frame}, room=session['room'])
                frame_queue.task_done()
            except asyncio.TimeoutError:
                # 超时，检查会话是否仍然活跃
                if not session['active']:
                    break
                continue
            except Exception as e:
                logger.error(f"发送帧时发生错误: {e}")
                await asyncio.sleep(0.01)
            await asyncio.sleep(0.02)
            
    except asyncio.CancelledError:
        logger.info(f"发送任务被取消: {sid}")
    except Exception as e:
        logger.error(f"发送任务发生未预期错误: {e}")
    finally:
        # 取消订阅
        await frame_dispatcher.unsubscribe(sid)
        logger.info(f"停止向会话 {sid} 发送帧")


@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    """主页面"""
    return templates.TemplateResponse("index.html", {"request": request})

@app.get("/user/{user_id}", response_class=HTMLResponse)
async def user_page(request: Request, user_id: str):
    """用户页面"""
    return templates.TemplateResponse("user.html", {"request": request, "user_id": user_id})

@app.get("/favicon.ico")
async def favicon():
    return '', 204

@sio.event
async def connect(sid, environ):
    """客户端连接事件"""
    logger.info(f'客户端已连接: {sid}')
    
    # 创建新会话
    camera_state.active_sessions[sid] = {
            'sid': sid,
            'active': False,
            'last_active': time.time(),
            'room': sid}
    await sio.emit('connection_status', {'status': 'connected', 'sid': sid}, room=sid)

@sio.event
async def disconnect(sid):
    """客户端断开连接事件"""
    logger.info(f'客户端已断开: {sid}')
    
    # 清理会话
    if sid in camera_state.active_sessions:
        session = camera_state.active_sessions[sid]
        session['active'] = False
        del camera_state.active_sessions[sid]

@sio.event
async def start_stream(sid):
    """开始视频流"""
    
    if sid not in camera_state.active_sessions:
        await sio.emit('error', {'message': '会话不存在'}, room=sid)
        return
    
    session = camera_state.active_sessions[sid]
    
    if not session['active']:
        # 启动全局摄像头（如果尚未启动）
        if not camera_state.camera_active:
            camera_state.camera_active = True
            camera_state.flag_signal = True
            camera_state.camera_thread = threading.Thread(
                target=capture_frames, 
                daemon=True
            )
            camera_state.camera_thread.start()
            logger.info("全局摄像头已启动")
        
        # 启动用户视频流
        session['active'] = True

        # 使用任务管理器创建发送任务
        await task_manager.add_task(sid, send_frame_to_session(sid))
        
        await sio.emit('stream_status', {'status': 'started'}, room=sid)
        logger.info(f'用户 {sid[:6]} 开始视频流')

@sio.event
async def stop_stream(sid):
    """停止视频流"""
    
    if sid not in camera_state.active_sessions:
        await sio.emit('error', {'message': '会话不存在'}, room=sid)
        return
    
    session = camera_state.active_sessions[sid]
    
    if session['active']:
        session['active'] = False

        # 取消发送任务
        await task_manager.cancel_task(sid)

        await sio.emit('stream_status', {'status': 'stopped'}, room=sid)
        logger.info(f'用户 {sid[:6]} 停止视频流')
        
        # 检查是否还有活动的用户
        active_users = sum(1 for s in camera_state.active_sessions.values() if s['active'])
        
        # 如果没有活动的用户，停止全局摄像头
        if active_users == 0 and camera_state.camera_active:
            camera_state.flag_signal = False
            camera_state.camera_active = False
            logger.info("所有用户已停止，关闭全局摄像头")

# test only
sio_app = socketio.ASGIApp(sio, other_asgi_app=app)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(sio_app, 
            host="0.0.0.0",
            port=5500, 
            log_level="info", 
            workers=6,  # 根据CPU核心数调整
            limit_concurrency=200,  # 提高并发连接限制
            timeout_keep_alive=10  # 保持连接超时时间
            )
