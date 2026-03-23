import os
from pathlib import Path
from typing import Optional, Tuple, List
import threading
from concurrent.futures import ThreadPoolExecutor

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
            start_pos = f.tell()
            
            if self.version >= 3:
                f.seek(start_pos)
                seed_raw = f.read(4)
                if seed_raw:
                    seed = int.from_bytes(seed_raw, 'little')
                    init_key = (seed * 9 + 3) & 0xFFFFFFFF
                    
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
                            break
                        if self.files: return
                    except: pass
            
            # 策略 2: RGSS1A/2A (XP/VX)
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

    def get_file_data(self, offset: int, size: int, key: int) -> bytes:
        with open(self.path, 'rb') as f:
            f.seek(offset)
            data = f.read(size)
            if self.version == 3:
                # 尝试多种解密变体
                res7, _ = self._decrypt_bytes_v3(data, key, multiplier=7)
                if res7.startswith(b'\x89PNG') or res7.startswith(b'\xff\xd8') or res7.startswith(b'RIFF'):
                    return bytes(res7)
                res9, _ = self._decrypt_bytes_v3(data, key, multiplier=9)
                if res9.startswith(b'\x89PNG') or res9.startswith(b'\xff\xd8') or res9.startswith(b'RIFF'):
                    return bytes(res9)
                return bytes(res7)
            else:
                # RGSS1A/2A 模式
                res = bytearray(data)
                for i in range(len(res)):
                    res[i] ^= (key >> (8 * (i % 4))) & 0xFF
                    if i % 4 == 3: key = (key * 7 + 3) & 0xFFFFFFFF
                return bytes(res)

    def extract_all(self, output_dir: Path, max_workers: int = 4, progress_callback=None, stop_flag_func=None):
        if not self.files: return
        
        completed = 0
        total = len(self.files)
        lock = threading.Lock()

        def worker(file_info):
            nonlocal completed
            if stop_flag_func and stop_flag_func(): return
            
            name, offset, size, key = file_info
            out_path = output_dir / name
            out_path.parent.mkdir(parents=True, exist_ok=True)
            
            try:
                data = self.get_file_data(offset, size, key)
                with open(out_path, 'wb') as f:
                    f.write(data)
            except: pass
            
            with lock:
                completed += 1
                if progress_callback:
                    progress_callback(completed, total, name)

        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            executor.map(worker, self.files)
