from PySide6.QtWidgets import QDialog, QVBoxLayout, QTextBrowser, QPushButton, QLabel
from PySide6.QtCore import Qt

class AboutDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("关于")
        self.setFixedSize(500, 450)
        
        layout = QVBoxLayout(self)
        
        # 标题
        title = QLabel("RPG Maker 资源优化工具 v0.91")
        title.setAlignment(Qt.AlignCenter)
        title.setStyleSheet("font-size: 18px; font-weight: bold; margin-bottom: 10px;")
        layout.addWidget(title)
        
        # 内容
        browser = QTextBrowser()
        content = """
        <h3>软件说明</h3>
        这是一个专门为 RPG Maker(VX/VX Ace/MV/MZ) 引擎的编写的资源压缩工具。
        支持智能解密、音频重采样、视频转码以及图片转化WebP格式、8-bit压缩PNG图片功能。
        
        <h3>使用方式</h3>
        1. 将游戏文件夹拖入窗口顶部的拖拽区或者点击选择游戏目录。<br>
        2. 根据需要选择图片、音频或视频处理开关。<br>
           也可以直接还原出原图片直接观看（适用于RM引擎自带的加密算法）<br>
        3. 如果是加密文件，引擎会尝试自己寻找解密密钥文件。<br>如果找不到请在“密钥设置”区导入 System.json 或手动填写密钥。<br>
        4. 点击“开始处理”即可。
        
        <h3>重要提示</h3>
        <p style='color: red;'>在确认游戏可以正常运行之前，请务必保留 ./Old 备份文件夹！</p>
        <p>最近硬盘贵了，RM游戏体积又越来越大，就自己将以前写的压缩工具做了UI界面，供大家使用。<br>
        预祝大家游戏开心！</p>
        <h3>开源协议</h3>
        本软件遵循 MIT 开源协议。
        集成组件说明：
        <ul>
            <li><b>FFmpeg:</b> 遵循 LGPLv2.1 协议，源码可从 ffmpeg.org 下载。</li>
            <li><b>PySide6:</b> 遵循 LGPLv3 协议。</li>
            <li><b>Pillow:</b> 遵循 HPND 协议。</li>
        </ul>
        
        如果您在使用中遇到问题，欢迎联系：<br>
        Email: XYZ@Orz.com<br>
        GitHub: github.com/xyz3201/RPG-Maker-Compressor
        """
        browser.setHtml(content)
        layout.addWidget(browser)
        
        # 确定按钮
        btn = QPushButton("确定")
        btn.clicked.connect(self.accept)
        layout.addWidget(btn)
