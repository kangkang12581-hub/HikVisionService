import base64
import cv2
import threading
import time
from flask import Flask, render_template, request
from flask_socketio import SocketIO, emit
from devrealPlayNew import PSStreamParser, DevClass,Decoder
from collections import deque
# import queue
# from queue import Queue
import os
from io import BytesIO
from PIL import Image

app = Flask(__name__)
socketio = SocketIO(app, async_mode='threading')
# 全局摄像头控制
camera = None
camera_active = False
camera_thread = None
last_frame_time = 0


# init Lock
frame_lock = threading.Lock()
# rtp_lock = threading.Lock()

# init deque
frame_queue_emit = deque([],50)  # 限制队列大小防止内存溢出


# signal to start preview
flag_signal = False

decoder = Decoder()
# 用户会话管理
active_sessions = {}

class UserSession:
    def __init__(self, sid):
        self.sid = sid
        self.active = False
        self.last_active = time.time()
        self.room = sid  # 使用sid作为房间名

def videoMaker():
    filepath = os.path.abspath(__file__)
    dirpath = os.path.dirname(filepath)
    videopath = dirpath + '/video2.avi'
    fourcc = cv2.VideoWriter_fourcc(*'XVID')
    videomaker = cv2.VideoWriter(videopath,fourcc,20,(1920,1080))
    return videomaker

def process_img(img):
    flip_img = cv2.flip(img,0)
    frame_rgb = cv2.cvtColor(flip_img,cv2.COLOR_BGR2RGB)
    pil_image = Image.fromarray(frame_rgb)
    buffer = BytesIO()
    pil_image.save(buffer,format="WEBP",quality=100)
    jpeg_data = buffer.getvalue()
    return jpeg_data


def capture_frames():
    """全局摄像头捕获线程"""
    global camera, camera_active,flag_signal
    # init PSStreamParser inside funtion
    parser = PSStreamParser(max_frame_size=20*1920*1080,num_worker_threads=4)
    dev = DevClass(parser)
    dev.SetSDKInitCfg()
    dev.hikSDK.NET_DVR_Init()
    dev.GeneralSetting()
    dev.LoginDev(ip=b'192.168.30.102', username=b"adobeking", pwd=b"pozhi316@123")
    dev.startPreview()
    time.sleep(3)
    start_time = time.time()
    if dev.lRealPlayHandle > -1:
        print(f"预览已启动, 句柄: {dev.lRealPlayHandle}")
        print("摄像头线程启动")
    
    while True:
        if not flag_signal:
            break
        if not camera_active:
            time.sleep(0.5)
            continue
        
        try:
            parser_frame = parser.get_frame()

            if time.time() - start_time > 1.0:
                start_time = time.time()
                print(f'parser_frame_deque length: {len(parser.frame_queue)}') 

            nparry = decoder.decode(parser_frame)
            if nparry is None:
                time.sleep(0.01)
                continue
            resized_frame = cv2.resize(nparry,(640,480))
            # __, buffer = cv2.imencode('.jpg', nparry)
            # frame_base64 = base64.b64encode(buffer).decode('utf8')
            
            frame_base64 = process_img(resized_frame)
            with frame_lock:
                frame_queue_emit.append(frame_base64)
            
            # print(f'周期时间: {time.time() - start_time}')
            # start_time = time.time()
        except IndexError:
            # print('Error Code 001: deque empty')
            time.sleep(0.01)
            continue
        except TypeError as e:
            print(f'Error code 002: typeErrorr {e}')
            time.sleep(0.01)
            continue
        except cv2.error as e:
            time.sleep(0.01)
            print(f'Error code 003: opencv error: nparry is emptpy')
            continue
        except AttributeError as e:
            print(f'Error code 004: {e}')

        time.sleep(0.02)

    # 清理资源
    parser.stop_workers()
    parser.clear_datas()
    del parser
    dev.stopPreview()
    dev.LogoutDev()
    dev.hikSDK.NET_DVR_Cleanup()
    print("摄像头线程退出")

def send_frame_to_session(session):
    """向特定会话发送帧"""
    while session.active:
        with frame_lock:
            if len(frame_queue_emit) > 0:
                frame = frame_queue_emit.pop()
                #print('frame_queue length:',len(frame_queue_emit))
                socketio.emit('video_frame', {'image': frame}, room=session.room)

        # 控制发送速率
        time.sleep(0.02)

@app.route('/')
def index():
    """主页面"""
    return render_template('index.html')

@app.route('/user/<user_id>')
def user_page(user_id):
    """用户页面"""
    return render_template('user.html', user_id=user_id)

@socketio.on('connect')
def handle_connect():
    """客户端连接事件"""
    sid = request.sid
    print(f'客户端已连接: {sid}')
    
    # 创建新会话
    active_sessions[sid] = UserSession(sid)
    emit('connection_status', {'status': 'connected', 'sid': sid})

@socketio.on('disconnect')
def handle_disconnect():
    """客户端断开连接事件"""
    sid = request.sid
    print(f'客户端已断开: {sid}')
    
    # 清理会话
    if sid in active_sessions:
        session = active_sessions[sid]
        session.active = False
        del active_sessions[sid]

@socketio.on('start_stream')
def handle_start_stream():
    """开始视频流"""
    sid = request.sid
    
    if sid not in active_sessions:
        emit('error', {'message': '会话不存在'}, room=sid)
        return
    
    session = active_sessions[sid]
    
    if not session.active:
        # 启动全局摄像头（如果尚未启动）
        global camera_active, camera_thread, flag_signal
        if not camera_active:
            camera_active = True
            flag_signal = True
            camera_thread = threading.Thread(target=capture_frames)
            camera_thread.daemon = True
            camera_thread.start()
            print("全局摄像头已启动")
            # time.sleep(5.0)
        
        # 启动用户视频流
        session.active = True
        user_thread = threading.Thread(target=send_frame_to_session, args=(session,))
        user_thread.daemon = True
        user_thread.start()
        
        emit('stream_status', {'status': 'started'}, room=sid)
        print(f'用户 {sid[:6]} 开始视频流')

@socketio.on('stop_stream')
def handle_stop_stream():
    global camera_active,flag_signal
    """停止视频流"""
    sid = request.sid
    
    if sid not in active_sessions:
        emit('error', {'message': '会话不存在'}, room=sid)
        return
    
    session = active_sessions[sid]
    
    if session.active:
        session.active = False
        emit('stream_status', {'status': 'stopped'}, room=sid)
        print(f'用户 {sid[:6]} 停止视频流')
        
        # 检查是否还有活动的用户
        active_users = sum(1 for s in active_sessions.values() if s.active)
        
        # 如果没有活动的用户，停止全局摄像头
        if active_users == 0 and camera_active:
            flag_signal = False
            camera_active = False
            print("所有用户已停止，关闭全局摄像头")

@app.route('/favicon.ico')
def favicon():
    return '', 204

if __name__ == '__main__':

    socketio.run(app, host='0.0.0.0', port=5000, debug=True)
