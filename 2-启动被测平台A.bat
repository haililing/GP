@echo off
chcp 65001 >nul
title 启动被测平台 A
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
echo   正在启动被测平台 A，请稍候 ...
echo.

pwsh -NoProfile -ExecutionPolicy Bypass -File "%~dp0..\RuoYi-Vue\scripts\Start-Backend-A.ps1"
if errorlevel 1 (
    echo.
    echo [失败] A 后端没起来，日志：D:\RuoYi-Vue\logs\backend-a.err.log
    echo.
    pause
    exit /b 1
)

pwsh -NoProfile -ExecutionPolicy Bypass -File "%~dp0..\RuoYi-Vue3\scripts\Start-Frontend-A.ps1"
if errorlevel 1 (
    echo.
    echo [失败] A 前端没起来，日志：D:\RuoYi-Vue3\logs\frontend-a.err.log
    echo.
    pause
    exit /b 1
)

echo.
echo   已就绪，正在打开浏览器 ...
start "" "http://127.0.0.1:18090"
ping -n 4 127.0.0.1 >nul
popd
exit /b 0
