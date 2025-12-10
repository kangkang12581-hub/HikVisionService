# coding=utf-8
import time
from HCNetSDK import *
from PlayCtrl import *
import os
import numpy as np
from collections import deque
import cv2
from ctypes import cast, POINTER, c_ubyte, c_int

class DevClass:
    def __init__(self,frame_deque, frame_lock):
        self.hikSDK, self.playM4SDK = self.LoadSDK()  # 加载sdk库
        self.iUserID = -1  # 登录句柄
        self.lRealPlayHandle = -1  # 预览句柄
        self.wincv = None  # windows环境下的参数
        self.win = None  # 预览窗口
        self.FuncDecCB = None  # 解码回调
        self.PlayCtrlPort = C_LONG(-1)  # 播放通道号
        self.basePath = ''  # 基础路径
        self.preview_file = ''  # linux预览取流保存路径
        self.funcRealDataCallBack_V30 = REALDATACALLBACK(self.RealDataCallBack_V30)  # 预览回调函数
        # self.msg_callback_func = MSGCallBack_V31(self.g_fMessageCallBack_Alarm)  # 注册回调函数实现
        self.frame_deque = frame_deque
        self.frame_lock = frame_lock
    def LoadSDK(self):
        hikSDK = None
        playM4SDK = None
        # 使用系统默认路径加载，配合 LD_LIBRARY_PATH 与同级依赖
        try:
            hikSDK = load_library(netsdkdllpath)
            playM4SDK = load_library(playM4dllpath)
        except OSError as e:
            print('动态库加载失败****', e)

        return hikSDK, playM4SDK

    # 设置SDK初始化依赖库路径
    def SetSDKInitCfg(self):
        # 设置HCNetSDKCom组件库和SSL库加载路径
        if sys_platform == 'windows':
            basePath = os.getcwd().encode('gbk')
            strPath = basePath + b'\lib'
            sdk_ComPath = NET_DVR_LOCAL_SDK_PATH()
            sdk_ComPath.sPath = strPath
            print('strPath: ', strPath)
            if self.hikSDK.NET_DVR_SetSDKInitCfg(NET_SDK_INIT_CFG_TYPE.NET_SDK_INIT_CFG_SDK_PATH.value,
                                                 byref(sdk_ComPath)):
                print('NET_DVR_SetSDKInitCfg: 2 Succ')
            if self.hikSDK.NET_DVR_SetSDKInitCfg(NET_SDK_INIT_CFG_TYPE.NET_SDK_INIT_CFG_LIBEAY_PATH.value,
                                                 create_string_buffer(strPath + b'\libcrypto-1_1-x64.dll')):
                print('NET_DVR_SetSDKInitCfg: 3 Succ')
            if self.hikSDK.NET_DVR_SetSDKInitCfg(NET_SDK_INIT_CFG_TYPE.NET_SDK_INIT_CFG_SSLEAY_PATH.value,
                                                 create_string_buffer(strPath + b'\libssl-1_1-x64.dll')):
                print('NET_DVR_SetSDKInitCfg: 4 Succ')
        else:
            basePath = os.getcwd().encode('utf-8')
            strPath = basePath + b'/lib' # test only
            sdk_ComPath = NET_DVR_LOCAL_SDK_PATH()
            sdk_ComPath.sPath = strPath
            print(f'sdkcompath: {sdk_ComPath.sPath}')
            if self.hikSDK.NET_DVR_SetSDKInitCfg(NET_SDK_INIT_CFG_TYPE.NET_SDK_INIT_CFG_SDK_PATH.value,
                                                 byref(sdk_ComPath)):
                print('NET_DVR_SetSDKInitCfg: 2 Succ')
            if self.hikSDK.NET_DVR_SetSDKInitCfg(NET_SDK_INIT_CFG_TYPE.NET_SDK_INIT_CFG_LIBEAY_PATH.value,
                                                 create_string_buffer(strPath + b'/libcrypto.so.1.1')):
                print('NET_DVR_SetSDKInitCfg: 3 Succ')
            if self.hikSDK.NET_DVR_SetSDKInitCfg(NET_SDK_INIT_CFG_TYPE.NET_SDK_INIT_CFG_SSLEAY_PATH.value,
                                                 create_string_buffer(strPath + b'/libssl.so.1.1')):
                print('NET_DVR_SetSDKInitCfg: 4 Succ')
        self.basePath = basePath

    # 通用设置，日志/回调事件类型等
    def GeneralSetting(self):

        # 日志的等级（默认为0）：0-表示关闭日志，1-表示只输出ERROR错误日志，2-输出ERROR错误信息和DEBUG调试信息，3-输出ERROR错误信息、DEBUG调试信息和INFO普通信息等所有信息
        # self.hikSDK.NET_DVR_SetLogToFile(3, b'./SdkLog_Python/', False)
        self.hikSDK.NET_DVR_SetLogToFile(3, bytes('./SdkLog_Python/', encoding="utf-8"), False)

    # 登录设备
    def LoginDev(self, ip, username, pwd):
        # 登录参数，包括设备地址、登录用户、密码等
        struLoginInfo = NET_DVR_USER_LOGIN_INFO()
        struLoginInfo.bUseAsynLogin = 0  # 同步登录方式
        struLoginInfo.sDeviceAddress = ip  # 设备IP地址
        struLoginInfo.wPort = 8000  # 设备服务端口
        struLoginInfo.sUserName = username  # 设备登录用户名
        struLoginInfo.sPassword = pwd  # 设备登录密码
        struLoginInfo.byLoginMode = 0

        # 设备信息, 输出参数
        struDeviceInfoV40 = NET_DVR_DEVICEINFO_V40()

        self.iUserID = self.hikSDK.NET_DVR_Login_V40(byref(struLoginInfo), byref(struDeviceInfoV40))
        if self.iUserID < 0:
            print("Login failed, error code: %d" % self.hikSDK.NET_DVR_GetLastError())
            self.hikSDK.NET_DVR_Cleanup()
        else:
            print('登录成功，设备序列号：%s' % str(struDeviceInfoV40.struDeviceV30.sSerialNumber, encoding="utf8").rstrip('\x00'))

    # 登出设备
    def LogoutDev(self):
        if self.iUserID > -1:
            # 撤销布防，退出程序时调用
            self.hikSDK.NET_DVR_Logout(self.iUserID)

    def DecCBFun(self, nPort, pBuf, nSize, pFrameInfo, nUser, nReserved2):
        # 解码回调函数（兼容多种YUV格式，统一转换为BGR）
        try:
            nWidth = pFrameInfo.contents.nWidth
            nHeight = pFrameInfo.contents.nHeight
            nType = pFrameInfo.contents.nType  # 3: YV12, 1: I420 等

            if sys_platform == 'linux':
                yuv_data = np.frombuffer(pBuf[:nSize], dtype=np.uint8)
                if yuv_data.size <= 0 or nWidth <= 0 or nHeight <= 0:
                    return
                # 统一按 (h*3/2, w) 视图
                frame_yuv = yuv_data.reshape((nHeight * 3 // 2, nWidth))

                # 根据类型选择色彩转换
                if nType == 3:  # YV12
                    bgr_frame = cv2.cvtColor(frame_yuv, cv2.COLOR_YUV2BGR_YV12)
                elif nType == 1:  # I420
                    bgr_frame = cv2.cvtColor(frame_yuv, cv2.COLOR_YUV2BGR_I420)
                else:
                    # 未知/其他类型，尽量按 I420 兜底
                    bgr_frame = cv2.cvtColor(frame_yuv, cv2.COLOR_YUV2BGR_I420)

                with self.frame_lock:
                    self.frame_deque.append(bgr_frame)
        except Exception as _e:
            # 低频日志：仅在异常时打印一次关键信息，避免刷屏
            try:
                print(f"DecCBFun error: type={pFrameInfo.contents.nType}, size={nSize}, wh={pFrameInfo.contents.nWidth}x{pFrameInfo.contents.nHeight}")
            except Exception:
                print("DecCBFun error: unexpected")
        #time.sleep(0.025)
    def get_frame(self):
        with self.frame_lock:
            return self.frame_deque.popleft()

    # 将视频流保存到本地
    def writeFile(self, filePath, pBuffer, dwBufSize):
        # 使用memmove函数将指针数据读到数组中
        data_array = (c_byte * dwBufSize)()
        memmove(data_array, pBuffer, dwBufSize)

        # 判断文件路径是否存在
        if not os.path.exists(filePath):
            # 如果不存在，使用 open() 函数创建一个空文件
            open(filePath, "w").close()

        preview_file_output = open(filePath, 'ab')
        preview_file_output.write(data_array)
        preview_file_output.close()

    def RealDataCallBack_V30(self, lPlayHandle, dwDataType, pBuffer, dwBufSize, pUser):
        # 码流回调函数
        if sys_platform == 'linux':
            # 码流回调函数
            if dwDataType == NET_DVR_SYSHEAD:
                self.playM4SDK.PlayM4_SetStreamOpenMode(self.PlayCtrlPort, 0)
                # 设置流播放模式
                if self.playM4SDK.PlayM4_OpenStream(self.PlayCtrlPort, pBuffer, dwBufSize, 10*1024 * 1024):
                    self.FuncDecCB = DECCBFUNWIN(self.DecCBFun)
                    self.playM4SDK.PlayM4_SetDecCallBackExMend(self.PlayCtrlPort, self.FuncDecCB, None, 0, None)
                    if self.playM4SDK.PlayM4_Play(self.PlayCtrlPort, 0):
                        print('play sucess')
                    else:
                        print('play failed')
                else:
                    print(f'播放库打开流失败, 错误码：{self.playM4SDK.PlayM4_GetLastError(self.PlayCtrlPort)}')
            elif dwDataType == NET_DVR_STREAMDATA:
                self.playM4SDK.PlayM4_InputData(self.PlayCtrlPort, pBuffer, dwBufSize)
                time.sleep(0.01)
            else:
                print(u'其他数据,长度:', dwBufSize)
        elif sys_platform == 'windows':
            if dwDataType == NET_DVR_SYSHEAD:
                # 设置流播放模式
                self.playM4SDK.PlayM4_SetStreamOpenMode(self.PlayCtrlPort, 0)
                # 打开码流，送入40字节系统头数据
                if self.playM4SDK.PlayM4_OpenStream(self.PlayCtrlPort, pBuffer, dwBufSize, 1024 * 1024):
                    # 设置解码回调，可以返回解码后YUV视频数据
                    self.FuncDecCB = DECCBFUNWIN(self.DecCBFun)
                    self.playM4SDK.PlayM4_SetDecCallBackExMend(self.PlayCtrlPort, self.FuncDecCB, None, 0, None)
                    # 开始解码播放
                    if self.playM4SDK.PlayM4_Play(self.PlayCtrlPort, self.wincv.winfo_id()):
                        print(u'播放库播放成功')
                    else:
                        print(u'播放库播放失败')
                else:
                    print(f'播放库打开流失败, 错误码：{self.playM4SDK.PlayM4_GetLastError(self.PlayCtrlPort)}')
            elif dwDataType == NET_DVR_STREAMDATA:
                self.playM4SDK.PlayM4_InputData(self.PlayCtrlPort, pBuffer, dwBufSize)
            else:
                print(u'其他数据,长度:', dwBufSize)

    def startPlay(self):
        # 获取一个播放句柄
        if self.playM4SDK is None:
            raise RuntimeError('PlayCtrl未成功加载，无法获取端口。请检查 libPlayCtrl.so 及其依赖是否可被加载。')
        if not self.playM4SDK.PlayM4_GetPort(byref(self.PlayCtrlPort)):
            print(f'获取播放库句柄失败, 错误码：{self.playM4SDK.PlayM4_GetLastError(self.PlayCtrlPort)}')

        if sys_platform == 'linux':
            # 开始预览
            preview_info = NET_DVR_PREVIEWINFO()
            preview_info.hPlayWnd = 0
            preview_info.lChannel = 1  # 通道号
            preview_info.dwStreamType = 1  # 0主码流 1 SUBFRAME
            preview_info.dwLinkMode = 0  # 0 TCP 1UDP
            preview_info.bBlocked = 0  # 阻塞取流

            # 开始预览并且设置回调函数回调获取实时流数据
            self.lRealPlayHandle = self.hikSDK.NET_DVR_RealPlay_V40(self.iUserID, byref(preview_info),
                                                                    self.funcRealDataCallBack_V30,
                                                                    None)
            if self.lRealPlayHandle < 0:
                print('Open preview fail, error code is: %d' % self.hikSDK.NET_DVR_GetLastError())
                # 登出设备
                self.hikSDK.NET_DVR_Logout(self.iUserID)
                # 释放资源
                self.hikSDK.NET_DVR_Cleanup()
                exit()

        elif sys_platform == 'windows':
            import tkinter
            from tkinter import Button

            # 创建窗口
            self.win = tkinter.Tk()
            # 固定窗口大小
            self.win.resizable(0, 0)
            self.win.overrideredirect(True)

            sw = self.win.winfo_screenwidth()
            # 得到屏幕宽度
            sh = self.win.winfo_screenheight()
            # 得到屏幕高度

            # 窗口宽高
            ww = 512
            wh = 384
            x = (sw - ww) / 2
            y = (sh - wh) / 2
            self.win.geometry("%dx%d+%d+%d" % (ww, wh, x, y))

            # 创建退出按键
            b = Button(self.win, text='退出', command=self.win.quit)
            b.pack()
            # 创建一个Canvas，设置其背景色为白色
            self.wincv = tkinter.Canvas(self.win, bg='white', width=ww, height=wh)
            self.wincv.pack()

            # 开始预览
            preview_info = NET_DVR_PREVIEWINFO()
            preview_info.hPlayWnd = 0
            preview_info.lChannel = 1  # 通道号
            preview_info.dwStreamType = 0  # 主码流
            preview_info.dwLinkMode = 0  # TCP
            preview_info.bBlocked = 1  # 阻塞取流

            # 开始预览并且设置回调函数回调获取实时流数据
            self.lRealPlayHandle = self.hikSDK.NET_DVR_RealPlay_V40(self.iUserID, byref(preview_info),
                                                                    self.funcRealDataCallBack_V30,
                                                                    None)
            if self.lRealPlayHandle < 0:
                print('Open preview fail, error code is: %d' % self.hikSDK.NET_DVR_GetLastError())
                # 登出设备
                self.hikSDK.NET_DVR_Logout(self.iUserID)
                # 释放资源
                self.hikSDK.NET_DVR_Cleanup()
                exit()

            # show Windows
            self.win.mainloop()

    def stopPlay(self):
        # 关闭预览
        self.hikSDK.NET_DVR_StopRealPlay(self.lRealPlayHandle)

        # 停止解码，释放播放库资源
        if self.PlayCtrlPort.value > -1:
            self.playM4SDK.PlayM4_Stop(self.PlayCtrlPort)
            self.playM4SDK.PlayM4_CloseStream(self.PlayCtrlPort)
            self.playM4SDK.PlayM4_FreePort(self.PlayCtrlPort)
            self.PlayCtrlPort = C_LONG(-1)
    
    def captureSnapshotDirect(self, channel=1, pic_size=255, pic_quality=0):
        """
        直接抓图（不启动视频流）- 使用 NET_DVR_CaptureJPEGPicture_NEW API
        推荐用于报警截图等单次截图场景
        
        Args:
            channel: 通道号，默认1
            pic_size: 图片尺寸，0=CIF, 1=QCIF, 2=D1, 3=720P, 4=1080P, 255=自动
            pic_quality: 图片质量，0=最好，1=较好，2=一般
        
        Returns:
            bytes: JPEG图片数据，失败返回None
        """
        if self.iUserID < 0:
            raise RuntimeError("设备未登录，无法抓图")
        
        try:
            # 初始化JPEG参数
            jpegpara = NET_DVR_JPEGPARA()
            jpegpara.wPicSize = pic_size
            jpegpara.wPicQuality = pic_quality
            
            # 创建缓冲区（8MB足够）
            buffer_size = 8 * 1024 * 1024
            buff = (c_ubyte * buffer_size)()
            byte_array = cast(buff, POINTER(c_ubyte))
            ret = c_int(0)
            
            # 声明函数参数类型（如果SDK库支持）
            try:
                if hasattr(self.hikSDK, 'NET_DVR_CaptureJPEGPicture_NEW'):
                    # 设置函数签名
                    self.hikSDK.NET_DVR_CaptureJPEGPicture_NEW.argtypes = [
                        C_LONG,              # lUserID
                        C_LONG,              # lChannel
                        LPNET_DVR_JPEGPARA,  # lpJpegPara
                        POINTER(c_ubyte),     # sJpegPicBuffer
                        C_DWORD,             # dwPicSize
                        POINTER(c_int)       # lpSizeReturned
                    ]
                    self.hikSDK.NET_DVR_CaptureJPEGPicture_NEW.restype = C_BOOL
            except Exception:
                pass  # 如果设置失败，继续尝试调用
            
            # 调用抓图API
            success = self.hikSDK.NET_DVR_CaptureJPEGPicture_NEW(
                self.iUserID,
                channel,
                byref(jpegpara),
                byte_array,
                buffer_size,
                byref(ret)
            )
            
            if success:
                image_size = ret.value
                if image_size > 0 and image_size <= buffer_size:
                    # 返回图片数据
                    return bytearray(buff)[:image_size]
                else:
                    print(f"[DevClass] 抓图返回大小异常: {image_size}")
                    return None
            else:
                error_code = self.hikSDK.NET_DVR_GetLastError()
                print(f"[DevClass] 抓图失败，错误码: {error_code}")
                return None
                
        except AttributeError:
            # API不存在，尝试使用旧版本
            print("[DevClass] NET_DVR_CaptureJPEGPicture_NEW 不存在，尝试使用旧版本API")
            return self._captureSnapshotLegacy(channel, pic_size, pic_quality)
        except Exception as e:
            print(f"[DevClass] 抓图异常: {e}")
            import traceback
            traceback.print_exc()
            return None
    
    def _captureSnapshotLegacy(self, channel=1, pic_size=255, pic_quality=0):
        """
        使用旧版本抓图API（保存到临时文件）
        """
        try:
            import tempfile
            temp_file = tempfile.NamedTemporaryFile(delete=False, suffix='.jpg')
            temp_file.close()
            file_path = temp_file.name.encode('utf-8')
            
            jpegpara = NET_DVR_JPEGPARA()
            jpegpara.wPicSize = pic_size
            jpegpara.wPicQuality = pic_quality
            
            success = self.hikSDK.NET_DVR_CaptureJPEGPicture(
                self.iUserID,
                channel,
                byref(jpegpara),
                file_path
            )
            
            if success:
                # 读取文件内容
                with open(temp_file.name, 'rb') as f:
                    image_data = f.read()
                # 删除临时文件
                os.unlink(temp_file.name)
                return image_data
            else:
                error_code = self.hikSDK.NET_DVR_GetLastError()
                print(f"[DevClass] 旧版本抓图失败，错误码: {error_code}")
                # 清理临时文件
                if os.path.exists(temp_file.name):
                    os.unlink(temp_file.name)
                return None
        except Exception as e:
            print(f"[DevClass] 旧版本抓图异常: {e}")
            return None


if __name__ == '__main__':
    dev = devClass()
    dev.SetSDKInitCfg()  # 设置SDK初始化依赖库路径
    dev.hikSDK.NET_DVR_Init()  # 初始化sdk
    dev.GeneralSetting()  # 通用设置，日志，回调函数等
    # dev.LoginDev(ip=b'192.168.30.102', username=b"adobeking", pwd=b"pozhi316@123")  # 登录设备
    dev.LoginDev(ip=b'192.168.30.102', username=b"adobeking", pwd=b"pozhi316@123")  # 登录设备

    dev.startPlay(playTime=5)  # playTime用于linux环境控制预览时长，windows环境无效
    dev.stopPlay()
    dev.LogoutDev()
    # 释放资源
    dev.hikSDK.NET_DVR_Cleanup()
