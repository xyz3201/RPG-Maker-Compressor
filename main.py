import sys
import os
from PySide6.QtWidgets import QApplication
from app.ui.main_window import MainWindow

def main():
    # 确保运行环境正确
    app_dir = os.path.dirname(os.path.abspath(__file__))
    os.chdir(app_dir)
    
    # 尝试自动检测内置的 FFmpeg
    ffmpeg_path = os.path.join(app_dir, "bin", "ffmpeg.exe")
    if os.path.exists(ffmpeg_path):
        os.environ["PATH"] = os.path.dirname(ffmpeg_path) + os.pathsep + os.environ.get("PATH", "")
    
    # 启动 GUI
    app = QApplication(sys.argv)
    window = MainWindow()
    window.show()
    sys.exit(app.exec())

if __name__ == "__main__":
    main()
