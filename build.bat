@echo off
chcp 65001 >nul
echo 正在打包音频混音助手...
echo.

pip install pyinstaller -q

pyinstaller --noconfirm --onefile --windowed ^
    --name "音频混音助手" ^
    --version-file "version_info.txt" ^
    --add-data "tkinterdnd2;tkinterdnd2" ^
    --hidden-import "tkinterdnd2" ^
    --hidden-import "pydub" ^
    --collect-all "tkinterdnd2" ^
    audio_mixer_gui.py

echo.
if exist "dist\音频混音助手.exe" (
    echo 打包完成！
    echo 输出文件: dist\音频混音助手.exe
) else (
    echo 打包失败，请检查错误信息
)
pause
