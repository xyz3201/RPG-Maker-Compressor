from PIL import Image
import struct

try:
    img = Image.open('resources/icon.ico')
    print(f"ICO基本信息:")
    print(f"  格式: {img.format}")
    print(f"  大小: {img.size}")
    print(f"  模式: {img.mode}")
    
    # 检查是否包含多种尺寸
    with open('resources/icon.ico', 'rb') as f:
        f.seek(4)  # 跳过保留字段和图像类型
        count = struct.unpack('H', f.read(2))[0]
        print(f"\n包含 {count} 个图标尺寸:")
        
        for i in range(count):
            width = struct.unpack('B', f.read(1))[0]
            height = struct.unpack('B', f.read(1))[0]
            if width == 0:
                width = 256
            if height == 0:
                height = 256
            print(f"  尺寸 {i+1}: {width}x{height}")
            
            # 跳过颜色数、保留、颜色平面、每像素位数
            f.read(8)
            # 跳过大小和偏移量
            f.read(8)
    
    print("\n✓ 图标文件格式正常")
    
except Exception as e:
    print(f"错误: {e}")
