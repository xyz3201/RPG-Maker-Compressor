import io
from pathlib import Path
from typing import Optional, Tuple, List
from PIL import Image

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
    
    def restore_image(self, data: bytes) -> Tuple[bytes, str]:
        """智能恢复图片，自动识别 PNG 或 WebP"""
        # 首先检查是否是正常图片
        real_format = self.detect_content_type(data)
        if real_format != 'unknown':
            return data, real_format
            
        # 检查文件大小
        if len(data) < self.HEADER_LEN:
            raise ValueError("文件太小，且无法识别格式")
            
        # 如果有密钥，尝试解密
        if self._key:
            try:
                decrypted = self.decrypt(data)
                real_format = self.detect_content_type(decrypted)
                if real_format != 'unknown':
                    return decrypted, real_format
            except Exception:
                pass
            
        # 尝试处理只有伪装头的情况（没有 XOR 加密）
        # 检查是否有伪头部
        if len(data) >= self.HEADER_LEN and data[:16] == self.FAKE_HEADER:
            # 可能是 WebP 格式：跳过伪头部（16字节）后的前 12 字节应该是 WebP 头
            body = data[self.HEADER_LEN:]
            if len(body) >= 12:
                # WebP 头: RIFF + size(4) + WEBP
                # 这里我们直接跳过伪头部和 WebP 头
                restored = b'RIFF' + body[4:8] + b'WEBP' + body[12:]
                real_format = self.detect_content_type(restored)
                if real_format == 'webp':
                    return restored, 'webp'
                # 如果不是 WebP，尝试 PNG
                restored = self.PNG_HEADER + body[self.HEADER_LEN:]
                real_format = self.detect_content_type(restored)
                if real_format != 'unknown':
                    return restored, real_format
            
        raise ValueError("无法识别图片格式。请确认密钥是否正确或文件是否为加密图片。")

    @staticmethod
    def is_encrypted(filename: str) -> Tuple[bool, str]:
        ext = Path(filename).suffix.lower()
        if ext in ['.rpgmvp', '.png_']:
            return True, 'image'
        elif ext in ['.rpgmvm', '.m4a_']:
            return True, 'audio'
        elif ext in ['.rpgmvo', '.ogg_']:
            return True, 'audio'
        
        # 非加密文件也返回其分类
        if ext in ['.png', '.jpg', '.jpeg', '.webp']:
            return False, 'image'
        elif ext in ['.m4a', '.ogg', '.wav']:
            return False, 'audio'
        elif ext in ['.mp4', '.webm']:
            return False, 'video'
            
        return False, 'unknown'
    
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
