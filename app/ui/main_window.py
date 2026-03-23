import os
import shutil
import logging
import json
from pathlib import Path
from PySide6.QtWidgets import (QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, 
                             QPushButton, QLabel, QLineEdit, QFileDialog, 
                             QProgressBar, QTextEdit, QCheckBox, QSlider, 
                             QGroupBox, QFormLayout, QMessageBox, QRadioButton,
                             QButtonGroup, QSpinBox, QSpacerItem, QSizePolicy,
                             QFrame, QMenu)
from PySide6.QtCore import Qt, QSize
from PySide6.QtGui import QDragEnterEvent, QDropEvent, QTextCursor, QContextMenuEvent

from app.ui.worker import ProcessWorker
from app.ui.about_dialog import AboutDialog
from app.utils.logger import setup_logger

class LogTextEdit(QTextEdit):
    """支持右键菜单的日志文本框"""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setReadOnly(True)
    
    def contextMenuEvent(self, event: QContextMenuEvent):
        menu = QMenu(self)
        
        copy_action = menu.addAction("复制")
        copy_action.triggered.connect(self.copy)
        
        menu.addSeparator()
        
        select_all_action = menu.addAction("全选")
        select_all_action.triggered.connect(self.selectAll)
        
        menu.addSeparator()
        
        clear_action = menu.addAction("清除日志")
        clear_action.triggered.connect(self.clear)
        
        menu.exec_(event.globalPos())

