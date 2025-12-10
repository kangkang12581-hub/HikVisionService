# coding=utf-8
import time
from HCNetSDK import *
import numpy as np
import numpy.ctypeslib as ctl
import ctypes
from ctypes import byref

import struct
import av
import threading
from collections import namedtuple, deque
from typing import Any
import queue

# 定义数据结构
PackStartCode = namedtuple('PackStartCode', ['start_code', 'stream_id'])
LittleEndianSize = namedtuple('LittleEndianSize', ['length', 'byte1', 'byte2'])
ProgramStreamPackHeader = namedtuple('ProgramStreamPackHeader', ['pack_start', 'buf', 'stuffinglen'])
ProgramStreamMap = namedtuple('ProgramStreamMap', ['pack_start', 'pack_length'])
ProgramStreamE = namedtuple('ProgramStreamE', ['pack_start', 'pack_length', 'pack_info1', 'stuffing_length'])


# define the decoder
class Decoder:
    def __init__(self):
        self.codec = av.CodecContext.create('h264','r')
        # self.codec.thread_type = 'AUTO'
        # self.codec.thread_type = 'FRAME'
        self.codec.thread_type = 'SLICE'
        self.codec.thread_count = 4
        self.last_key_frame = None

    def decode(self,parser_frame):
        try:
            # check if the h264 data is valid
            if not parser_frame or len(parser_frame) < 100: # test only, fillter the small data
                return None

            # check start code 00 00 01 or 00 00 00 01
            has_start_code = False
            if parser_frame.startswith(b'\x00\x00\x01'):
                has_start_code = True
            
            elif parser_frame.startswith(b'\x00\x00\x00\x01'):
                has_start_code = True

            # test only, not necessary
            # if not has_start_code:
            #     # check SPS PPPS I frame etc.
            #     parser_frame[:0] = b'\x00\x00\x00\x01'

            # create packet and decode
            packet = av.Packet(parser_frame)
            
            # try to decode
            frames = []
            try:
                frames = self.codec.decode(packet)
            except Exception as err:
                print(f'**** decode error : {err}')
                try:
                    self.codec = av.CodecContext.create('h264','r')
                    self.codec.thread_type = 'SLICE'
                    self.codec.thread_count = 4
                    frames = self.codec.decode(packet)
                except Exception as e:
                    print('initiaized decoder failed')
                    return None

            decoded_frames = []
            for frame in frames:
                if isinstance(frame,av.VideoFrame):
                    try:
                        cv_frame = frame.to_ndarray(format='bgr24')
                        if cv_frame is not None and len(cv_frame.shape) == 3:
                            decoded_frames.append(cv_frame)
                            if self._is_key_frame(parser_frame):
                                self.last_key_frame = cv_frame
                    except Exception as err:
                        print(f'Error: {err}')
            
            # return last valid frame
            if decoded_frames:
                return decoded_frames[-1]
            else:
                if self.last_key_frame is not None:
                    return self.last_key_frame.copy()
                return None
        except Exception as err:
            return None

    def _is_key_frame(self,frame_data):
        if len(frame_data) < 5:
            return False

        # start find start code
        start_pos = 0
        while start_pos < len(frame_data) -4:
            if frame_data[start_pos:start_pos+3] == b'\x00\x00\x01' or (start_pos +4 <= len(frame_data) and frame_data[start_pos:start_pos+4] == b'\x00\x00\x00\x01'):

                # calculate nal unit
                nal_offset = 4 if frame_data[start_pos:start_pos+4] == b'\x00\x00\x00\x01' else 3
                if start_pos + nal_offset < len(frame_data):
                    nal_unit_type = frame_data[start_pos + nal_offset] & 0x1F

                    # idr key frame
                    if nal_unit_type == 5:
                        return True

                    # sps pps
                    if nal_unit_type == 7 or nal_unit_type == 8:
                        return True
                start_pos += nal_offset + 1
            else:
                start_pos += 1
        return False
    
