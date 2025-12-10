from flask import Flask, render_template, request
from flask_socketio import SocketIO, emit
import cv2
import base64
import threading
import time
import os
import sys
import numpy as np
from test_main import devClass
# from HCNetSDK import *

app = Flask(__name__)
# app.config['SECRET_KEY'] = 'your_secret_key'
socketio = SocketIO(app, async_mode='threading')

# 视频流状态
stream_active = False
#camera = None

def video_stream_thread():
    global stream_active
    while True:
        if not stream_active:
            print('stopped stream')
            break
        try:
            # nparry = dev.getPictoPointer()
            nparry = dev.getImageonce()
            if nparry is None:
                raise ValueError
        except ValueError:
            print(f'nparry is emptpy')
            continue
        else:
            frame = cv2.imdecode(nparry,cv2.IMREAD_COLOR)

        
        # 调整帧大小 (可选)
        frame = cv2.resize(frame, (1080, 720))
        
        # 转换为JPEG并编码为base64
        _, buffer = cv2.imencode('.jpg', frame, [
            int(cv2.IMWRITE_JPEG_QUALITY), 80
        ])
        jpg_as_text = base64.b64encode(buffer).decode('utf-8')
        
        # 通过WebSocket发送帧
        socketio.emit('frame', {'image': jpg_as_text})
        
        # 控制帧率 (例如30FPS)
        time.sleep(0.1)
@app.route('/')
def index():
    return render_template('socketstream.html')

@socketio.on('connect')
def handle_connect():
    print('客户端连接:', request.sid)

@socketio.on('disconnect')
def handle_disconnect():
    print('客户端断开:', request.sid)

@socketio.on('start_stream')
def handle_start_stream():
    print('******test2****')
    global stream_active
    if not stream_active:
        stream_active = True
        t=threading.Thread(target=video_stream_thread,daemon=True)
        t.start()
        print('start stream ...')

@socketio.on('stop_stream')
def handle_stop_stream():
    global stream_active
    stream_active = False

@app.route('/favicon.ico')
def favicon():
    return '', 204  # 返回空内容(No Content)状态

if __name__ == '__main__':
    dev = devClass()
    dev.SetSDKInitCfg()  # 设置SDK初始化依赖库路径
    dev.hikSDK.NET_DVR_Init()  # 初始化sdk
    dev.GeneralSetting()  # 通用设置，日志，回调函数等
    dev.LoginDev(ip=b'192.168.30.102', username=b"adobeking", pwd=b"pozhi316@123")  # 登录设备
    try:
        socketio.run(app, host='0.0.0.0', port=5000, debug=True)
    except KeyboardInterrupt:
        # 释放摄像头
        dev.LogoutDev()
        dev.hikSDK.NET_DVR_Cleanup()
        print('dev is released')

