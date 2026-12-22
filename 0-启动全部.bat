@echo off
chcp 65001 >nul
title 启动全部（测试平台 + 被测 A 前后端）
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
echo   ================================================
echo    1/3  A 后端（Spring Boot，18092）
echo   ================================================
pwsh -NoProfile -ExecutionPolicy Bypass -File "%~dp0..\RuoYi-Vue\scripts\Start-Backend-A.ps1"
if errorlevel 1 (
    echo.
    echo [失败] A 后端没起来，日志：D:\RuoYi-Vue\logs\backend-a.err.log
    echo.
    pause
    exit /b 1
)

echo.
echo   ================================================
echo    2/3  A 前端（Vite dev，18090）
echo   ================================================
pwsh -NoProfile -ExecutionPolicy Bypass -File "%~dp0..\RuoYi-Vue3\scripts\Start-Frontend-A.ps1"
if errorlevel 1 (
    echo.
    echo [失败] A 前端没起来，日志：D:\RuoYi-Vue3\logs\frontend-a.err.log
    echo.
    pause
    exit /b 1
)

echo.
echo   ================================================
echo    3/3  测试平台（API + Worker + 看护，5100）
echo   ================================================
pwsh -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\Start-Platform.ps1"
if errorlevel 1 (
    echo.
    echo [失败] 平台没起来，日志：D:\GP-WebAutoTest\storage\logs\
    echo.
    pause
    exit /b 1
)

echo.
echo   全部就绪：
echo     被测系统 A   http://127.0.0.1:18090   （后端 18092）
echo     测试平台     http://127.0.0.1:5100
echo.
echo   三环境（env_b / env_variant）不在这里起，需要时跑：
echo     pwsh -NoProfile -File scripts\dev\start_stack.ps1
echo   体检：pwsh -NoProfile -File scripts\dev\check_stack.ps1
echo   停止：双击 9-停止全部.bat
echo.

start "" "http://127.0.0.1:18090"
ping -n 4 127.0.0.1 >nul
popd
exit /b 0
