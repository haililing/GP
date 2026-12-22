@echo off
chcp 65001 >nul
setlocal EnableExtensions
title 启动隔离测试环境 env_b
pushd "%~dp0" || exit /b 1
set "PYTHONIOENCODING=utf-8"
set "PY=.venv\Scripts\python.exe"
if not exist "%PY%" (
    echo [错误] 找不到项目的 Python 虚拟环境，请检查 .venv 目录。
    goto failed
)
echo 正在启动设备资产系统的隔离测试环境 env_b ...
"%PY%" -m scripts.env.start_sut --env env_b --xmx 512m
if errorlevel 1 goto failed

echo 正在检查前端、后端和接口代理 ...
"%PY%" -c "import requests,sys; urls=['http://127.0.0.1:18093/','http://127.0.0.1:18094/captchaImage','http://127.0.0.1:18093/dev-api/captchaImage']; r=[requests.get(u,timeout=5) for u in urls]; sys.exit(0 if all(x.status_code==200 for x in r) and all(x.json().get('code')==200 for x in r[1:]) else 1)"
if errorlevel 1 goto failed
echo [就绪] env_b 访问地址 http://127.0.0.1:18093
if /i not "%~1"=="--no-browser" start "" "http://127.0.0.1:18093"
popd
exit /b 0

:failed
echo [失败] 请检查上方提示、MySQL 和 Redis 服务以及 18093、18094 端口。
popd
if /i not "%~1"=="--no-browser" pause
exit /b 1
