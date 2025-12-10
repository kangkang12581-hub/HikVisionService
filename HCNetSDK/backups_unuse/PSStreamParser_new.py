import threading
import queue
import time

class PSStreamParser:
    def __init__(self, max_frame_size=2*1920*1080, num_worker_threads=4):
        self.max_frame_size = max_frame_size
        self.ps_buffer = bytearray()
        self.is_first = True
        self.frame_queue = deque([], 20)
        self.h264_frame = bytearray()
        self.queue_lock = threading.Lock()
        
        # 创建线程安全的PS数据包队列
        self.ps_packet_queue = queue.Queue(maxsize=100)
        
        # 创建工作线程
        self.worker_threads = []
        self.stop_event = threading.Event()
        
        for _ in range(num_worker_threads):
            thread = threading.Thread(target=self._worker_loop)
            thread.daemon = True
            thread.start()
            self.worker_threads.append(thread)

    def _worker_loop(self):
        """工作线程循环，处理PS数据包"""
        while not self.stop_event.is_set():
            try:
                # 从队列获取数据包，设置超时以避免永久阻塞
                packet = self.ps_packet_queue.get(timeout=0.1)
                if packet is None:  # 停止信号
                    break
                
                # 处理PS数据包
                self._process_ps_packet(packet)
                self.ps_packet_queue.task_done()
            except queue.Empty:
                continue
            except Exception as e:
                print(f"Error in worker thread: {e}")
                continue

    def add_ps_packet(self, packet):
        """向队列添加PS数据包（生产者方法）"""
        try:
            # 非阻塞方式添加数据包，如果队列满则丢弃最旧的数据包
            if self.ps_packet_queue.full():
                try:
                    self.ps_packet_queue.get_nowait()  # 丢弃最旧的数据包
                    self.ps_packet_queue.task_done()
                except queue.Empty:
                    pass
                    
            self.ps_packet_queue.put_nowait(packet)
        except Exception as e:
            print(f"Error adding packet to queue: {e}")

    def stop_workers(self):
        """停止所有工作线程"""
        self.stop_event.set()
        for _ in range(len(self.worker_threads)):
            self.ps_packet_queue.put(None)  # 发送停止信号
        
        for thread in self.worker_threads:
            thread.join(timeout=1.0)

    def _process_ps_packet(self, packet):
        """处理PS数据包（原process_ps_packet方法的实现）"""
        # 这里是原process_ps_packet方法的实现内容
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
                # 这里可以选择重置缓冲区而不是抛出异常
                self.ps_buffer.clear()
                self.is_first = True
                return
            
            # 追加数据到当前帧
            self.ps_buffer.extend(packet)

    # 保留其他方法不变...