@echo off
chcp 65001 >nul
echo 正在打包音频混音助手...
echo.

pip install pyinstaller -q

pyinstaller --noconfirm --clean "音频混音助手.spec"

echo.
if exist "dist\音频混音助手.exe" (
    echo 打包完成！
    echo 输出文件: dist\音频混音助手.exe
) else (
    echo 打包失败，请检查错误信息
)
pause
