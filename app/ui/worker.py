import os
import shutil
import json
import threading
from pathlib import Path
from typing import List, Tuple, Optional
from concurrent.futures import ThreadPoolExecutor
from PySide6.QtCore import QThread, Signal
import logging

from app.core.decryptor import RPGMakerCrypto
from app.core.compressor import ResourceCompressor
from app.core.archive import RGSSArchive

class ProcessWorker(QThread):
    progress = Signal(int, int, str)  # 当前完成数, 总数, 当前文件名
    log_signal = Signal(str)         # 日志信息
    finished = Signal(int, float)    # 完成数量, 节省体积(MB)
    error = Signal(str)              # 错误信息

    def __init__(self, dir_paths: List[Path], options: dict):
        super().__init__()
        self.dir_paths = dir_paths
        self.options = options
        self._stop_flag = False
        self._pause_flag = False
        self._pause_cond = threading.Condition()
        self.crypto = RPGMakerCrypto(options.get('key_hex'), options.get('is_mz'))
        self.compressor = ResourceCompressor(options.get('ffmpeg_path', 'ffmpeg'))
        self.logger = logging.getLogger("RPGMakerTool")

    def stop(self):
        self._stop_flag = True
        self.compressor.set_stop_flag(True)
        # 停止时也要唤醒可能在暂停状态的线程
        with self._pause_cond:
            self._pause_flag = False
            self._pause_cond.notify_all()

    def toggle_pause(self) -> bool:
        with self._pause_cond:
            self._pause_flag = not self._pause_flag
            if not self._pause_flag:
                self._pause_cond.notify_all()
            return self._pause_flag

    def run(self):
        total_success = 0
        total_saved = 0
        
        try:
            for dir_path in self.dir_paths:
                if self._stop_flag: break
                success, saved = self.process_single_directory(dir_path)
                total_success += success
                total_saved += saved
            
            if self.options.get('restore_mode'):
                self.finished.emit(total_success, -1)
            else:
                self.finished.emit(total_success, total_saved / 1024 / 1024)
        except Exception as e:
            self.error.emit(str(e))

    def process_single_directory(self, input_dir_orig: Path):
        # 探测引擎
        engine = self.find_engine_type(input_dir_orig)
        self.log_signal.emit(f"检测到引擎类型: {engine.upper()}")
        
        # 资源容器定义
        img_containers = ["img", "graphics"]
        aud_containers = ["audio"]
        vid_containers = ["movies"]
        enc_exts = [".rgssad", ".rgss2a", ".rgss3a"]

        img_enabled = self.options.get('img_enabled', False)
        aud_enabled = self.options.get('aud_enabled', False)
        vid_enabled = self.options.get('vid_enabled', False)
        restore_mode = self.options.get('restore_mode', False)

        # 1. 寻找并备份目标
        backup_base = input_dir_orig / "Old"
        existing_targets = []
        is_direct_target = False
        
        curr_name_l = input_dir_orig.name.lower()
        if (img_enabled and curr_name_l in img_containers) or \
           (aud_enabled and curr_name_l in aud_containers) or \
           (vid_enabled and curr_name_l in vid_containers):
            is_direct_target = True
            backup_base = input_dir_orig.parent / "Old"
        else:
            # 扫描根目录下的子目录
            for item in input_dir_orig.iterdir():
                if item.name == "Old": continue
                name_l = item.name.lower()
                if (img_enabled and name_l in img_containers) or \
                   (aud_enabled and name_l in aud_containers) or \
                   (vid_enabled and name_l in vid_containers) or \
                   (item.suffix.lower() in enc_exts):
                    existing_targets.append(item)

        # 2. 执行备份
        input_dir = None
        output_dir = input_dir_orig
        
        if restore_mode:
            if engine != 'mv/mz':
                self.log_signal.emit("✗ 恢复模式仅支持 MV/MZ 引擎的图片资源。")
                return 0, 0

            img_dir = None
            if input_dir_orig.name.lower() == "img":
                img_dir = input_dir_orig
            elif (input_dir_orig / "img").is_dir():
                img_dir = input_dir_orig / "img"
            elif (input_dir_orig / "www" / "img").is_dir():
                img_dir = input_dir_orig / "www" / "img"

            if not img_dir or not img_dir.exists():
                self.log_signal.emit("✗ 未找到 img 目录。请拖入/选择 www 或 img 目录。")
                return 0, 0

            input_dir = img_dir
            output_dir = img_dir.parent / "img_Restored"
            output_dir.mkdir(parents=True, exist_ok=True)

            self.log_signal.emit(f"ℹ 图片恢复模式已开启，仅处理: {img_dir}")
            self.log_signal.emit(f"ℹ 导出目录: {output_dir}")
        else:
            # 压缩模式：执行备份逻辑
            if is_direct_target:
                backup_dir = backup_base / input_dir_orig.name
                if not backup_dir.exists():
                    backup_base.mkdir(parents=True, exist_ok=True)
                    self.log_signal.emit(f"正在备份到: {backup_dir}")
                    shutil.copytree(str(input_dir_orig), str(backup_dir))
                input_dir = backup_dir
            elif existing_targets:
                if not backup_base.exists():
                    backup_base.mkdir(parents=True, exist_ok=True)
                    self.log_signal.emit(f"正在将相关资源备份到: {backup_base}")
                for item in existing_targets:
                    dest = backup_base / item.name
                    if not dest.exists():
                        shutil.move(str(item), str(dest))
                input_dir = backup_base
        
        if not input_dir:
            self.log_signal.emit("未找到需要处理的资源，跳过。")
            return 0, 0

        # 3. 如果是 Legacy，解包加密包
        for file in input_dir.iterdir():
            if self._stop_flag: break
            if file.suffix.lower() in enc_exts:
                self.log_signal.emit(f"正在解包 {file.name}...")
                archive = RGSSArchive(file)
                # 使用 GUI 设置的并发数
                jobs = self.options.get('jobs', 4)
                archive.extract_all(input_dir, max_workers=jobs, progress_callback=lambda c, t, n: self.progress.emit(c, t, n), stop_flag_func=lambda: self._stop_flag)
                
                # 移动非资源项回根目录 (Data, Fonts等)
                for extracted in input_dir.iterdir():
                    if extracted.name == file.name or extracted.name == "Old": continue
                    name_l = extracted.name.lower()
                    if name_l not in (img_containers + aud_containers + vid_containers):
                        dest = output_dir / extracted.name
                        if not dest.exists():
                            shutil.move(str(extracted), str(dest))

        # 4. 收集待处理文件
        tasks = []
        for p in input_dir.rglob('*'):
            if self._stop_flag:
                break

            rel_path = p.relative_to(input_dir)
            out_path = output_dir / rel_path

            if p.is_dir():
                if not restore_mode:
                    out_path.mkdir(parents=True, exist_ok=True)
                continue

            if p.suffix.lower() in enc_exts:
                continue

            _, cat = RPGMakerCrypto.is_encrypted(p.name)
            if cat == 'unknown':
                cat = 'other'

            if restore_mode:
                if cat != 'image':
                    continue
            tasks.append((p, out_path, rel_path, cat))

        # 5. 处理文件
        total = len(tasks)
        success_count, saved_bytes = 0, 0
        lock = threading.Lock()
        
        def file_worker(task_info):
            nonlocal success_count, saved_bytes
            if self._stop_flag: return
            
            # 检查暂停状态
            with self._pause_cond:
                while self._pause_flag and not self._stop_flag:
                    self._pause_cond.wait()
            
            if self._stop_flag: return
            
            idx, (in_file, out_file, rel_path, cat) = task_info
            # 这里由于并发，我们只在主线程或者通过信号更新进度，但由于 ProcessWorker 是线程，我们需要小心
            self.progress.emit(idx + 1, total, str(rel_path))
            
            try:
                with open(in_file, 'rb') as f:
                    data = f.read()
                orig_size = len(data)
                
                # 恢复模式 (Restore/Decrypt)
                if restore_mode:
                    is_enc, _ = RPGMakerCrypto.is_encrypted(in_file.name)
                    if not is_enc:
                        out_file.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(in_file, out_file)
                        self.log_signal.emit(f"✓ 已复制(非加密): {rel_path} -> {out_file}")
                        with lock: success_count += 1
                        return

                    if not self.crypto.has_key():
                        out_file.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(in_file, out_file)
                        self.log_signal.emit(f"⚠ 缺少密钥，未解密，已原样复制: {rel_path} -> {out_file}")
                        with lock: success_count += 1
                        return

                    try:
                        restored, fmt = self.crypto.restore_image(data)
                        final_out = out_file.with_suffix(f'.{fmt}')
                        final_out.parent.mkdir(parents=True, exist_ok=True)
                        with open(final_out, 'wb') as f: f.write(restored)
                        self.log_signal.emit(f"✓ 恢复成功: {rel_path} -> {final_out}")
                    except Exception as e:
                        out_file.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(in_file, out_file)
                        self.log_signal.emit(f"⚠ 恢复失败，已原样复制: {rel_path} | {e}")
                    with lock: success_count += 1
                    return

                # 压缩模式
                should_process = (
                    (cat == 'image' and img_enabled) or
                    (cat == 'audio' and aud_enabled) or
                    (cat == 'video' and vid_enabled)
                )

                if not should_process:
                    out_file.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(in_file, out_file)
                    self.log_signal.emit(f"✓ 已复制(非目标): {rel_path} -> {out_file}")
                    with lock: success_count += 1
                    return

                processed_data = data
                is_encrypted, _ = RPGMakerCrypto.is_encrypted(in_file.name)
                
                # 解密后再压缩
                if is_encrypted:
                    if self.crypto.has_key():
                        processed_data = self.crypto.decrypt(data)
                    else:
                        out_file.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(in_file, out_file)
                        self.log_signal.emit(f"⚠ 跳过加密文件 (缺少密钥): {rel_path}")
                        return

                # 执行压缩
                final_data = processed_data
                action_name = "复制"
                
                if cat == 'image' and img_enabled:
                    final_data = self.compressor.compress_image(processed_data, self.options.get('img_quality', 85), engine, self.options.get('use_png', False))
                    action_name = "PNG优化" if self.options.get('use_png') else "WebP转换"
                elif cat == 'audio' and aud_enabled:
                    final_data = self.compressor.compress_audio(processed_data, self.options.get('audio_bitrate', '96k'))
                    action_name = "音频转码"
                elif cat == 'video' and vid_enabled:
                    video_crf = self.options.get('video_crf', 24)
                    final_data, encoder = self.compressor.compress_video(processed_data, video_crf)
                    action_name = f"视频压缩({encoder}, q={video_crf})"
                
                # 如果是加密的，压完再加回去
                if is_encrypted:
                    final_data = self.crypto.encrypt(final_data)
                
                # 检查体积
                if not self.options.get('force', False) and len(final_data) >= orig_size:
                    out_file.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(in_file, out_file)
                    self.log_signal.emit(f"✓ 跳过 (体积增大): {rel_path} ({orig_size/1024:.1f}KB -> {len(final_data)/1024:.1f}KB)")
                else:
                    out_file.parent.mkdir(parents=True, exist_ok=True)
                    with open(out_file, 'wb') as f: f.write(final_data)
                    reduction = (1 - len(final_data)/orig_size) * 100
                    self.log_signal.emit(f"✓ {action_name}: {rel_path} ({orig_size/1024:.1f}KB -> {len(final_data)/1024:.1f}KB, -{reduction:.1f}%) -> {out_file}")
                    with lock: saved_bytes += (orig_size - len(final_data))
                
                with lock: success_count += 1
            except Exception as e:
                self.log_signal.emit(f"✗ 失败: {rel_path} | {e}")
                try:
                    out_file.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(in_file, out_file)
                except: pass

        # 使用多线程执行任务
        jobs = self.options.get('jobs', 4)
        with ThreadPoolExecutor(max_workers=jobs) as executor:
            # 这里的 enumerate 是为了获取进度索引
            executor.map(file_worker, enumerate(tasks))

        # 处理空文件夹：重建空文件夹
        if vid_enabled and (input_dir_orig / "Movies").exists() and not (output_dir / "Movies").exists():
             (output_dir / "Movies").mkdir(parents=True, exist_ok=True)
             self.log_signal.emit("提示: 重建了空的 Movies 文件夹以保证兼容性")

        return success_count, saved_bytes

    def find_engine_type(self, input_dir: Path) -> str:
        check_dirs = [input_dir, input_dir.parent, input_dir.parent.parent]
        for base in check_dirs:
            if (base / "data" / "System.json").exists(): return 'mv/mz'
            if (base / "Data" / "System.rvdata2").exists(): return 'legacy'
            if (base / "Data" / "System.rvdata").exists(): return 'legacy'
            if (base / "Data" / "System.rxdata").exists(): return 'legacy'
        if (input_dir / "Graphics").exists() or (input_dir / "Audio").exists():
            return 'legacy'
        return 'mv/mz'
