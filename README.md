# 音频混音助手

## 📋 项目描述
音频混音助手是一款用于将原始音频与混音片段进行混合的桌面工具。支持批量处理、拖拽添加文件、自动匹配和手动匹配等功能。

## 🏷️ 版本信息
- 当前版本：v1.0.4

## ✨ 功能特性
- 支持拖拽添加音频文件和文件夹
- 自动匹配原始音频和混音文件夹
- 支持手动匹配和批量匹配
- 可调节混音音量（±50dB）
- 支持多线程并行处理
- 支持输出格式：WAV、MP3、FLAC、OGG、M4A
- 可选择是否添加 `_mixed` 后缀
- 实时进度显示
- 配置自动保存
- 自定义应用程序图标

## 📅 更新日志和说明
详见 [CHANGELOG.md](CHANGELOG.md)
详见 [PROJECTRULES.md](PROJECTRULES.md)

## 🛠️ 安装与使用
1. 克隆仓库：`git clone [远程仓库地址]`
2. 安装依赖：`pip install -r requirements.txt`
3. 运行程序：`python src/audio_mixer_gui.py`

## 📦 打包
```bash
build.bat
```
打包后的 exe 文件位于 `dist/` 目录。

## 📁 项目结构
```
音频混音/
├── src/                    # 源代码
│   └── audio_mixer_gui.py
├── resources/              # 资源文件
│   ├── configs/           # 配置文件
│   ├── icons/             # 图标
│   └── images/            # 图片
├── docs/                   # 文档
├── requirements.txt        # 依赖
├── build.bat              # 打包脚本
└── 音频混音助手.spec      # PyInstaller 配置
```

## 👤 作者
- 作者名称：weizhigao21
- 联系方式：1493785847@qq.com

## 🤝 贡献
欢迎提交 Issue 和 Pull Request！

## 📄 许可证
- MIT
