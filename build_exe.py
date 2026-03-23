import PyInstaller.__main__
import os
import shutil

def build():
    # 确保 bin 文件夹中已经有 ffmpeg.exe (如果用户没有放，请提醒)
    if not os.path.exists("bin/ffmpeg.exe"):
        print("警告: bin/ffmpeg.exe 不存在。建议将 ffmpeg.exe 放在 bin/ 目录下，以便一同打包。")
    
    # 打包配置
    params = [
        'main.py',              # 入口文件
        '--name=RPGMakerCompressor',  # 生成的 exe 名称
        '--windowed',           # 不显示控制台窗口
        '--onefile',            # 打包成单文件 (注意：由于包含 ffmpeg，启动慢的话改用 --onedir)
        # '--onedir',          # 打包成单文件夹 (推荐性能模式)
        '--add-data=bin;bin',   # 包含 bin 文件夹
        '--add-data=resources;resources', # 包含 resources 文件夹
        '--icon=resources/icon.ico' if os.path.exists("resources/icon.ico") else '', # 图标
        '--clean',
    ]
    
    # 过滤掉空的字符串
    params = [p for p in params if p]
    
    print(f"正在开始打包...")
    PyInstaller.__main__.run(params)
    print(f"打包完成！请查看 dist 目录。")

if __name__ == "__main__":
    build()
