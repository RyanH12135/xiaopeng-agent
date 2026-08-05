# 阿里云 ECS 部署手册（已实测）

## 1. 购买 ECS

- 地域：华东（cn-hangzhou / cn-shanghai），离 DeepSeek API 近、国内评委访问快
- 实例：2vCPU / 4GB 起（本项目负载极轻：LLM 在 API 侧，服务器只跑编排）
- 系统：Ubuntu 22.04
- 带宽：按流量计费，峰值 100Mbps（比赛演示流量极小）
- 安全组放行：22（SSH）、8080（HTTP，高位端口无需备案域名）

> 注意：国内服务器 80/443 对外服务需域名备案（流程 3-20 天，比赛期赶不上）。
> 用**高位端口 + IP 直访**（`http://IP:8080`）合法常规；对外展示时再配域名。

## 2. 自动化部署（推荐）

本机需 Python venv（已装 paramiko），密码从环境变量读，不落盘：

```bash
ECS_PASS=<root密码> ./.venv/Scripts/python tools/deploy_ecs.py probe    # 连接测试 + 环境侦察
ECS_PASS=<root密码> ./.venv/Scripts/python tools/deploy_ecs.py upload   # 打包上传代码（排除 .venv/.git/视频）
ECS_PASS=<root密码> ./.venv/Scripts/python tools/deploy_ecs.py build    # Docker 构建（nohup 后台 + 日志轮询）
ECS_PASS=<root密码> ./.venv/Scripts/python tools/deploy_ecs.py nginx    # Nginx 8080 反代 + 限流
ECS_PASS=<root密码> ./.venv/Scripts/python tools/deploy_ecs.py verify   # 公网验证
```

实测注意事项：
- Dockerfile 的 pip 必须走阿里云镜像（`mirrors.aliyun.com`），默认 PyPI 在服务器上仅 ~10kB/s（构建数小时），镜像站秒级
- build 中 docker daemon 繁忙，`docker ps` 等命令会排队阻塞 SSH 超时——轮询只查日志文件（完成标记 `Container.*Running`）
- 后台命令必须 `setsid + </dev/null + 输出重定向`，否则持有 SSH 通道 fd 导致 paramiko 超时

## 3. 手动部署（备用）

```bash
ssh root@<ECS公网IP>
curl -fsSL https://get.docker.com | sh && systemctl enable --now docker
# 代码：git clone 或本地 tar 上传后解压到 /opt/xiaopeng-agent
cd /opt/xiaopeng-agent
echo "DEEPSEEK_API_KEY=sk-xxx" >> .env
docker compose up -d --build
curl http://localhost:8000/api/health   # 验证
```

## 4. Nginx 反代（8080 + 限流防刷）

已内置在 `tools/deploy_ecs.py nginx`：监听 8080 → 代理 8000（含 WebSocket upgrade），
`/api/` 限流 20r/m/IP（评委手动操作远低于此；爬虫被拦，防按流量计费被刷），静态资源 60r/m，
`server_tokens off` 隐藏版本号。

Nginx 配置为 `server_name _`（匹配任意域名）——域名解析到该 IP 后 `http://域名:8080` 直接可用，无需改配置。

## 5. 验证

- `curl http://<IP>:8080/api/health` → `{"status":"healthy","llm_configured":true,...}`
- 打开 `http://<IP>:8080/` → 座舱界面，点场景按钮逐一体验
- `tools/api_smoke.py http://<IP>:8080` → 全链路冒烟（会话/场景/真实 LLM/确认流/WebSocket）
- 无 Key 时自动降级规则规划器，演示不会中断

## 6. 安全与费用提醒

- 实例仅保留比赛期间使用；评选结束（8/20）后**释放实例或删安全组规则**，防按量计费持续扣费
- 部署完成后建议修改 root 密码
- 公网扫描器会扫代理端口（nginx 日志可见 CONNECT 扫描），限流 + 高位端口 + 无代理配置已可拦截
