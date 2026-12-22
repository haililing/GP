@echo off
chcp 65001 >nul
title 启动测试平台
setlocal EnableExtensions
pushd "%~dp0" >nul 2>nul

where pwsh.exe >nul 2>nul
if errorlevel 1 (
    echo [错误] 找不到 pwsh.exe（PowerShell 7）。先安装 PowerShell 7 或把它加进 PATH。
    echo.
    pause
    exit /b 1
)

echo.
echo   正在启动测试平台，请稍候 ...
echo.

pwsh -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\Start-Platform.ps1"
if errorlevel 1 (
    echo.
    echo [失败] 平台没起来，原因见上面的提示。日志：D:\GP-WebAutoTest\storage\logs\
    echo.
    pause
    exit /b 1
)

echo.
echo   已就绪，正在打开浏览器 ...
start "" "http://127.0.0.1:5100"
ping -n 4 127.0.0.1 >nul
popd
exit /b 0