class PSStreamParser:
    def __init__(self, max_frame_size=2*1920*1080, num_worker_threads=4):
        self.max_frame_size = max_frame_size
        self.ps_buffer = bytearray()
        self.is_first = True
        self.frame_queue = deque([],40)
        self.h264_frame = bytearray()
        self.queue_lock = threading.Lock() 
        
        # create PS queue for rtp packet
        self.ps_packet_queue = queue.Queue(maxsize=100)

        # create worker threads
        self.worker_threads = []
        self.stop_event = threading.Event()


        for _ in range(num_worker_threads):
            thread = threading.Thread(target=self._worker_loop)
            thread.daemon = True
            thread.start()
            self.worker_threads.append(thread)
    
    def _worker_loop(self):
        # test only 31th Aug
        self.start_count_time: float = 0
        while not self.stop_event.is_set():
            try:
                if time.time() > self.start_count_time + 1.0:
                    print(f'Queue Size: {self.ps_packet_queue.qsize()}')
                    self.start_count_time = time.time()
                packet = self.ps_packet_queue.get(timeout=0.1)
                if packet is None:
                    self.ps_packet_queue.task_done()
                    break
                self.process_ps_packet(packet)
                # self.ps_packet_queue.task_done()
            except queue.Empty:
                time.sleep(0.1)
                continue
            except Exception as e:
                continue
            time.sleep(0.05)
        print(f'{threading.current_thread().name}  stopped')
    def add_ps_packet(self,packet):
        try:
            if self.ps_packet_queue.full():
                try:
                    self.ps_packet_queue.get_nowait()
                    # self.ps_packet_queue.task_done()
                except queue.Empty:
                    pass
            self.ps_packet_queue.put_nowait(packet)
        except Exception as e:
            print(f'Error adding packet to queue: {e}')
    
    def stop_workers(self):
        # self.ps_packet_queue.join() # wait for all queue task done
        self.stop_event.set()
        # for _ in range(len(self.worker_threads)):
        #     self.ps_packet_queue.put(None)

        for thread in self.worker_threads:
            thread.join(timeout=1.0)

    # clear all buffers
    def clear_datas(self):
        self.ps_buffer.clear()
        self.frame_queue.clear()
        self.h264_frame.clear()
        # self.ps_packet_queue.clear()

    def _parse_program_stream_pack_header(self, data):
        """解析PS包头"""
        if len(data) < 14: # test only ,org is 14
            return None, 0, 0
        
        # 解析PS包头 (00 00 01 BA)
        pack_start = PackStartCode(
            start_code=bytes(data[0:3]),
            stream_id=data[3]
        )
        
        # 获取填充长度 (第14字节的低3位)
        stuffing_len: Any = data[13] & 0x07
        
        # 计算有效数据起始位置和长度
        next_start: Any  = 14 + stuffing_len
        left_length: Any  = len(data) - next_start
        
        if left_length <= 0:
            return None, 0, 0
            
        return data[next_start:], left_length, next_start
    
    def _parse_program_stream_map(self, data):
        """解析PSM包"""
        if len(data) < 6:
            return None, 0, None, 0
        
        # 解析包长度 (小端字节序)
        pack_length = LittleEndianSize(
            length=struct.unpack('>H', bytes(data[4:6]))[0],
            byte1=data[4],
            byte2=data[5]
        )
        
        # 计算剩余长度
        total_length = 6 + pack_length.length
        left_length = len(data) - total_length
        
        if left_length <= 0:
            return None, 0, None, 0
            
        return data[total_length:], left_length, None, 0
    
    def _parse_pes(self, data):
        """解析PES包"""
        if len(data) < 9:
            return None, 0, None, 0
        
        # 解析包长度 (big端字节序)
        pack_length = LittleEndianSize(
            length=struct.unpack('>H', bytes(data[4:6]))[0],
            byte1=data[4],
            byte2=data[5]
        )
        
        # 防止长度越界

        if pack_length.length == 0 or pack_length.length + 6 > len(data):
            pack_length = LittleEndianSize(
                    length=len(data)-6,
                    byte1=data[4],
                    byte2=data[5]
                    )
        
        # PES flag
        pes_header_flags = data[6]
        pes_header_length = data[8] if len(data) > 8 else 0
        
        # 计算有效负载位置和长度
        payload_start = 9 + pes_header_length
        payload_len = pack_length.length - 3 - pes_header_length
        
        if payload_len <= 0 or payload_start >= len(data):
            payload = None
            payload_len = 0
        else:
            payload = data[payload_start:payload_start+payload_len]
        
        # 计算下一个包位置
        total_length = 6 + pack_length.length
        left_length = len(data) - total_length
        
        if left_length <= 0:
            return None, 0, payload, payload_len
            
        return data[total_length:], left_length, payload, payload_len
    
    def _get_h264_from_ps(self, ps_data):
        """从PS流中提取H.264数据"""
        if len(ps_data) < 4 or ps_data[0:4] != b'\x00\x00\x01\xba':
            return bytearray()
        
        # 解析PS包头
        next_data, left_len, _ = self._parse_program_stream_pack_header(ps_data)
        if next_data is None:
            return bytearray()
        
        h264_data = bytearray()
        
        # 循环处理后续包
        while left_len >= 4:
            # 视频PES包 (00 00 01 E0)
            if next_data[0:4] == b'\x00\x00\x01\xe0':
                next_data, left_len, payload, payload_len = self._parse_pes(next_data)
                if payload and payload_len > 0:
                    h264_data.extend(payload)
            
            # PSM包 (00 00 01 BC)
            elif next_data[0:4] == b'\x00\x00\x01\xbc':
                next_data, left_len, _, _ = self._parse_program_stream_map(next_data)
            
            elif next_data[:4] == b'\x00\x00\x01\xbb':
                if left_len >= 6:
                    sys_header_length = struct.unpack('>H',bytes(next_data[4:6]))[0]
                    total_length = 6 + sys_header_length
                    if total_length <= left_len:
                        next_data = next_data[total_length:]
                        left_len = len(next_data)
                    else:
                        break
            
            # 其他包类型，终止解析
            if next_data is None or left_len <= 0:
                break
        return h264_data
    
    def _is_valid_h264_frame(self, frame):
        """检查是否为有效的H.264帧"""
        if not frame or len(frame) < 4:
            return False
        if frame[:3] == b'\x00\x00\x01' or (len(frame) >= 4 and frame[:4] ==b'\x00\x00\x00\x01'):
            
            start_offset = 3 if frame[:3] == b'\x00\x00\x01' else 4
            if len(frame) > start_offset:
                nal_type = frame[start_offset] & 0x1f
                #print(f'nal type is : {nal_type}')
                # 过滤不需要的NALU类型
                # 6: SEI, 9: AUD, 10: EOS, 11: EOB, 12: FILLER
                if nal_type in {9,10,11,12}:
                    return False
                return True
        return False
    
    def process_ps_packet(self, packet):
        """处理接收到的PS数据包"""
        if not packet:
            return
        # 检测PS包头 (00 00 01 BA)
        if packet[:4] == b'\x00\x00\x01\xba':
            # 处理前一帧 (如果不是第一帧)
            if not self.is_first and self.ps_buffer:
                h264_frame = self._get_h264_from_ps(self.ps_buffer)
                # 检查是否为有效的H.264帧
                if self._is_valid_h264_frame(h264_frame):
                    # 将帧放入队列
                    with self.queue_lock:
                        self.frame_queue.append(bytes(h264_frame))
            # 重置缓冲区，开始新帧
            self.ps_buffer = bytearray(packet)
            self.is_first = False
        
        # 非包头数据 (帧中间部分)
        elif not self.is_first:
            # 排除音频和私有数据
            if len(packet) >= 4:
                if packet[0:4] in [b'\x00\x00\x01\xc0', b'\x00\x00\x01\xbd']:
                    return
            
            # 检查缓冲区大小
            if len(self.ps_buffer) + len(packet) > self.max_frame_size:
                raise RuntimeError(f"Frame size exceeds {self.max_frame_size} bytes")
            
            # 追加数据到当前帧
            self.ps_buffer.extend(packet)
    
    def get_frame(self):
        """从队列获取视频帧"""
        with self.queue_lock:
            return self.frame_queue.popleft()


