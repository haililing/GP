@echo off
chcp 65001 >nul
title 停止全部（保留 MySQL 与 Redis）
setlocal EnableExtensions
pushd "%~dp0" >nul 2>nul

where pwsh.exe >nul 2>nul
if errorlevel 1 (
    echo [错误] 找不到 pwsh.exe（PowerShell 7）。
    echo.
    pause
    exit /b 1
)

echo.
echo   MySQL 与 Redis 不在停止范围内（库和数据都在里面）。
echo.

echo   [1/2] 测试平台（看护 → Worker → API）
pwsh -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\Stop.ps1"
echo.

echo   [2/2] 三套 A 后端（18092/18094/18096）与三个前端 dev server（18090/18093/18095）
pwsh -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\dev\stop_stack.ps1"
echo.

echo   当前端口状态：
pwsh -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\dev\port_status.ps1"

echo.
echo   完成。重新启动：双击 0-启动全部.bat（或 1-/2- 单个脚本）。
echo.
pause
popd
exit /b 0
