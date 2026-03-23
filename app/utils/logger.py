import logging
import os
from datetime import datetime

class GUILogHandler(logging.Handler):
    """自定义日志处理器，将日志发送到 GUI 信号"""
    def __init__(self, signal_callback):
        super().__init__()
        self.signal_callback = signal_callback

    def emit(self, record):
        msg = self.format(record)
        self.signal_callback(msg)

def setup_logger(log_file_path: str, gui_signal_callback=None):
    """设置双向日志记录器"""
    logger = logging.getLogger("RPGMakerTool")
    logger.setLevel(logging.INFO)
    
    # 清除旧的处理器
    if logger.hasHandlers():
        logger.handlers.clear()

    # 1. 文件处理器 (使用追加模式，delay=True 避免导入时锁定文件)
    file_handler = logging.FileHandler(log_file_path, mode='a', encoding='utf-8', delay=True)
    file_format = logging.Formatter('%(asctime)s - %(levelname)s - %(message)s')
    file_handler.setFormatter(file_format)
    logger.addHandler(file_handler)

    # 2. 控制台处理器
    console_handler = logging.StreamHandler()
    console_handler.setFormatter(file_format)
    logger.addHandler(console_handler)

    # 3. GUI 处理器 (如果提供)
    if gui_signal_callback:
        gui_handler = GUILogHandler(gui_signal_callback)
        gui_handler.setFormatter(logging.Formatter('%(message)s'))
        logger.addHandler(gui_handler)

    return logger