class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("RPG Maker资源优化工具 v0.92")
        self.setMinimumSize(800, 600)
        
        # 状态变量
        self.input_paths = []
        self.game_root = None
        self.process_root = None
        self.last_restore_mode = False
        self.last_restore_output_dir = None
        self.worker = None
        
        # 界面布局
        self.init_ui()
        
        # 日志设置
        log_path = os.path.join(os.getcwd(), "RM_Compressor.log")
        self.logger = setup_logger(log_path, self.append_log)
        self.logger.info("程序已启动，等待用户操作...")

    def init_ui(self):
        main_widget = QWidget()
        self.setCentralWidget(main_widget)
        main_layout = QVBoxLayout(main_widget)
        main_layout.setSpacing(12)
        main_layout.setContentsMargins(15, 15, 15, 15)

        # 全局样式定义
        self.setStyleSheet("""
            QMainWindow { background-color: #f5f6fa; }
            QGroupBox { 
                font-weight: bold; border: 1px solid #dcdde1; border-radius: 8px; 
                margin-top: 10px; padding-top: 10px; background-color: white;
            }
            QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 5px; color: #2f3640; }
            QPushButton { 
                border-radius: 6px; padding: 8px 12px; font-weight: bold; font-size: 13px;
                border: 1px solid #dcdde1; background-color: #ffffff;
            }
            QPushButton:hover { background-color: #f1f2f6; }
            
            #primaryBtn { background-color: #27ae60; color: white; border: none; font-size: 15px; border-radius: 8px; }
            #primaryBtn:hover { background-color: #2ecc71; }
            #primaryBtn:disabled { background-color: #95afc0; }
            
            #pauseBtn { background-color: #f1c40f; color: white; border: none; border-radius: 8px; }
            #pauseBtn:hover { background-color: #f39c12; }
            
            #stopBtn { background-color: #eb4d4b; color: white; border: none; border-radius: 8px; }
            #stopBtn:hover { background-color: #ff7979; }
            #stopBtn:disabled { background-color: #fab1a0; }
            
            #rollbackBtn { background-color: #f0932b; color: white; border: none; border-radius: 8px; }
            #rollbackBtn:hover { background-color: #ffbe76; }
            
            #dropBtn {
                border: 2px dashed #4834d4; border-radius: 12px; background-color: #ebf0ff;
                color: #4834d4; font-size: 15px; font-weight: bold;
            }
            #dropBtn:hover { background-color: #d1d9ff; }

            #jsonBtn { background-color: #22a6b3; color: white; border: none; padding: 5px 15px; }
            #jsonBtn:hover { background-color: #7ed6df; }

            #aboutBtn { 
                background-color: #7f8c8d; color: white; border: none; 
                border-radius: 8px; font-size: 13px; 
            }
            #aboutBtn:hover { background-color: #95a5a6; }

            QLineEdit, QSpinBox { border: 1px solid #dcdde1; border-radius: 4px; padding: 5px; background: #ffffff; }
            QTextEdit { border: 1px solid #dcdde1; border-radius: 8px; background-color: #f5f6fa; color: #2f3640; font-family: 'Consolas', 'Monaco', monospace; font-size: 12px; }
            QProgressBar { border: 1px solid #dcdde1; border-radius: 10px; text-align: center; background-color: #f1f2f6; height: 18px; }
            QProgressBar::chunk { background-color: #4834d4; border-radius: 10px; }
        """)

        # 1. 拖拽与导入区域
        self.drop_btn = QPushButton("将游戏文件夹拖到此处 或 点击选择路径")
        self.drop_btn.setAcceptDrops(True)
        self.drop_btn.setObjectName("dropBtn")
        self.drop_btn.setMinimumHeight(80)
        self.drop_btn.clicked.connect(self.select_game_directory)
        self.drop_btn.dragEnterEvent = self.dragEnterEvent
        self.drop_btn.dropEvent = self.dropEvent
        main_layout.addWidget(self.drop_btn)

        # 2. 密钥设置 (横向全宽，去除 GroupBox 以节省高度)
        key_section = QWidget()
        key_layout = QHBoxLayout(key_section)
        key_layout.setContentsMargins(0, 0, 0, 0)
        
        key_label = QLabel("🔑 手动输入密钥:")
        key_label.setStyleSheet("font-weight: bold; color: #2f3640; margin-right: 5px;")
        
        self.key_input = QLineEdit()
        self.key_input.setPlaceholderText("手动输入32位十六进制密钥 (可选)")
        self.sys_json_btn = QPushButton("手动导入 System.json")
        self.sys_json_btn.setObjectName("jsonBtn")
        self.sys_json_btn.clicked.connect(self.manual_load_key)
        
        key_layout.addWidget(key_label)
        key_layout.addWidget(self.key_input, 1)
        key_layout.addWidget(self.sys_json_btn)
        main_layout.addWidget(key_section)

        # 3. 压缩处理 (重新排布以符合逻辑)
        comp_group = QGroupBox("功能与参数设置")
        comp_layout = QVBoxLayout(comp_group)
        comp_layout.setContentsMargins(15, 12, 15, 12)
        comp_layout.setSpacing(12)
        
        # 第一行：主要功能开关与全局并发
        main_row = QHBoxLayout()
        self.img_chk = QCheckBox("图片转换")
        self.img_chk.setChecked(True)
        self.aud_chk = QCheckBox("音频压缩")
        self.aud_chk.setChecked(True)
        self.vid_chk = QCheckBox("视频压缩")
        self.vid_chk.setChecked(True)
        self.restore_chk = QCheckBox("解密还原图片")
        
        main_row.addWidget(self.img_chk)
        main_row.addWidget(self.aud_chk)
        main_row.addWidget(self.vid_chk)
        main_row.addWidget(self.restore_chk)
        
        main_row.addStretch()
        
        # 全局并发设置 (独立出来)
        main_row.addWidget(QLabel("并发线程:"))
        self.jobs_spin = QSpinBox()
        cpu_count = os.cpu_count() or 4
        self.jobs_spin.setRange(1, cpu_count)
        self.jobs_spin.setButtonSymbols(QSpinBox.NoButtons)
        rec_jobs = max(1, int(cpu_count * 0.7))
        self.jobs_spin.setValue(rec_jobs)
        self.jobs_spin.setFixedWidth(40)
        self.jobs_spin.setAlignment(Qt.AlignCenter)
        main_row.addWidget(self.jobs_spin)
        main_row.addWidget(QLabel(f"<span style='color: #7f8c8d;'>(推荐: {rec_jobs})</span>"))
        
        comp_layout.addLayout(main_row)

        # 第二行：图片处理专用子项 (缩进显示)
        img_sub_group = QWidget()
        img_sub_layout = QHBoxLayout(img_sub_group)
        img_sub_layout.setContentsMargins(25, 0, 0, 0) # 缩进
        img_sub_layout.setSpacing(20)
        
        img_sub_layout.addWidget(QLabel("└ 图片子选项:"))
        
        # 模式切换
        self.webp_radio = QRadioButton("WebP (推荐)")
        self.png_radio = QRadioButton("8-bit PNG (兼容模式)")
        self.webp_radio.setChecked(True)
        self.img_type_group = QButtonGroup(self)
        self.img_type_group.addButton(self.webp_radio)
        self.img_type_group.addButton(self.png_radio)
        img_sub_layout.addWidget(self.webp_radio)
        img_sub_layout.addWidget(self.png_radio)
        
        # 质量设置
        img_sub_layout.addSpacing(10)
        img_sub_layout.addWidget(QLabel("图片质量 (1-100):"))
        self.img_q_spin = QSpinBox()
        self.img_q_spin.setRange(1, 100)
        self.img_q_spin.setValue(85)
        self.img_q_spin.setFixedWidth(40)
        self.img_q_spin.setButtonSymbols(QSpinBox.NoButtons)
        self.img_q_spin.setAlignment(Qt.AlignCenter)
        img_sub_layout.addWidget(self.img_q_spin)
        img_sub_layout.addWidget(QLabel("<span style='color: #7f8c8d;'>(推荐: 85)</span>"))
        
        img_sub_layout.addStretch()
        comp_layout.addWidget(img_sub_group)
        
        # 联动逻辑：仅当“图片处理”开启时，子选项才可用
        self.img_chk.toggled.connect(img_sub_group.setEnabled)
        img_sub_group.setEnabled(self.img_chk.isChecked())
        
        main_layout.addWidget(comp_group)

        # 4. 进度与日志
        progress_box = QVBoxLayout()
        self.progress_label = QLabel("就绪")
        self.progress_label.setStyleSheet("color: #7f8c8d; font-size: 11px;")
        self.progress_bar = QProgressBar()
        progress_box.addWidget(self.progress_label)
        progress_box.addWidget(self.progress_bar)
        main_layout.addLayout(progress_box)

        self.log_output = LogTextEdit()
        main_layout.addWidget(self.log_output)

        # 5. 警告与控制
        warn_label = QLabel("⚠️ 确认游戏运行正常后再删除 Old 文件夹")
        warn_label.setStyleSheet("color: #e74c3c; font-weight: bold; font-size: 12px;")
        warn_label.setAlignment(Qt.AlignCenter)
        main_layout.addWidget(warn_label)

        # 底部控制区
        bottom_container = QHBoxLayout()
        bottom_container.setSpacing(10)
        
        # 左侧控制组
        ctrl_layout = QHBoxLayout()
        ctrl_layout.setSpacing(10)
        
        self.start_btn = QPushButton("🚀 开始处理")
        self.start_btn.setObjectName("primaryBtn")
        self.start_btn.setFixedSize(160, 45) # 更大更显眼
        self.start_btn.clicked.connect(self.start_processing)
        
        self.pause_btn = QPushButton("⏸ 暂停")
        self.pause_btn.setObjectName("pauseBtn")
        self.pause_btn.setFixedSize(80, 45)
        self.pause_btn.setEnabled(False)
        self.pause_btn.clicked.connect(self.toggle_pause)
        
        self.stop_btn = QPushButton("🛑 停止")
        self.stop_btn.setObjectName("stopBtn")
        self.stop_btn.setFixedSize(80, 45)
        self.stop_btn.setEnabled(False)
        self.stop_btn.clicked.connect(self.stop_processing)
        
        self.rollback_btn = QPushButton("🔄 回退")
        self.rollback_btn.setObjectName("rollbackBtn")
        self.rollback_btn.setFixedSize(80, 45)
        self.rollback_btn.clicked.connect(self.rollback_backup)
        
        ctrl_layout.addWidget(self.start_btn)
        ctrl_layout.addWidget(self.pause_btn)
        ctrl_layout.addWidget(self.stop_btn)
        ctrl_layout.addWidget(self.rollback_btn)
        
        bottom_container.addLayout(ctrl_layout)
        
        # 明显间隔
        bottom_container.addStretch()
        
        # 右侧关于按钮
        self.about_btn = QPushButton("关于")
        self.about_btn.setObjectName("aboutBtn")
        self.about_btn.setFixedSize(50, 45) # 统一高度
        self.about_btn.clicked.connect(self.show_about)
        bottom_container.addWidget(self.about_btn)
        
        main_layout.addLayout(bottom_container)

    # --- 功能函数 ---
    def find_game_root(self, path: Path) -> Path:
        """从给定路径向上查找游戏根目录
        
        游戏根目录判断标准：
        1. 包含 www/img 或 www/audio 等资源目录（MV/MZ）
        2. 直接包含 img/audio/movies 等资源目录
        3. 包含 data/System.json（MV/MZ）
        4. 包含 Data/System.rvdata2/rvdata/rxdata（VX/Ace/XP）
        """
        p = path.resolve()
        max_depth = 10  # 最多向上查找10层
        
        for _ in range(max_depth):
            # 检查是否到达磁盘根目录
            if p == p.parent:
                break
            
            # 检查 MV/MZ 结构特征
            if (p / "www" / "img").exists() or (p / "www" / "audio").exists() or (p / "www" / "movies").exists():
                return p
            if (p / "data" / "System.json").exists():
                return p
            
            # 检查 Legacy 引擎结构特征
            if (p / "Data" / "System.rvdata2").exists() or \
               (p / "Data" / "System.rvdata").exists() or \
               (p / "Data" / "System.rxdata").exists():
                return p
            
            # 检查是否直接包含资源目录
            if (p / "img").exists() or (p / "audio").exists() or (p / "movies").exists() or \
               (p / "Graphics").exists() or (p / "Audio").exists():
                # 如果当前目录就是资源目录，返回父目录；否则返回当前目录
                if p.name.lower() in ["img", "audio", "movies", "graphics", "bgs", "characters", "pictures", "system", "tilesets", "se", "bgm", "me"]:
                    return p.parent
                return p
            
            # 向上一级查找
            p = p.parent
        
        # 找不到游戏根目录特征，返回原始路径
        return path.resolve()

    def resolve_game_paths(self, selected: Path) -> tuple[Path, Path]:
        selected = selected.resolve()
        selected_name_l = selected.name.lower()
        
        # 智能查找游戏根目录
        game_root = self.find_game_root(selected)
        
        # 确定处理根目录
        process_root = game_root
        
        # 检查是否有 www 子目录（MV/MZ 标准结构）
        if (game_root / "www").is_dir() and (game_root / "www" / "img").exists():
            process_root = game_root / "www"
        
        return game_root, process_root

    def close_logger(self):
        if hasattr(self, 'logger') and self.logger:
            for handler in self.logger.handlers[:]:
                try:
                    handler.flush()
                    handler.close()
                except:
                    pass
                self.logger.removeHandler(handler)

    def init_logger(self):
        try:
            root = self.game_root
            root.mkdir(parents=True, exist_ok=True)
        except Exception:
            return
        log_path = str(root / "rm_compressor.log")
        self.logger = setup_logger(log_path, self.append_log)
        self.logger.info(f"日志文件已创建: {log_path}")

    def on_game_path_selected(self, selected: Path):
        self.close_logger()
        game_root, process_root = self.resolve_game_paths(selected)
        self.game_root = game_root
        self.process_root = process_root
        self.input_paths = [process_root]
        if game_root != process_root:
            self.drop_btn.setText(f"已选择: {game_root.name} (处理目录: {process_root.name})")
        else:
            self.drop_btn.setText(f"已选择: {process_root.name}")
        self.detect_engine_and_update_ui(process_root)
        
        # 重新创建全局日志（不在游戏根目录），避免锁定游戏文件夹
        log_path = os.path.join(os.getcwd(), "RM_Compressor.log")
        self.logger = setup_logger(log_path, self.append_log)

    def resolve_restore_paths(self, selected: Path) -> tuple[Path, Path]:
        base = selected.resolve()
        img_dir = None
        if base.name.lower() == "img":
            img_dir = base
        elif (base / "img").is_dir():
            img_dir = base / "img"
        elif (base / "www" / "img").is_dir():
            img_dir = base / "www" / "img"

        if not img_dir:
            return None, None
        return img_dir, img_dir.parent / "img_restored"

    def detect_engine_and_update_ui(self, path: Path):
        """预探测引擎并自动锁定相关设置"""
        check_dirs = [path, path.parent, path.parent.parent]
        engine = 'mv/mz'
        for base in check_dirs:
            if (base / "Data" / "System.rvdata2").exists() or \
               (base / "Data" / "System.rvdata").exists() or \
               (base / "Data" / "System.rxdata").exists() or \
               (path / "Graphics").exists():
                engine = 'legacy'
                break
        
        if engine == 'legacy':
            self.png_radio.setChecked(True)
            self.webp_radio.setEnabled(False)
        else:
            self.webp_radio.setEnabled(True)
            # 自动搜索密钥 (仅对 MV/MZ 引擎)
            self.auto_find_key(path, write_log=False)

    def auto_find_key(self, path: Path, write_log=True):
        """在路径中自动搜索 System.json 并尝试提取密钥"""
        if write_log:
            self.logger.info("正在自动搜寻密钥文件...")
        
        # 常见路径搜索
        roots = [path, path.parent, path.parent.parent]
        if self.game_root:
            roots.insert(0, self.game_root)
        seen = set()
        uniq_roots = []
        for r in roots:
            rp = str(r.resolve())
            if rp in seen:
                continue
            seen.add(rp)
            uniq_roots.append(r)

        common_locations = []
        for r in uniq_roots:
            common_locations.append(r / "data" / "System.json")
            common_locations.append(r / "www" / "data" / "System.json")
        
        found_file = None
        for loc in common_locations:
            if loc.exists():
                found_file = loc
                break
        
        if not found_file:
            # 如果常见路径没找到，进行深度 2 的模糊搜索
            try:
                for p in path.rglob("System.json"):
                    if p.is_file():
                        found_file = p
                        break
            except: pass

        if found_file:
            try:
                with open(found_file, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                key = data.get('encryptionKey', '')
                if key:
                    self.key_input.setText(key)
                    if write_log:
                        try:
                            display = str(found_file.relative_to(path))
                        except Exception:
                            display = found_file.name
                        self.logger.info(f"✓ 自动在 {display} 中找到了密钥。")
                    return True
            except: pass
        
        if write_log:
            self.logger.warning("⚠ 未能自动找到密钥，如果资源已加密，请手动输入密钥或点击按钮导入。")
        return False

    def select_game_directory(self):
        dir_path = QFileDialog.getExistingDirectory(self, "选择游戏根目录")
        if dir_path:
            p = Path(dir_path)
            self.on_game_path_selected(p)

    def dragEnterEvent(self, event: QDragEnterEvent):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent):
        paths = [Path(url.toLocalFile()) for url in event.mimeData().urls()]
        valid_paths = [p for p in paths if p.is_dir()]
        if valid_paths:
            self.on_game_path_selected(valid_paths[0])

    def log_from_worker(self, msg: str):
        if "✗" in msg or "失败" in msg or "错误" in msg:
            self.logger.error(msg)
        elif "⚠" in msg or "警告" in msg or "跳过" in msg:
            self.logger.warning(msg)
        else:
            self.logger.info(msg)

    def append_log(self, msg):
        # 简单色彩解析
        color = "#2f3640"
        if "✓" in msg or "成功" in msg: color = "#27ae60"
        elif "✗" in msg or "失败" in msg or "错误" in msg: color = "#e74c3c"
        elif "⚠" in msg or "警告" in msg or "跳过" in msg: color = "#f39c12"
        elif "正在" in msg or "开始" in msg: color = "#2980b9"
        
        html_msg = f'<span style="color: {color};">{msg}</span>'
        self.log_output.append(html_msg)
        self.log_output.moveCursor(QTextCursor.End)

    def manual_load_key(self):
        file_path, _ = QFileDialog.getOpenFileName(self, "选择 System.json", "", "JSON Files (*.json)")
        if file_path:
            try:
                with open(file_path, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                key = data.get('encryptionKey', '')
                if key:
                    self.key_input.setText(key)
                else:
                    QMessageBox.warning(self, "警告", "System.json 中未找到 encryptionKey。")
            except Exception as e:
                QMessageBox.critical(self, "错误", f"无法解析 System.json: {str(e)}")

    def start_processing(self):
        if not self.input_paths:
            QMessageBox.warning(self, "警告", "请先拖入或选择游戏文件夹！")
            return
        
        restore_mode = self.restore_chk.isChecked()
        self.last_restore_mode = restore_mode
        self.last_restore_output_dir = None

        self.init_logger()
        self.logger.info(f"开始处理: {self.game_root}")
        
        if restore_mode:
            img_dir, out_dir = self.resolve_restore_paths(self.process_root or self.input_paths[0])
            if not img_dir:
                QMessageBox.warning(self, "警告", "恢复模式需要选择/拖入 www 或 img 目录（必须能找到 img 文件夹）。")
                return
            self.last_restore_output_dir = out_dir

        options = {
            'key_hex': self.key_input.text(),
            'restore_mode': restore_mode,
            'img_enabled': True if restore_mode else self.img_chk.isChecked(),
            'use_png': self.png_radio.isChecked(),
            'img_quality': self.img_q_spin.value(),
            'jobs': self.jobs_spin.value(),
            'aud_enabled': False if restore_mode else self.aud_chk.isChecked(),
            'vid_enabled': False if restore_mode else self.vid_chk.isChecked(),
            'ffmpeg_path': os.path.join(os.getcwd(), "bin", "ffmpeg.exe") if os.path.exists("bin/ffmpeg.exe") else "ffmpeg"
        }
        
        self.start_btn.setEnabled(False)
        self.pause_btn.setEnabled(True)
        self.pause_btn.setText("⏸ 暂停")
        self.stop_btn.setEnabled(True)
        self.rollback_btn.setEnabled(False)
        self.progress_bar.setValue(0)
        
        self.worker = ProcessWorker(self.input_paths, options)
        self.worker.progress.connect(self.update_progress)
        self.worker.log_signal.connect(self.log_from_worker)
        self.worker.finished.connect(self.on_finished)
        self.worker.error.connect(self.on_error)
        self.worker.start()

    def toggle_pause(self):
        if self.worker:
            is_paused = self.worker.toggle_pause()
            if is_paused:
                self.pause_btn.setText("▶ 继续")
                self.logger.info("⏸ 任务已暂停")
            else:
                self.pause_btn.setText("⏸ 暂停")
                self.logger.info("▶ 任务已继续")

    def stop_processing(self):
        if self.worker:
            self.worker.stop()
            self.logger.warning("正在停止，请稍候...")
            self.stop_btn.setEnabled(False)
            self.pause_btn.setEnabled(False)
            # 停止时关闭日志，释放文件句柄
            self.close_logger()

    def update_progress(self, current, total, name):
        self.progress_bar.setMaximum(total)
        self.progress_bar.setValue(current)
        self.progress_label.setText(f"正在处理: {name} ({current}/{total})")

    def on_finished(self, count, saved_mb):
        self.start_btn.setEnabled(True)
        self.pause_btn.setEnabled(False)
        self.pause_btn.setText("⏸ 暂停")
        self.stop_btn.setEnabled(False)
        self.rollback_btn.setEnabled(not self.last_restore_mode)

        if saved_mb < 0:
            out_dir = self.last_restore_output_dir
            self.progress_label.setText("图片恢复完成！")
            if out_dir:
                self.logger.info(f"图片恢复完成，导出目录: {out_dir}")
                self.close_logger()
                QMessageBox.information(self, "完成", f"图片恢复完成！\n导出目录:\n{out_dir}")
            else:
                self.logger.info("图片恢复完成。")
                self.close_logger()
                QMessageBox.information(self, "完成", "图片恢复完成！")
        else:
            self.progress_label.setText("所有任务已完成！")
            self.logger.info(f"任务完成！共处理成功 {count} 个文件，节省体积 {saved_mb:.2f} MB")
            self.close_logger()
            QMessageBox.information(self, "完成", f"任务已完成！\n节省体积: {saved_mb:.2f} MB")

    def on_error(self, err_msg):
        self.logger.error(f"运行时错误: {err_msg}")
        self.close_logger()
        QMessageBox.critical(self, "致命错误", f"程序运行出错: {err_msg}")
        self.start_btn.setEnabled(True)
        self.pause_btn.setEnabled(False)
        self.stop_btn.setEnabled(False)

    def rollback_backup(self):
        if not self.input_paths:
            QMessageBox.warning(self, "警告", "请先选择一个包含 Old 文件夹的项目根目录！")
            return
            
        reply = QMessageBox.question(self, "确认回滚", "回滚将从 Old 文件夹恢复所有原始资源。继续吗？", QMessageBox.Yes | QMessageBox.No)
        if reply == QMessageBox.No: return

        candidates = []
        if self.process_root:
            candidates.append(self.process_root)
        if self.game_root:
            candidates.append(self.game_root)
        candidates.extend(self.input_paths)

        def find_old_dir(base: Path):
            for p in [base, base.parent, base.parent.parent]:
                od = p / "Old"
                if od.exists():
                    return od
            return None

        restored_any = False
        for base in candidates:
            old_dir = find_old_dir(base)
            if not old_dir:
                continue

            root_path = old_dir.parent
            self.logger.info(f"正在回滚 {root_path} ...")
            try:
                for item in old_dir.iterdir():
                    dest = root_path / item.name
                    if dest.exists():
                        if dest.is_dir():
                            shutil.rmtree(dest)
                        else:
                            os.remove(dest)
                    shutil.move(str(item), str(dest))

                shutil.rmtree(old_dir)
                self.logger.info(f"✓ 回滚完成，已删除: {old_dir}")
                restored_any = True
                break
            except Exception as e:
                self.logger.error(f"回滚失败 {root_path}: {e}")
                break
        
        self.close_logger()
        if restored_any:
            QMessageBox.information(self, "完成", "回滚操作已完成！")
        else:
            QMessageBox.warning(self, "提示", "未找到 Old 文件夹，无法回滚。")

    def show_about(self):
        dialog = AboutDialog(self)
        dialog.exec()