class DevClass:
    def __init__(self,parser_handler):
        self.hikSDK = self.LoadSDK()  # 加载sdk库
        self.iUserID = -1  # 登录句柄
        self.lRealPlayHandle = -1  # 预览句柄
        # self.wincv = None  # windows环境下的参数
        # self.win = None  # 预览窗口
        # self.FuncDecCB = None  # 解码回调
        # self.PlayCtrlPort = C_LONG(-1)  # 播放通道号
        self.basePath = ''  # 基础路径
        self.preview_file = ''  # linux预览取流保存路径
        self.funcRealDataCallBack_V30 = REALDATACALLBACK(self.RealDataCallBack_V30)  # 预览回调函数

        self.parser = parser_handler
        self.filePath = None

    def LoadSDK(self):
        hikSDK = None
        playM4SDK = None
        try:
            print("netsdkdllpath: ", netsdkdllpath)
            hikSDK = load_library(netsdkdllpath)
        except OSError as e:
            print('动态库加载失败', e)
        return hikSDK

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
            strPath = basePath + b'/lib'
            sdk_ComPath = NET_DVR_LOCAL_SDK_PATH()
            sdk_ComPath.sPath = strPath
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

    # 将视频流保存到本地
    def writeFile(self, filePath, pBuffer, dwBufSize):
        # 使用memmove函数将指针数据读到数组中
        data_array = (c_byte * dwBufSize)()
        memmove(data_array, pBuffer, dwBufSize)
        
        # 判断文件路径是否存在
        if not os.path.exists(filePath):
        #     # 如果不存在，使用 open() 函数创建一个空文件
            open(filePath, "w").close()
        preview_file_output = open(filePath, 'a', encoding='utf-8')
        new_array = bytearray()
        for b in data_array:
            b = b & 0xff
            new_array.append(b)
            
        hexstr = ' '.join([f'{b:02x}' for b in new_array]) + '*|*\n'
        preview_file_output.write(hexstr)
        preview_file_output.close()

    def RealDataCallBack_V30(self,lRealPlayHandle,dwDataType,pBuffer,dwBuffSize,pUser):
        """
        海康预览回调函数
        :param lRealHandle: 预览句柄
        :param dwDataType: 数据类型
        :param pBuffer: 数据缓冲区指针
        :param dwBufSize: 数据大小
        :param pUser: 用户数据
        """
        if dwDataType == NET_DVR_SYSHEAD:
            print(f'sys header: {dwBuffSize}')
            #import os
            #path_dir = os.path.abspath(__file__)
            #self.filePath =  './rtppacketext.txt'
        elif dwDataType == NET_DVR_STREAMDATA:
            rtp_packet = bytes(pBuffer[:dwBuffSize])
            self.parser.add_ps_packet(rtp_packet)
            time.sleep(0.02)

    def startPreview(self):
        if sys_platform == 'linux':
            # 开始预览
            preview_info = NET_DVR_PREVIEWINFO()
            preview_info.lChannel = 1  # 通道号
            preview_info.dwStreamType = 0  # 0主码流 1子码流
            preview_info.dwLinkMode = 0  # TCP
            preview_info.hPlayWnd = 0
            preview_info.bBlocked = 0  # 阻塞取流

            # 开始预览并且设置回调函数回调获取实时流数据
            self.lRealPlayHandle = self.hikSDK.NET_DVR_RealPlay_V40(
                self.iUserID, 
                byref(preview_info),
                self.funcRealDataCallBack_V30,
                None)
            if self.lRealPlayHandle < 0:
                print('Open preview fail, error code is: %d' % self.hikSDK.NET_DVR_GetLastError())
                # 登出设备
                self.hikSDK.NET_DVR_Logout(self.iUserID)
                # 释放资源
                self.hikSDK.NET_DVR_Cleanup()
            # return self.lRealPlayHandle
            # time.sleep(10)
            
    def stopPreview(self):
        # 关闭预览
        if self.lRealPlayHandle > -1:
            self.hikSDK.NET_DVR_StopRealPlay(self.lRealPlayHandle)
            self.lRealPlayHandle = -1
        if self.iUserID > 0:
            self.hikSDK.NET_DVR_Logout(self.iUserID)

if __name__ == '__main__':
    import queue
    import threading
    from collections import deque
    rtp_lock = threading.Lock()
    # rtp_deque = queue.Queue(maxsize=10)
    rtp_deque = deque([],20)
    dev = DevClass(rtp_deque,rtp_lock)
    dev.SetSDKInitCfg()  # 设置SDK初始化依赖库路径
    dev.hikSDK.NET_DVR_Init()  # 初始化sdk
    dev.GeneralSetting()  # 通用设置，日志，回调函数等
    dev.LoginDev(ip=b'192.168.30.102', username=b"adobeking", pwd=b"pozhi316@123")  # 登录设备

    # test only
    time.sleep(2)
    dev.startPreview()  # playTime用于linux环境控制预览时长，windows环境无效
    time.sleep(5)
    dev.stopPreview()
    dev.LogoutDev()
    # 释放资源
    dev.hikSDK.NET_DVR_Cleanup()
