# 本地启动指南（被测系统 A + 测试平台）

## 一、前提

| 依赖 | 说明 |
|---|---|
| MySQL 8 | Windows 服务 `MySQL80` 需 Running；库：`ry_asset_verify_20261122`（A 主库）、`ry_asset_env_a/env_b/variant`（环境池）、`gp_webautotest`（平台） |
| Redis | Windows 服务 `Redis`，端口 **6379**（各实例按 db 0–3 隔离） |
| JDK 21 | `C:\Program Files\Java\jdk-21.0.12.1` |
| 产物 | `D:\RuoYi-Vue\ruoyi-admin\target\ruoyi-admin.jar`（缺失时先构建，见第四节） |

两个 Windows 服务都是开机自启，重启机器后一般只需确认它们 Running。

## 二、启动（一条命令）

```powershell
powershell -ExecutionPolicy Bypass -File D:\GP-WebAutoTest\scripts\dev\start_stack.ps1
```

脚本拉起三套 A 环境与平台：

| 角色 | 前端 | 后端 | 库 | 上传目录 |
|---|---|---|---|---|
| env_a | 18090 | 18092 | `ry_asset_env_a` | `uploads_a` |
| env_b | 18093 | 18094 | `ry_asset_env_b` | `uploads_b` |
| env_variant | 18095 | 18096 | `ry_asset_variant` | `uploads_variant` |
| 平台 API + Worker + 看护 | 5100 | — | `gp_webautotest` | — |

> 日常演示只起 env_a 就够；`0-启动全部.bat` 起 env_a + 平台。三套同时在线时给 512m 堆。
> 看护与 Worker 不占端口，靠 `storage/{worker,supervisor}.lock` 保证单实例。

后端启动约 35–45 秒，前端 Vite 首次编译约 10–20 秒。

## 三、检查

```powershell
powershell -ExecutionPolicy Bypass -File D:\GP-WebAutoTest\scripts\dev\check_stack.ps1
```

全部 OK 时给出入口：

- 被测系统 A（资产与维修）：<http://127.0.0.1:18090>
- 测试平台：<http://127.0.0.1:5100>

账号口令只保存在 `.local\credentials.json` 与 `.local\a-redesign-runtime.json`，不写进文档与代码。

## 四、手动启动（脚本不可用时）

```powershell
# 以 env_a 为例；env_b / env_variant 换端口、库名、redis db 与上传目录
& 'C:\Program Files\Java\jdk-21.0.12.1\bin\java.exe' -jar D:\RuoYi-Vue\ruoyi-admin\target\ruoyi-admin.jar `
  --server.port=18092 `
  '--spring.datasource.druid.master.url=jdbc:mysql://127.0.0.1:3306/ry_asset_env_a?useUnicode=true&characterEncoding=utf8&zeroDateTimeBehavior=convertToNull&useSSL=false&serverTimezone=Asia/Shanghai&allowPublicKeyRetrieval=true' `
  --spring.datasource.druid.master.username=gp_env --spring.datasource.druid.master.password=<见 .local> `
  --spring.redis.host=127.0.0.1 --spring.redis.port=6379 --spring.redis.database=1 `
  --spring.data.redis.host=127.0.0.1 --spring.data.redis.port=6379 --spring.data.redis.database=1 `
  --ruoyi.profile=D:/RuoYi-Vue/uploads_a

# 前端
cd D:\RuoYi-Vue3
$env:VITE_PROXY_TARGET='http://127.0.0.1:18092'; $env:VITE_HOME_VIEW='asset'; npm run dev -- --port 18090 --host 127.0.0.1

# 平台
cd D:\GP-WebAutoTest
.\.venv\Scripts\python.exe -B -u run.py
.\.venv\Scripts\python.exe -B -u -m platform_app.worker
```

需要重新构建 jar 时：

```powershell
cd D:\RuoYi-Vue
$env:JAVA_HOME='C:\Program Files\Java\jdk-21.0.12.1'
mvn -q -DskipTests -pl ruoyi-admin -am package
```

构建前先停掉所有 `java -jar ruoyi-admin.jar` 进程，否则 jar 被占用。

## 五、停止

```powershell
powershell -ExecutionPolicy Bypass -File D:\GP-WebAutoTest\scripts\dev\stop_stack.ps1
```

只停应用进程，MySQL 与 Redis 服务保持运行。

## 六、常见问题

| 现象 | 原因 | 处理 |
|---|---|---|
| 前端 404 / 白屏 | Vite 还没编译完，或代理指向错端口 | 等 10 秒刷新；确认 `VITE_PROXY_TARGET` 与后端端口一致 |
| 登录提示"密码错误 5 次锁定" | 账号口令与库中散列不一致 | 等 10 分钟，或清 Redis 对应 db 的 `pwd_err_cnt:*` |
| 任务报 `ENV_UNAVAILABLE` | 环境池没有该项目可用环境 | 看 `environment` 表状态；`BROKEN` 用 `python scripts/env/env_cli.py reset --env <code>` |
| 后端启动即退出 | 端口被占 / 数据库连不上 / Redis 未起 | 看控制台错误；先跑 `check_stack.ps1` |
| 前端能开但接口 401 | 后端 Redis db 与本实例不一致 | 确认两套 `spring.redis.*` 与 `spring.data.redis.*` 都传了同一个 db |
