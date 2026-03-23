#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
RPG Maker VX/VX Ace/MV/MZ 资源压缩工具  py脚本版

示例:
  # 恢复图片（可以直接查看）
  python rm_compress_thread.py -d ./img 

  # 压缩未加密图片（PNG→WebP，保持.png后缀）
  python rm_compress_thread.py -c -p -d ./img 
  
  # 混合处理（加密的用-k解密压缩，未加密的直接压缩）
  python rm_compress_thread.py -k System.json -c -p -d ./img
  
  # 仅处理未加密的ogg音频（降低码率）
  python rm_compress_thread.py -c -a -d ./audio
  
  # 视频压缩
  python rm_compress_thread.py -c -v -d ./movies
  
  # 全部压缩（图片+音频+视频）
  python rm_compress_thread.py -k System.json -c -p -a -v -d ./
  
  # 使用 8-bit PNG 压缩（替代 WebP，解决部分游戏引擎报错）
  python rm_compress_thread.py -k System.json -c --png -d ./img
"""

import os
import sys
import io
import json
import shutil
import argparse
import subprocess
import tempfile
from pathlib import Path
from typing import Optional, Tuple, List
from dataclasses import dataclass
from concurrent.futures import ThreadPoolExecutor, as_completed
import threading
import time

try:
    from PIL import Image
    HAS_PIL = True
except ImportError:
    HAS_PIL = False
    print("警告: 未安装 Pillow (pip install Pillow)")


@dataclass
class ProcessingOptions:
    mode: str = 'restore'
    engine: str = 'mv/mz'  # 'mv/mz' 或 'legacy' (xp/vx/ace)
    image_enabled: bool = False
    image_quality: int = 85
    use_png: bool = False  # 是否强制使用 8-bit PNG 压缩而不是 WebP
    audio_enabled: bool = False
    audio_bitrate: str = '96k'
    video_enabled: bool = False
    video_crf: int = 31
    real_ext: bool = False  # 视频是否使用真实webm后缀
    force: bool = False
    key_available: bool = False  # 是否提供了密钥


class RGSSArchive:
    """处理 RPG Maker XP/VX/VX Ace 的加密包 (.rgssad, .rgss2a, .rgss3a)"""
    def __init__(self, file_path: Path):
        self.path = file_path
        self.version = 0
        self.files = []  # List of (name, offset, size, key)
        self._parse_header()

    def _decrypt_bytes_v3(self, data: bytes, key: int, multiplier: int = 9) -> Tuple[bytes, int]:
        res = bytearray(data)
        for i in range(len(res)):
            res[i] ^= (key >> (8 * (i % 4))) & 0xFF
            if i % 4 == 3:
                key = (key * multiplier + 3) & 0xFFFFFFFF
        if len(res) % 4 != 0:
            key = (key * multiplier + 3) & 0xFFFFFFFF
        return bytes(res), key

    def _parse_header(self):
        with open(self.path, 'rb') as f:
            full_header = f.read(8)
            if not full_header.startswith(b'RGSSAD'):
                return
            self.version = full_header[7]
            
            # 记录起始位置
            start_pos = f.tell()
            
            # 尝试策略 1: RGSS3A (VX Ace)
            if self.version >= 3:
                f.seek(start_pos)
                seed_raw = f.read(4)
                if seed_raw:
                    seed = int.from_bytes(seed_raw, 'little')
                    
                    # 尝试多种可能的初始 Key 衍生方式
                    potential_keys = [
                        ((seed * 9 + 3) & 0xFFFFFFFF, "seed * 9 + 3 (标准)"),
                        (seed, "seed (原始)"),
                        (seed ^ 0xDEADCAFE, "seed ^ 0xDEADCAFE (变体)"),
                    ]
                    
                    for init_key, desc in potential_keys:
                        # 变体 A: 动态 Key (标准 RGSS3A)
                        key = init_key
                        self.files = []
                        f.seek(start_pos + 4)
                        try:
                            while True:
                                offset_raw = f.read(4)
                                if not offset_raw or len(offset_raw) < 4: break
                                offset = self._decrypt_int(offset_raw, key)
                                key = (key * 9 + 3) & 0xFFFFFFFF
                                if offset == 0: break
                                size = self._decrypt_int(f.read(4), key)
                                key = (key * 9 + 3) & 0xFFFFFFFF
                                f_key = self._decrypt_int(f.read(4), key)
                                key = (key * 9 + 3) & 0xFFFFFFFF
                                name_len = self._decrypt_int(f.read(4), key)
                                key = (key * 9 + 3) & 0xFFFFFFFF
                                if 0 < name_len <= 2048:
                                    name_raw = f.read(name_len)
                                    name_bytes, key = self._decrypt_bytes_v3(name_raw, key)
                                    name = name_bytes.decode('utf-8', errors='ignore').replace('\\', '/')
                                    self.files.append((name, offset, size, f_key))
                                    continue
                                raise ValueError()
                            if self.files: return
                        except: pass

                        # 变体 B: 静态 Key (某些简化的加密包)
                        key = init_key
                        self.files = []
                        f.seek(start_pos + 4)
                        try:
                            while True:
                                offset_raw = f.read(4)
                                if not offset_raw or len(offset_raw) < 4: break
                                offset = self._decrypt_int(offset_raw, key)
                                if offset == 0: break
                                size = self._decrypt_int(f.read(4), key)
                                f_key = self._decrypt_int(f.read(4), key)
                                name_len = self._decrypt_int(f.read(4), key)
                                if 0 < name_len <= 2048:
                                    name_raw = f.read(name_len)
                                    name_bytes = self._decrypt_bytes(name_raw, key)
                                    name = name_bytes.decode('utf-8', errors='ignore').replace('\\', '/')
                                    self.files.append((name, offset, size, f_key))
                                    continue
                                raise ValueError()
                            if self.files: return
                        except: pass

            # 尝试策略 2: RGSS1A/2A (XP/VX)
            # 有些包虽然版本标为3，但实际上是1/2的格式
            for init_key_v1 in [0xDEADCAFE, 0x00000000]:
                f.seek(start_pos)
                key = init_key_v1
                self.files = []
                try:
                    while True:
                        name_len_raw = f.read(4)
                        if not name_len_raw or len(name_len_raw) < 4: break
                        name_len = self._decrypt_int(name_len_raw, key)
                        key = (key * 7 + 3) & 0xFFFFFFFF
                        
                        if name_len <= 0 or name_len > 2048: break
                        
                        name_raw = f.read(name_len)
                        if not name_raw: break
                        
                        name_bytes = bytearray()
                        for i in range(len(name_raw)):
                            name_bytes.append(name_raw[i] ^ ((key >> (8 * (i % 4))) & 0xFF))
                            if i % 4 == 3: key = (key * 7 + 3) & 0xFFFFFFFF
                        if len(name_raw) % 4 != 0: key = (key * 7 + 3) & 0xFFFFFFFF
                        
                        try:
                            name = name_bytes.decode('utf-8').replace('\\', '/')
                        except:
                            name = name_bytes.decode('gbk', errors='ignore').replace('\\', '/')
                            
                        size_raw = f.read(4)
                        if not size_raw: break
                        size = self._decrypt_int(size_raw, key)
                        key = (key * 7 + 3) & 0xFFFFFFFF
                        
                        offset = f.tell()
                        self.files.append((name, offset, size, key))
                        f.seek(size, 1)
                        
                    if self.files: return
                except: pass

    def _decrypt_int(self, data: bytes, key: int) -> int:
        val = int.from_bytes(data, 'little')
        return (val ^ key) & 0xFFFFFFFF

    def _decrypt_bytes(self, data: bytes, key: int) -> bytes:
        res = bytearray(data)
        for i in range(len(res)):
            res[i] ^= (key >> (8 * (i % 4))) & 0xFF
        return bytes(res)

    def _decrypt_bytes_v1(self, data: bytes, key: int) -> Tuple[bytes, int]:
        res = bytearray(data)
        for i in range(len(res)):
            res[i] ^= (key >> (8 * (i % 4))) & 0xFF
            if i % 4 == 3:
                key = (key * 7 + 3) & 0xFFFFFFFF
        return bytes(res), key

    def get_file_data(self, offset: int, size: int, key: int) -> bytes:
        with open(self.path, 'rb') as f:
            f.seek(offset)
            data = f.read(size)
            if self.version == 3:
                # 尝试多种解密变体
                # 变体 1: 动态 Key (mult=7) - 针对观测到的特殊变体
                res7, _ = self._decrypt_bytes_v3(data, key, multiplier=7)
                if res7.startswith(b'\x89PNG') or res7.startswith(b'\xff\xd8') or res7.startswith(b'RIFF'):
                    return bytes(res7)
                
                # 变体 2: 动态 Key (mult=9) - 标准 RGSS3A
                res9, _ = self._decrypt_bytes_v3(data, key, multiplier=9)
                if res9.startswith(b'\x89PNG') or res9.startswith(b'\xff\xd8') or res9.startswith(b'RIFF'):
                    return bytes(res9)
                
                # 变体 3: 静态 Key
                res_static = self._decrypt_bytes(data, key)
                if res_static.startswith(b'\x89PNG') or res_static.startswith(b'\xff\xd8') or res_static.startswith(b'RIFF'):
                    return bytes(res_static)
                
                # 默认返回 mult=7 (根据之前的分析，这是最可能的)
                return bytes(res7)
            else:
                res, _ = self._decrypt_bytes_v1(data, key)
                return bytes(res)

    def extract_all(self, output_dir: Path, max_workers: int = None):
        """将加密包内的所有文件解压到指定目录 (多线程优化版)"""
        if not self.files:
            print(f"警告: 加密包 {self.path.name} 为空或解析失败")
            return

        if max_workers is None:
            max_workers = os.cpu_count() or 4

        total = len(self.files)
        print(f"开始解压 {total} 个文件 (并发: {max_workers})...")
        
        # 使用锁来保证打印进度的整洁
        print_lock = threading.Lock()
        completed = 0

        def worker(file_info):
            nonlocal completed
            name, offset, size, key = file_info
            out_path = output_dir / name
            out_path.parent.mkdir(parents=True, exist_ok=True)
            
            try:
                data = self.get_file_data(offset, size, key)
                with open(out_path, 'wb') as f:
                    f.write(data)
            except Exception as e:
                with print_lock:
                    print(f"\n解压失败 {name}: {e}")
            
            with print_lock:
                completed += 1
                if completed % 100 == 0 or completed == total:
                    percent = (completed / total) * 100
                    print(f"\r解压进度: [{completed}/{total}] {percent:.1f}%", end="", flush=True)

        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            executor.map(worker, self.files)
        print("\n解压完成。")


class RPGMakerCrypto:
    HEADER_LEN = 16
    FAKE_HEADER = bytes([0x52, 0x50, 0x47, 0x4d, 0x56, 0x00, 0x00, 0x00,
                        0x00, 0x03, 0x01, 0x00, 0x00, 0x00, 0x00, 0x00])
    PNG_HEADER = bytes([0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A,
                       0x00, 0x00, 0x00, 0x0D, 0x49, 0x48, 0x44, 0x52])
    
    def __init__(self, key_hex: Optional[str] = None, is_mz: Optional[bool] = None):
        self._key = None
        self.is_mz = is_mz
        if key_hex:
            self.set_key(key_hex, is_mz)
    
    def set_key(self, key_hex: str, is_mz: Optional[bool] = None):
        key_clean = key_hex.replace('0x', '').replace(' ', '').strip()
        if len(key_clean) != 32:
            raise ValueError(f"密钥长度必须为32字符，当前{len(key_clean)}")
        self._key = bytes.fromhex(key_clean)
        if is_mz is not None:
            self.is_mz = is_mz
    
    @property
    def key(self):
        return self._key
    
    def has_key(self) -> bool:
        return self._key is not None
    
    def decrypt(self, data: bytes) -> bytes:
        if not self._key:
            raise ValueError("解密需要密钥")
        if len(data) < self.HEADER_LEN:
            raise ValueError("文件太小")
        
        body = bytearray(data[self.HEADER_LEN:])
        key_len = len(self._key)
        
        for i in range(min(self.HEADER_LEN, len(body))):
            body[i] ^= self._key[i % key_len]
        
        return bytes(body)
    
    def encrypt(self, data: bytes) -> bytes:
        if not self._key:
            raise ValueError("加密需要密钥")
        
        xor_data = bytearray(data)
        key_len = len(self._key)
        
        for i in range(min(self.HEADER_LEN, len(xor_data))):
            xor_data[i] ^= self._key[i % key_len]
        
        return self.FAKE_HEADER + bytes(xor_data)
    
    def restore_png(self, data: bytes) -> Tuple[bytes, str]:
        if len(data) < self.HEADER_LEN * 2:
            raise ValueError("文件太小")
        
        restored = self.PNG_HEADER + data[self.HEADER_LEN * 2:]
        
        if HAS_PIL:
            try:
                img = Image.open(io.BytesIO(restored))
                img.verify()
                if img.format != 'PNG':
                    raise ValueError(
                        f"恢复后检测到格式为 {img.format}（期望PNG）。\n"
                        f"请使用解密模式查看真实格式：-de（需要 -k System.json）"
                    )
            except Exception as e:
                if "解密模式" in str(e):
                    raise
                if len(data) > self.HEADER_LEN * 2 + 12:
                    body_start = data[self.HEADER_LEN * 2:self.HEADER_LEN * 2 + 4]
                    if body_start == b'RIFF' or b'WEBP' in data[self.HEADER_LEN * 2:self.HEADER_LEN * 2 + 12]:
                        raise ValueError(
                            "检测到文件内部可能是 WebP 格式（非PNG）。\n"
                            "请使用解密模式（-de）并配合密钥查看：\n"
                            f"  python rm_compress_thread.py -d <目录> -k System.json -de"
                        )
                raise ValueError(f"恢复失败: {str(e)}")
        
        return restored, 'png'
    
    @staticmethod
    def is_encrypted(filename: str) -> Tuple[bool, str]:
        ext = Path(filename).suffix.lower()
        if ext in ['.rpgmvp', '.png_']:
            return True, 'image'
        elif ext in ['.rpgmvm', '.m4a_']:
            return True, 'audio'
        elif ext in ['.rpgmvo', '.ogg_']:
            return True, 'audio'
        return False, 'unknown'
    
    @staticmethod
    def get_file_category(filename: str, data: bytes = None) -> str:
        """根据文件名后缀和内容判断文件类别: image, audio, video, other"""
        ext = Path(filename).suffix.lower()
        
        # 1. 优先根据后缀判断 (针对 MV/MZ 加密文件)
        is_enc, enc_cat = RPGMakerCrypto.is_encrypted(filename)
        if is_enc:
            return enc_cat
            
        # 2. 根据常见后缀判断
        if ext in ['.png', '.jpg', '.jpeg', '.bmp', '.gif', '.webp']:
            return 'image'
        if ext in ['.ogg', '.m4a', '.mp3', '.wav', '.mid']:
            return 'audio'
        if ext in ['.mp4', '.mov', '.avi', '.mkv', '.webm', '.flv', '.ogv']:
            return 'video'
            
        # 3. 根据内容探测 (如果提供了数据)
        if data:
            content_type = RPGMakerCrypto.detect_content_type(data)
            if content_type in ['png', 'jpg', 'webp', 'gif', 'bmp']:
                return 'image'
            if content_type in ['ogg', 'mp3', 'm4a']:
                return 'audio'
            if content_type in ['webm', 'avi']:
                return 'video'
                
        return 'other'
    
    @staticmethod
    def detect_content_type(data: bytes) -> str:
        if data.startswith(b'\x89PNG'):
            return 'png'
        elif data.startswith(b'RIFF') and b'WEBP' in data[:12]:
            return 'webp'
        elif data.startswith(b'\xff\xd8\xff'):
            return 'jpg'
        elif data.startswith(b'GIF89a') or data.startswith(b'GIF87a'):
            return 'gif'
        elif data.startswith(b'BM'):
            return 'bmp'
        elif data.startswith(b'OggS'):
            return 'ogg'
        elif data.startswith(b'ID3') or (len(data) > 1 and data[0] == 0xff and (data[1] & 0xe0) == 0xe0):
            return 'mp3'
        elif len(data) > 8 and data[4:8] == b'ftyp':
            return 'm4a'
        elif data.startswith(b'\x1a\x45\xdf\xa3'):
            return 'webm'
        elif data.startswith(b'RIFF') and b'AVI' in data[:12]:
            return 'avi'
        return 'unknown'


class ResourceCompressor:
    def __init__(self, ffmpeg_path: str = "ffmpeg"):
        self.ffmpeg = ffmpeg_path
        self.has_ffmpeg = self._check_ffmpeg()
        self._video_semaphore = threading.Semaphore(2)  # 限制视频编码并发数，防止死机
        self._available_encoders = self._detect_encoders() if self.has_ffmpeg else []
    
    def _check_ffmpeg(self) -> bool:
        try:
            subprocess.run([self.ffmpeg, "-version"], 
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
            return True
        except:
            return False

    def _detect_encoders(self) -> List[str]:
        """检测可用的硬件加速编码器"""
        try:
            result = subprocess.run([self.ffmpeg, "-encoders"], 
                                 capture_output=True, text=True, check=True)
            encoders = []
            for line in result.stdout.splitlines():
                if "vp9_qsv" in line: encoders.append("vp9_qsv")
                if "vp9_vaapi" in line: encoders.append("vp9_vaapi")
                if "h264_nvenc" in line: encoders.append("h264_nvenc")
                if "hevc_nvenc" in line: encoders.append("hevc_nvenc")
            return encoders
        except:
            return []
    
    def compress_image(self, data: bytes, quality: int = 85, engine: str = 'mv/mz', use_png: bool = False) -> bytes:
        if not HAS_PIL:
            raise RuntimeError("未安装Pillow")
        
        try:
            img = Image.open(io.BytesIO(data))
        except Exception as e:
            # 增加对常见格式的显式重试 (有些 RGSS 解压出来的 PNG 可能有细微格式问题)
            try:
                # 尝试用特定格式打开
                img = Image.open(io.BytesIO(data), formats=["PNG", "JPEG", "BMP", "GIF", "WEBP"])
            except Exception as inner_e:
                # 探测内容类型以提供更好的错误建议
                content_type = RPGMakerCrypto.detect_content_type(data)
                if content_type == 'unknown':
                    raise RuntimeError(f"无法识别图片格式。可能是加密密钥不正确或文件损坏。")
                else:
                    raise RuntimeError(f"图片损坏或格式不支持 (检测为 {content_type}): {str(inner_e)}")

        output = io.BytesIO()
        
        if engine == 'mv/mz' and not use_png:
            # MV/MZ 模式且未指定 -png：转换为 WebP
            if img.mode in ('RGBA', 'LA', 'P'):
                img = img.convert('RGBA')
            else:
                img = img.convert('RGB')
            img.save(output, 'WEBP', quality=quality, method=6)
        else:
            # Legacy (XP/VX/Ace) 模式 或 显式指定 -png：使用 8-bit 索引 PNG (兼容性最好且体积最小)
            fmt = img.format if img.format else 'PNG'
            if fmt == 'JPEG' or fmt == 'JPG':
                img.save(output, 'JPEG', quality=quality, optimize=True)
            else:
                # 增强的 8位索引模式转换 (支持透明度)
                if img.mode != 'P':
                    # 对于 RGBA 图像，Pillow 要求使用特定方法进行量化
                    if img.mode in ('RGBA', 'LA'):
                        # 使用 Fast Octree (method=2) 处理带透明通道的图像
                        img = img.convert('RGBA').quantize(colors=256, method=2)
                    else:
                        img = img.convert('P', palette=Image.ADAPTIVE, colors=256)
                img.save(output, 'PNG', optimize=True, compress_level=9)
        
        return output.getvalue()
    
    def compress_audio(self, data: bytes, bitrate: str = '96k') -> bytes:
        if not self.has_ffmpeg:
            raise RuntimeError("未找到ffmpeg")
        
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
                '-i', input_path, '-c:a', 'libvorbis', '-b:a', bitrate, '-q:a', '2',
                output_path
            ]
            subprocess.run(cmd, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            
            with open(output_path, 'rb') as f:
                return f.read()
        finally:
            for p in [input_path, output_path]:
                if os.path.exists(p):
                    os.remove(p)
    
    def compress_video(self, data: bytes, crf: int = 31) -> Tuple[bytes, str]:
        if not self.has_ffmpeg:
            raise RuntimeError("未找到ffmpeg")
        
        with self._video_semaphore:
            with tempfile.NamedTemporaryFile(delete=False, suffix='.tmp') as tmp_in:
                tmp_in.write(data)
                input_path = tmp_in.name
            
            output_path = input_path + '.webm'
            used_encoder = "libvpx-vp9"
            
            try:
                if "vp9_qsv" in self._available_encoders:
                    used_encoder = "vp9_qsv"
                    cmd = [
                        self.ffmpeg, '-y', '-hide_banner', '-loglevel', 'error',
                        '-i', input_path, '-c:v', 'vp9_qsv', '-global_quality', str(crf),
                        '-c:a', 'libopus', '-b:a', '96k', '-f', 'webm',
                        output_path
                    ]
                elif "h264_nvenc" in self._available_encoders:
                    used_encoder = "h264_nvenc"
                    cmd = [
                        self.ffmpeg, '-y', '-hide_banner', '-loglevel', 'error',
                        '-i', input_path, '-c:v', 'h264_nvenc', '-cq', str(crf),
                        '-preset', 'p4', '-c:a', 'libopus', '-b:a', '96k', '-f', 'webm',
                        output_path
                    ]
                elif "vp9_vaapi" in self._available_encoders:
                    used_encoder = "vp9_vaapi"
                    # VAAPI 通常需要指定设备，这里尝试通用调用
                    cmd = [
                        self.ffmpeg, '-y', '-hide_banner', '-loglevel', 'error',
                        '-i', input_path, '-c:v', 'vp9_vaapi', '-global_quality', str(crf),
                        '-c:a', 'libopus', '-b:a', '96k', '-f', 'webm',
                        output_path
                    ]
                else:
                    cmd = [
                        self.ffmpeg, '-y', '-hide_banner', '-loglevel', 'error',
                        '-i', input_path, '-c:v', 'libvpx-vp9', '-crf', str(crf), '-b:v', '0',
                        '-speed', '4', '-tile-columns', '2', '-frame-parallel', '1',
                        '-row-mt', '1', '-threads', '4', '-c:a', 'libopus', '-b:a', '96k',
                        '-f', 'webm', output_path
                    ]
                
                subprocess.run(cmd, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                
                with open(output_path, 'rb') as f:
                    return f.read(), used_encoder
            finally:
                for p in [input_path, output_path]:
                    if os.path.exists(p):
                        os.remove(p)


class ProgressReporter:
    def __init__(self, total: int):
        self._lock = threading.Lock()
        self._total = total
        self._current = 0
    
    def log(self, rel_path: str, success: bool, msg: str):
        with self._lock:
            self._current += 1
            status = "✓" if success else "✗"
            print(f"[{self._current}/{self._total}] {rel_path} ... {status} {msg}", flush=True)


def process_file_worker(task: Tuple[Path, Path, str, ProcessingOptions, RPGMakerCrypto, ResourceCompressor]) -> Tuple[bool, str, int, str, Path]:
    """工作线程函数"""
    input_file, output_file, rel_path, options, crypto, compressor = task
    
    def copy_fallback(msg: str) -> Tuple[bool, str, int, str, Path]:
        """失败回退逻辑：确保文件不丢失"""
        try:
            output_file.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(str(input_file), str(output_file))
            return False, f"{msg} (已复制原文件)", 0, rel_path, input_file
        except Exception as e:
            return False, f"致命错误: {msg} | 复制失败: {str(e)}", 0, rel_path, input_file

    try:
        with open(input_file, 'rb') as f:
            raw_data = f.read()
        
        original_size = len(raw_data)
        is_encrypted, file_category = RPGMakerCrypto.is_encrypted(input_file.name)
        ext = input_file.suffix.lower()
        original_ext = ext  # 保持原始扩展名
        
        # ========== 解密测试模式（必须需要key） ==========
        if options.mode == 'decrypt':
            if not is_encrypted:
                output_file.parent.mkdir(parents=True, exist_ok=True)
                with open(output_file, 'wb') as f:
                    f.write(raw_data)
                return True, "复制（非加密）", 0, rel_path, input_file
            
            if not crypto.has_key():
                return copy_fallback("失败（解密模式必须提供 -k）")
            
            try:
                decrypted = crypto.decrypt(raw_data)
                real_format = crypto.detect_content_type(decrypted)
                output_ext = '.' + (real_format if real_format != 'unknown' else 'bin')
                
                final_out = output_file.with_suffix(output_ext)
                final_out.parent.mkdir(parents=True, exist_ok=True)
                
                with open(final_out, 'wb') as f:
                    f.write(decrypted)
                
                return True, f"解密成功（{real_format}）", original_size - len(decrypted), rel_path, input_file
                
            except Exception as e:
                return copy_fallback(f"解密失败: {str(e)}")
        
        # ========== 恢复模式（仅处理加密图片，无key） ==========
        elif options.mode == 'restore':
            if not is_encrypted:
                output_file.parent.mkdir(parents=True, exist_ok=True)
                with open(output_file, 'wb') as f:
                    f.write(raw_data)
                return True, "复制（非加密）", 0, rel_path, input_file
            
            if file_category != 'image':
                output_file.parent.mkdir(parents=True, exist_ok=True)
                with open(output_file, 'wb') as f:
                    f.write(raw_data)
                return True, "跳过（音频需密钥解密）", 0, rel_path, input_file
            
            try:
                restored, fmt = crypto.restore_png(raw_data)
                final_out = output_file.with_suffix('.png')
                final_out.parent.mkdir(parents=True, exist_ok=True)
                
                with open(final_out, 'wb') as f:
                    f.write(restored)
                
                return True, f"恢复成功（{fmt}）", original_size - len(restored), rel_path, input_file
                
            except ValueError as e:
                return copy_fallback(str(e))
            except Exception as e:
                return copy_fallback(f"恢复失败: {str(e)}")
        
        # ========== 压缩模式（智能处理：加密文件需key，未加密不需要） ==========
        elif options.mode == 'compress':
            # 通用：先解密（如果是加密文件）
            decrypted_data = raw_data
            if is_encrypted:
                if not crypto.has_key():
                    return copy_fallback(f"跳过（加密文件 {ext} 需要提供 -k 解密）")
                try:
                    decrypted_data = crypto.decrypt(raw_data)
                except Exception as e:
                    return copy_fallback(f"解密失败: {str(e)}")
            
            # 使用新的类别判断逻辑
            cat = RPGMakerCrypto.get_file_category(input_file.name, decrypted_data)
            
            # --- 图片压缩 ---
            if options.image_enabled and cat == 'image':
                try:
                    compressed = compressor.compress_image(decrypted_data, options.image_quality, options.engine, options.use_png)
                    final_data = crypto.encrypt(compressed) if is_encrypted else compressed
                    
                    final_out = output_file.with_suffix(original_ext)
                    if not options.force and len(final_data) >= original_size:
                        shutil.copy2(str(input_file), str(final_out))
                        return True, "跳过（压缩后体积增大）", 0, rel_path, input_file
                    
                    with open(final_out, 'wb') as f:
                        f.write(final_data)
                    
                    reduction = (1 - len(final_data)/original_size) * 100
                    action = "加密+" if is_encrypted else ""
                    return True, f"{action}图片优化（{'8-bit PNG' if options.use_png or options.engine != 'mv/mz' else 'WebP'}, 减小{reduction:.1f}%）", original_size - len(final_data), rel_path, input_file
                except Exception as e:
                    return copy_fallback(f"图片处理错误: {str(e)}")
            
            # --- 音频压缩 ---
            elif options.audio_enabled and cat == 'audio':
                try:
                    compressed = compressor.compress_audio(decrypted_data, options.audio_bitrate)
                    final_data = crypto.encrypt(compressed) if is_encrypted else compressed
                    
                    final_out = output_file.with_suffix(original_ext)
                    if not options.force and len(final_data) >= original_size:
                        shutil.copy2(str(input_file), str(final_out))
                        return True, "跳过（压缩后体积增大）", 0, rel_path, input_file
                    
                    with open(final_out, 'wb') as f:
                        f.write(final_data)
                    
                    reduction = (1 - len(final_data)/original_size) * 100
                    action = "加密+" if is_encrypted else ""
                    return True, f"{action}音频优化（减小{reduction:.1f}%）", original_size - len(final_data), rel_path, input_file
                except Exception as e:
                    return copy_fallback(f"音频压缩失败: {str(e)}")
            
            # --- 视频压缩 ---
            elif options.video_enabled and cat == 'video':
                try:
                    compressed, encoder = compressor.compress_video(decrypted_data, options.video_crf)
                    
                    final_out = output_file.with_suffix('.webm' if options.real_ext else original_ext)
                    if not options.force and len(compressed) >= original_size:
                        shutil.copy2(str(input_file), str(final_out))
                        return True, f"跳过（压缩后体积增大, {encoder}）", 0, rel_path, input_file
                    
                    with open(final_out, 'wb') as f:
                        f.write(compressed)
                    
                    reduction = (1 - len(compressed)/original_size) * 100
                    return True, f"视频压缩（{encoder}, 减小{reduction:.1f}%）", original_size - len(compressed), rel_path, input_file
                except Exception as e:
                    return copy_fallback(f"视频压缩失败: {str(e)}")
            
            # --- 其他文件 ---
            else:
                shutil.copy2(str(input_file), str(output_file))
                return True, "复制（未启用对应压缩）", 0, rel_path, input_file
        
        return copy_fallback("未知模式")
        
    except Exception as e:
        return copy_fallback(f"处理错误: {str(e)}")


def auto_output_dir(input_dir: str, mode: str) -> str:
    p = Path(input_dir).resolve()
    suffix = {'restore': '_restored', 'compress': '_compressed', 'decrypt': '_decrypted'}.get(mode, '_output')
    base = p.name + suffix
    counter = 0
    name = base
    while (p.parent / name).exists():
        counter += 1
        name = f"{base}_{counter}"
    return str(p.parent / name)


def collect_items(input_dir: str) -> Tuple[List[Path], List[Path]]:
    p = Path(input_dir).resolve()
    files = []
    dirs = []
    for item in p.rglob('*'):
        if item.is_file():
            files.append(item)
        elif item.is_dir():
            dirs.append(item)
    return sorted(files), sorted(dirs)


def find_system_json(input_dir: Path) -> Optional[Path]:
    """
    在上下两个目录层级的范围内，寻找 ./data/System.json
    """
    # 向上搜寻: input_dir, input_dir.parent, input_dir.parent.parent
    check_dirs = [input_dir, input_dir.parent, input_dir.parent.parent]
    
    # 向下搜寻一层子目录
    try:
        for item in input_dir.iterdir():
            if item.is_dir():
                check_dirs.append(item)
    except:
        pass
        
    for base in check_dirs:
        target = base / "data" / "System.json"
        if target.exists():
            return target
    return None


def get_dir_category(files: List[Path]) -> int:
    """
    判断目录类别：1:图片, 2:视频, 3:音频, 4:其他
    """
    for f in files[:50]:
        is_enc, category = RPGMakerCrypto.is_encrypted(f.name)
        ext = f.suffix.lower()
        if category == 'image' or ext in ['.png', '.jpg', '.jpeg', '.bmp', '.gif']:
            return 1
        elif ext in ['.mp4', '.mov', '.avi', '.mkv', '.webm', '.flv']:
            return 2
        elif category == 'audio' or ext in ['.ogg', '.m4a', '.mp3', '.wav']:
            return 3
    return 4


def find_engine_type(input_dir: Path) -> str:
    """探测引擎类型: mv/mz 或 legacy"""
    check_dirs = [input_dir, input_dir.parent, input_dir.parent.parent]
    for base in check_dirs:
        # MV/MZ 特征
        if (base / "data" / "System.json").exists(): return 'mv/mz'
        # VX Ace 特征
        if (base / "Data" / "System.rvdata2").exists(): return 'legacy'
        # VX 特征
        if (base / "Data" / "System.rvdata").exists(): return 'legacy'
        # XP 特征
        if (base / "Data" / "System.rxdata").exists(): return 'legacy'
    
    # 辅助判断：如果有 Graphics/Audio 文件夹，通常是 Legacy
    if (input_dir / "Graphics").exists() or (input_dir / "Audio").exists():
        return 'legacy'
    return 'mv/mz'  # 默认 MV/MZ


def process_single_directory(input_dir_orig: Path, args, mode, crypto, compressor):
    """
    处理单个目录的完整逻辑
    """
    script_path = Path(__file__).resolve()
    input_dir_abs = input_dir_orig.resolve()
    
    # 1. 探测引擎类型
    engine = find_engine_type(input_dir_orig)
    print(f"检测到引擎类型: {engine.upper()}")
    
    # 2. 确定资源标识
    # 顶级资源容器名称
    img_containers = [n.lower() for n in ["img", "graphics"]]
    aud_containers = [n.lower() for n in ["audio"]]
    vid_containers = [n.lower() for n in ["movies"]]
    
    # 资源子目录（用于直接指向处理或自动识别）
    img_subfolders = [n.lower() for n in ["pictures", "characters", "battlers", "tilesets", "faces", "parallaxes", "animations", "battlebacks1", "battlebacks2", "enemies", "fof", "system", "titles1", "titles2"]]
    aud_subfolders = [n.lower() for n in ["bgm", "se", "me", "bgs"]]
    
    img_names = img_containers + img_subfolders
    aud_names = aud_containers + aud_subfolders
    vid_names = vid_containers
    enc_exts = [".rgssad", ".rgss2a", ".rgss3a"]

    img_enabled = (args.image is not None) or (args.png is not None)
    aud_enabled = args.audio is not None
    vid_enabled = args.video is not None
    
    # 自动识别逻辑：如果用户没有指定任何资源类型，则根据目录名自动开启
    if not (img_enabled or aud_enabled or vid_enabled):
        curr_name_lower = input_dir_orig.name.lower()
        if curr_name_lower in img_names:
            img_enabled = True
        elif curr_name_lower in aud_names:
            aud_enabled = True
        elif curr_name_lower in vid_names:
            vid_enabled = True
        else:
            # 检查子目录中是否存在这些文件夹
            try:
                for item in input_dir_orig.iterdir():
                    item_name_lower = item.name.lower()
                    if item_name_lower in img_containers: img_enabled = True
                    if item_name_lower in aud_containers: aud_enabled = True
                    if item_name_lower in vid_containers: vid_enabled = True
                    if item.suffix.lower() in enc_exts: 
                        # 如果发现加密包，通常意味着是 Legacy 引擎，默认开启图片和音频处理
                        img_enabled = True
                        aud_enabled = True
            except: pass
        
        if img_enabled or aud_enabled or vid_enabled:
            enabled_list = []
            if img_enabled: enabled_list.append("图片(-p/--png)")
            if aud_enabled: enabled_list.append("音频(-a)")
            if vid_enabled: enabled_list.append("视频(-v)")
            print(f"自动开启资源处理: {' + '.join(enabled_list)}")

    # 3. 寻找目标
    existing_targets = []
    curr_name_lower = input_dir_orig.name.lower()
    backup_base = input_dir_orig / "Old"
    
    # 情况 A: 输入目录本身就是一个资源文件夹 (如直接指向 Graphics)
    is_direct_target = False
    if (img_enabled and curr_name_lower in img_names) or \
       (aud_enabled and curr_name_lower in aud_names) or \
       (vid_enabled and curr_name_lower in vid_names):
        # 额外安全检查：如果目录包含脚本自身，不能作为直接处理目标（否则会导致移动失败）
        if script_path.is_relative_to(input_dir_abs):
            print(f"提示: {input_dir_orig.name} 是根目录或包含脚本，将进入子目录扫描模式...")
            is_direct_target = False
        else:
            is_direct_target = True
    
    # 情况 B: 输入目录是项目根目录，寻找其下的资源文件夹
    # 在根目录下，我们只寻找大型资源容器或加密包，不随便移动 System 等文件夹
    if not is_direct_target:
        for item in input_dir_orig.iterdir():
            if item.name == "Old": continue
            if item.resolve() == script_path: continue # 跳过脚本自身
            
            should_backup = False
            item_name_lower = item.name.lower()
            
            # 在根目录下只识别顶级容器
            if img_enabled and item_name_lower in img_containers: should_backup = True
            if aud_enabled and item_name_lower in aud_containers: should_backup = True
            if vid_enabled and item_name_lower in vid_containers: should_backup = True
            if item.suffix.lower() in enc_exts: should_backup = True
            
            if should_backup:
                # 再次确认安全：不能移动包含脚本自身的目录
                if script_path.is_relative_to(item.resolve()):
                    print(f"警告: 跳过目录 {item.name}，因为它包含正在运行的脚本。")
                    continue
                existing_targets.append(item)

    # 4. 执行备份
    input_dir = None
    output_dir = input_dir_orig

    if is_direct_target:
        # 直接处理当前目录，备份到父目录的 Old
        backup_base_parent = input_dir_orig.parent / "Old"
        backup_dir = backup_base_parent / input_dir_orig.name
        if not backup_dir.exists():
            backup_base_parent.mkdir(parents=True, exist_ok=True)
            print(f"正在将目录备份到: {backup_dir}")
            try:
                shutil.copytree(str(input_dir_orig), str(backup_dir))
            except Exception as e:
                print(f"备份失败: {e}")
                return 0, 0
        input_dir = backup_dir
    elif existing_targets:
        # 子目录扫描模式：执行移动操作
        if not backup_base.exists():
            backup_base.mkdir(parents=True, exist_ok=True)
            print(f"正在将相关资源备份到: {backup_base}")
        
        for item in existing_targets:
            dest = backup_base / item.name
            if not dest.exists():
                try:
                    shutil.move(str(item), str(dest))
                except Exception as e:
                    print(f"备份 {item.name} 失败: {e}")
        input_dir = backup_base
    elif backup_base.exists():
        # 如果没有找到新的目标，但 Old 已经存在，尝试从 Old 处理
        print(f"检测到已存在的备份目录: {backup_base}，将尝试从中寻找待处理资源...")
        input_dir = backup_base
    else:
        # 如果既不是直接目标，也没找到子目标，但目录下有很多图片/音频，也尝试处理
        files, _ = collect_items(str(input_dir_orig))
        cat = get_dir_category(files)
        if (img_enabled and cat == 1) or (vid_enabled and cat == 2) or (aud_enabled and cat == 3):
            print(f"虽然目录名不匹配，但检测到大量资源，将直接在原位备份处理...")
            # 类似 is_direct_target 的逻辑
            backup_base_parent = input_dir_orig.parent / "Old"
            backup_dir = backup_base_parent / input_dir_orig.name
            if not backup_dir.exists():
                backup_base_parent.mkdir(parents=True, exist_ok=True)
                shutil.copytree(str(input_dir_orig), str(backup_dir))
            input_dir = backup_dir
        else:
            print("未在目录下找到需要处理的资源文件夹或加密包，跳过。")
            return 0, 0

    if not input_dir:
        return 0, 0

    # 5. 搜寻 Key (针对加密文件)
    key_available = crypto.has_key()
    if engine == 'mv/mz' and not args.keyfile and mode != 'decrypt' and not key_available:
        found_key = find_system_json(input_dir) or find_system_json(input_dir_orig)
        if found_key:
            try:
                with open(found_key, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                key_hex = data.get('encryptionKey', '')
                if key_hex:
                    key_available = True
                    crypto.set_key(key_hex, 'hasEncryptedImages' in data)
                    print(f"已自动加载密钥")
            except: pass

    # 6. 准备任务
    # 情况 C: 如果 Old 文件夹中存在加密包，先将其全部解压到 Old 文件夹中
    temp_files, _ = collect_items(str(input_dir))
    for file in temp_files:
        if file.suffix.lower() in enc_exts:
            print(f"检测到加密包 {file.name}，正在解压到备份目录...")
            try:
                archive = RGSSArchive(file)
                archive.extract_all(input_dir, max_workers=args.jobs)
                print(f"解压完成: {file.name}")
                
                # 确保解压出来的非资源项（如 Data, Fonts, 脚本等）移动到根目录
                for extracted_item in input_dir.iterdir():
                    if extracted_item.name == file.name: continue # 跳过加密包
                    if extracted_item.name == "Old": continue
                    
                    item_name_l = extracted_item.name.lower()
                    is_res = False
                    if item_name_l in img_names and img_enabled: is_res = True
                    if item_name_l in aud_names and aud_enabled: is_res = True
                    if item_name_l in vid_names and vid_enabled: is_res = True
                    
                    # 如果不是当前任务要处理的资源类型，或者是 Data/Fonts 等游戏必须目录，移回根目录
                    if not is_res:
                        dest = output_dir / extracted_item.name
                        if not dest.exists():
                            print(f"检测到游戏必要项/非处理资源 {extracted_item.name}，正在移回根目录...")
                            try:
                                shutil.move(str(extracted_item), str(dest))
                            except: pass
            except Exception as e:
                print(f"解压加密包失败: {file.name} | {e}")

    # 重新收集解压后的所有文件
    files, _ = collect_items(str(input_dir))
    
    # 调试信息：打印发现的文件数
    if not files:
        files = [f for f in input_dir.rglob('*') if f.is_file()]
    
    # 确定图片质量和是否使用 PNG
    # 如果显式指定了 --png，则使用其质量值并开启 use_png
    # 否则，如果开启了图片处理（包括自动识别），默认使用 WebP 质量值
    img_quality = 85
    use_png_flag = False
    
    if args.png is not None:
        img_quality = args.png
        use_png_flag = True
    elif args.image is not None:
        img_quality = args.image
    
    options = ProcessingOptions(
        mode=mode, engine=engine,
        image_enabled=img_enabled, image_quality=img_quality,
        use_png=use_png_flag,
        audio_enabled=aud_enabled, audio_bitrate=str(args.audio or '96k'),
        video_enabled=vid_enabled, video_crf=args.video or 31,
        real_ext=args.real, force=args.force, key_available=key_available
    )
    
    tasks = []
    for file in files:
        # 排除加密包自身（它们已经解压了）
        if file.suffix.lower() in enc_exts:
            continue
            
        rel_path = file.relative_to(input_dir)
        cat = RPGMakerCrypto.get_file_category(file.name)
        
        if (cat == 'image' and img_enabled) or \
           (cat == 'audio' and aud_enabled) or \
           (cat == 'video' and vid_enabled):
            # 输出路径相对于项目根目录
            tasks.append((file, output_dir / rel_path, str(rel_path), options, crypto, compressor))

    # 7. 执行任务
    total_files = len(tasks)
    if total_files == 0:
        print("没有找到需要处理的资源文件。")
        return 0, 0
    
    # 提前创建目录结构
    for task in tasks:
        task[1].parent.mkdir(parents=True, exist_ok=True)

    progress = ProgressReporter(total_files)
    success_count, total_saved = 0, 0
    failed_files = []
    
    with ThreadPoolExecutor(max_workers=args.jobs) as executor:
        futures = {executor.submit(process_file_worker, t): t for t in tasks}
            
        for future in as_completed(futures):
            ok, msg, saved_size, rel_path, input_file = future.result()
            progress.log(rel_path, ok, msg)
            if ok:
                success_count += 1
                total_saved += saved_size
            else:
                failed_files.append((str(input_file), msg))

    return success_count, total_saved


def process_archive_file_worker(task) -> Tuple[bool, str, int, str, Path]:
    """处理加密包内单个文件的流式压缩"""
    archive, in_name, offset, size, f_key, output_base, options, compressor = task
    rel_path = f"{archive.path.name}/{in_name}"
    
    try:
        # 1. 获取解密后的数据
        raw_data = archive.get_file_data(offset, size, f_key)
        original_size = len(raw_data)
        
        # 2. 准备输出路径
        # 注意：VX/Ace 通常期望解压出来的文件放在游戏根目录下对应的 Graphics/Audio 文件夹中
        # 我们的 output_base 是加密包所在的目录
        output_file = output_base / in_name
        output_file.parent.mkdir(parents=True, exist_ok=True)
        
        ext = Path(in_name).suffix.lower()
        
        # 3. 压缩逻辑
        final_data = raw_data
        msg = "解包成功"
        
        if options.mode == 'compress':
            # 使用更准确的类别判断
            cat = RPGMakerCrypto.get_file_category(in_name, raw_data)
            
            # 图片处理
            if options.image_enabled and cat == 'image':
                try:
                    compressed = compressor.compress_image(raw_data, options.image_quality, options.engine, options.use_png)
                    if options.force or len(compressed) < original_size:
                        final_data = compressed
                        reduction = (1 - len(final_data)/original_size) * 100
                        msg = f"解包+优化（{'8-bit PNG' if options.use_png or options.engine != 'mv/mz' else 'WebP'}, 减小{reduction:.1f}%）"
                    else:
                        msg = "解包（压缩后体积增大，保持原样）"
                except Exception as e:
                    msg = f"解包图片处理失败: {str(e)}"
            # 音频处理
            elif options.audio_enabled and cat == 'audio':
                try:
                    compressed = compressor.compress_audio(raw_data, options.audio_bitrate)
                    if options.force or len(compressed) < original_size:
                        final_data = compressed
                        reduction = (1 - len(final_data)/original_size) * 100
                        msg = f"解包+转码（减小{reduction:.1f}%）"
                    else:
                        msg = "解包（压缩后体积增大，保持原样）"
                except:
                    pass
            # 视频处理
            elif options.video_enabled and cat == 'video':
                try:
                    compressed, encoder = compressor.compress_video(raw_data, options.video_crf)
                    if options.force or len(compressed) < original_size:
                        final_data = compressed
                        reduction = (1 - len(final_data)/original_size) * 100
                        msg = f"解包+视频压缩({encoder}, 减小{reduction:.1f}%)"
                    else:
                        msg = "解包（压缩后体积增大，保持原样）"
                except:
                    pass

        # 4. 写入文件
        with open(output_file, 'wb') as f:
            f.write(final_data)
            
        return True, msg, original_size - len(final_data), rel_path, archive.path
        
    except Exception as e:
        return False, f"解包压缩失败: {str(e)}", 0, rel_path, archive.path


def main():
    parser = argparse.ArgumentParser(
        description='RPG Maker VX/VX Ace/MV/MZ 资源压缩工具  py脚本版',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog='''
智能压缩模式:
  处理未加密文件时，无需提供 -k
  处理加密文件（.rpgmvp等）时，自动检测并提示需要 -k

示例:
  # 恢复图片（可以直接查看）
  python rm_compress_thread.py -d ./img 
  
  # 压缩未加密图片（PNG→WebP，保持.png后缀）
  python rm_compress_thread.py -c -p -d ./img 
  
  # 混合处理（加密的用-k解密压缩，未加密的直接压缩）
  python rm_compress_thread.py -k System.json -c -p -d ./img
  
  # 仅处理未加密的ogg音频（降低码率）
  python rm_compress_thread.py -c -a -d ./audio
  
  # 视频压缩
  python rm_compress_thread.py -c -v -d ./movies
  
  # 全部压缩（图片+音频+视频）
  python rm_compress_thread.py -k System.json -c -p -a -v -d ./
  
  # 使用 8-bit PNG 压缩（替代 WebP，解决部分游戏引擎报错）
  python rm_compress_thread.py -k System.json -c --png -d ./img
  
提示:
  - 压缩后的文件保持原扩展名（伪装），方便引擎读取
  - 视频默认保持原扩展名（如.avi），加-r使用.webm
  - 自动备份: 原始目录会被移动到 ./Old/ 目录下，压缩后的文件将存放在原路径
        '''
    )
    
    parser.add_argument('-d', '--dir', nargs='+', required=True, help='输入目录（支持多个，按顺序处理）')
    parser.add_argument('-o', '--output', help='输出目录（仅建议处理单个目录时使用）')
    parser.add_argument('-k', '--keyfile', help='System.json路径（处理加密文件时需要）')
    
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument('-c', '--compress', action='store_true', help='压缩模式（智能：加密文件需-k，未加密不需要）')
    mode_group.add_argument('-de', '--decrypt', action='store_true', dest='decrypt_mode', help='解密模式（必须需要-k）')
    
    # 图片处理模式互斥组
    img_group = parser.add_mutually_exclusive_group()
    img_group.add_argument('-p', '--image', nargs='?', const=85, type=int, metavar='Q', help='图片压缩为WebP (默认)，质量1-100')
    img_group.add_argument('--png', nargs='?', const=85, type=int, metavar='Q', help='使用 8-bit PNG 压缩 (兼容性更好)，质量1-100')
    
    parser.add_argument('-a', '--audio', nargs='?', const='96k', metavar='B', help='音频压缩，比特率如96k/128k')
    parser.add_argument('-v', '--video', nargs='?', const=31, type=int, metavar='C', help='视频压缩为WebM，CRF 0-63')
    parser.add_argument('-r', '--real', action='store_true', help='视频使用真实.webm后缀（默认保持原后缀）')
    parser.add_argument('--force', action='store_true', help='强制压缩即使体积增大')
    parser.add_argument('--mz', action='store_true', help='强制MZ模式')
    parser.add_argument('-j', '--jobs', type=int, default=os.cpu_count() or 4, help='并发线程数')
    
    args = parser.parse_args()
    
    # 确定模式
    if args.decrypt_mode:
        mode = 'decrypt'
    elif args.compress:
        mode = 'compress'
    else:
        mode = 'restore'
    
    # 加载初始密钥（如果提供了 -k）
    key_hex = None
    is_mz = None
    key_available = False
    
    if args.keyfile:
        if not os.path.exists(args.keyfile):
            print(f"错误: 找不到密钥文件 {args.keyfile}")
            return 1
        
        try:
            with open(args.keyfile, 'r', encoding='utf-8') as f:
                data = json.load(f)
            key_hex = data.get('encryptionKey', '')
            if key_hex:
                key_available = True
                is_mz = 'hasEncryptedImages' in data
                print(f"已加载密钥，引擎: {'MZ' if is_mz else 'MV'}")
            else:
                print("警告: System.json 中未找到 encryptionKey")
        except Exception as e:
            print(f"加载密钥失败: {e}")
            return 1
    
    if args.mz:
        is_mz = True
    
    # 初始化
    crypto = RPGMakerCrypto(key_hex if key_available else None, is_mz)
    compressor = ResourceCompressor()
    
    # 开始顺序处理所有目录
    total_success = 0
    total_saved = 0
    start_time = time.time()
    
    print(f"模式: {mode}")
    print(f"目录数: {len(args.dir)}")
    print(f"并发: {args.jobs} 线程\n")
    
    for dir_path in args.dir:
        p = Path(dir_path).resolve()
        if not p.is_dir():
            print(f"跳过无效目录: {p}")
            continue
        
        success, saved = process_single_directory(p, args, mode, crypto, compressor)
        total_success += success
        total_saved += saved
    
    elapsed = time.time() - start_time
    print(f"\n{'='*40}")
    print(f"所有任务已完成！")
    print(f"总处理成功文件: {total_success}")
    print(f"总节省体积: {total_saved/1024/1024:.2f} MB")
    print(f"总耗时: {elapsed:.1f}秒")
    print(f"{'='*40}\n")
    
    return 0


if __name__ == '__main__':
    sys.exit(main())
