import os
import io
import subprocess
import tempfile
import threading
from pathlib import Path
from typing import Optional, Tuple, List
from PIL import Image

class ResourceCompressor:
    def __init__(self, ffmpeg_path: str = "ffmpeg"):
        self.ffmpeg = ffmpeg_path
        # Windows 下隐藏命令行窗口的标志
        self.creationflags = 0x08000000 if os.name == 'nt' else 0
        self.has_ffmpeg = self._check_ffmpeg()
        self._video_semaphore = threading.Semaphore(2)  # 限制视频编码并发数
        self._available_encoders = self._detect_encoders() if self.has_ffmpeg else []
        self._stop_flag = False

    def set_stop_flag(self, flag: bool):
        self._stop_flag = flag

    def is_stopped(self) -> bool:
        return self._stop_flag

    def _check_ffmpeg(self) -> bool:
        try:
            subprocess.run([self.ffmpeg, "-version"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, creationflags=self.creationflags)
            return True
        except:
            return False

    def _detect_encoders(self) -> List[str]:
        """检测可用的硬件加速编码器"""
        try:
            result = subprocess.run([self.ffmpeg, "-encoders"], capture_output=True, text=True, check=True, creationflags=self.creationflags)
            encoders = []
            output = result.stdout
            # 优先检测 AV1 编码器 (体积最小，画质最好)
            if "av1_qsv" in output: encoders.append("av1_qsv")
            if "av1_nvenc" in output: encoders.append("av1_nvenc")
            if "av1_amf" in output: encoders.append("av1_amf")
            # 其次检测 VP9 编码器
            if "vp9_qsv" in output: encoders.append("vp9_qsv")
            return encoders
        except:
            return []

    def compress_image(self, data: bytes, quality: int = 85, engine: str = 'mv/mz', use_png: bool = False) -> bytes:
        if self.is_stopped():
            return data
        try:
            img = Image.open(io.BytesIO(data))
        except Exception as e:
            try:
                img = Image.open(io.BytesIO(data), formats=["PNG", "JPEG", "BMP", "GIF", "WEBP"])
            except:
                raise RuntimeError(f"无法识别图片格式。可能是加密密钥不正确或文件损坏。")
        
        output = io.BytesIO()
        if engine == 'mv/mz' and not use_png:
            if img.mode in ('RGBA', 'LA', 'P'):
                img = img.convert('RGBA')
            else:
                img = img.convert('RGB')
            img.save(output, 'WEBP', quality=quality, method=6)
        else:
            fmt = img.format if img.format else 'PNG'
            if fmt == 'JPEG' or fmt == 'JPG':
                img.save(output, 'JPEG', quality=quality, optimize=True)
            else:
                if img.mode != 'P':
                    if img.mode in ('RGBA', 'LA'):
                        img = img.convert('RGBA').quantize(colors=256, method=2)
                    else:
                        img = img.convert('P', palette=Image.ADAPTIVE, colors=256)
                img.save(output, 'PNG', optimize=True, compress_level=9)
        return output.getvalue()

    def compress_audio(self, data: bytes, bitrate: str = '96k') -> bytes:
        if self.is_stopped() or not self.has_ffmpeg:
            return data
        if isinstance(bitrate, (int, float)):
            bitrate = f"{int(bitrate)}k"
        elif isinstance(bitrate, str) and bitrate.isdigit():
            bitrate = f"{bitrate}k"
            
        with tempfile.NamedTemporaryFile(delete=False, suffix='.tmp') as tmp_in:
            tmp_in.write(data)
            input_path = tmp_in.name
        output_path = input_path + '.ogg'
        
        try:
            cmd = [
                self.ffmpeg, '-y', '-hide_banner', '-loglevel', 'error',
                '-i', input_path,
                '-c:a', 'libvorbis', '-b:a', bitrate, '-q:a', '2',
                output_path
            ]
            subprocess.run(cmd, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=self.creationflags)
            with open(output_path, 'rb') as f:
                return f.read()
        except:
            return data
        finally:
            for p in [input_path, output_path]:
                if os.path.exists(p): os.remove(p)

    def compress_video(self, data: bytes, crf: int = 28) -> Tuple[bytes, str]:
        """
        视频压缩核心逻辑
        默认 crf=28: 这是一个高压缩比参数，能在保持肉眼画质的同时大幅减小体积。
        如果希望画质更高，调用时可传 crf=23~25。
        """
        if self.is_stopped() or not self.has_ffmpeg:
            return data, "skipped"
        
        with self._video_semaphore:
            # 创建临时文件
            with tempfile.NamedTemporaryFile(delete=False, suffix='.tmp') as tmp_in:
                tmp_in.write(data)
                input_path = tmp_in.name
            output_path = input_path + '.webm'
            used_encoder = "libvpx-vp9"
            
            try:
                cmd = []
                
                # === 策略 1: Intel QSV (硬编，速度快) ===
                # 使用 -global_quality (CRF模式)，移除固定码率限制以保持画质
                if "vp9_qsv" in self._available_encoders:
                    used_encoder = "vp9_qsv"
                    cmd = [
                        self.ffmpeg, '-y', '-hide_banner', '-loglevel', 'error',
                        '-i', input_path,
                        '-c:v', 'vp9_qsv',
                        '-global_quality', str(max(18, crf)),
                        '-lookahead', '1',        # 启用前瞻提升画质
                        '-c:a', 'libopus', '-b:a', '96k',
                        '-f', 'webm', output_path
                    ]
                
                # === 策略 2: NVIDIA AV1 (RTX 40系及以上，极速+高质) ===
                elif "av1_nvenc" in self._available_encoders:
                    used_encoder = "av1_nvenc"
                    cmd = [
                        self.ffmpeg, '-y', '-hide_banner', '-loglevel', 'error',
                        '-i', input_path,
                        '-c:v', 'av1_nvenc',
                        '-cq', str(max(25, crf)), 
                        '-preset', 'p4', 
                        '-c:a', 'libopus', '-b:a', '96k',
                        '-f', 'webm', output_path
                    ]

                # === 策略 3: Intel AV1 (Arc显卡或新核显) ===
                elif "av1_qsv" in self._available_encoders:
                     used_encoder = "av1_qsv"
                     cmd = [
                        self.ffmpeg, '-y', '-hide_banner', '-loglevel', 'error',
                        '-i', input_path,
                        '-c:v', 'av1_qsv',
                        '-global_quality', str(max(20, crf)),
                        '-preset', 'medium',
                        '-c:a', 'libopus', '-b:a', '96k',
                        '-f', 'webm', output_path
                    ]

                # === 策略 4: CPU VP9 (兜底方案，画质最稳) ===
                # 使用 CRF 模式，移除固定码率限制以保持画质
                else:
                    cmd = [
                        self.ffmpeg, '-y', '-hide_banner', '-loglevel', 'error',
                        '-i', input_path,
                        '-c:v', 'libvpx-vp9',
                        '-crf', str(max(18, crf)),
                        '-speed', '2',         # 最佳速度/画质平衡点
                        '-row-mt', '1',        # 多线程加速
                        '-threads', str(max(4, os.cpu_count() or 4)),
                        '-c:a', 'libopus', '-b:a', '96k',
                        '-f', 'webm', output_path
                    ]

                subprocess.run(cmd, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=self.creationflags)
                
                with open(output_path, 'rb') as f:
                    return f.read(), used_encoder
                    
            except Exception as e:
                # 如果失败，返回原数据
                return data, "error"
            finally:
                # 清理临时文件
                for p in [input_path, output_path]:
                    if os.path.exists(p):
                        os.remove(p)
