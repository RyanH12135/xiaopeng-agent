"""阿里云 ECS 部署助手（paramiko 非交互 SSH/SFTP）。

用法（密码从环境变量 ECS_PASS 读取，不落盘）:
    ECS_PASS=xxx .venv/Scripts/python tools/deploy_ecs.py probe       # 连接测试 + 环境侦察
    ECS_PASS=xxx .venv/Scripts/python tools/deploy_ecs.py upload      # 打包上传代码
    ECS_PASS=xxx .venv/Scripts/python tools/deploy_ecs.py setup       # 装 Docker + compose up
    ECS_PASS=xxx .venv/Scripts/python tools/deploy_ecs.py nginx       # Nginx 80 -> 8000 反代
    ECS_PASS=xxx .venv/Scripts/python tools/deploy_ecs.py verify      # 公网验证

环境变量: ECS_HOST(默认 115.29.196.253) / ECS_USER(默认 root)
"""
from __future__ import annotations

import io
import os
import subprocess
import sys
import tarfile
import time
from pathlib import Path

import paramiko

HOST = os.getenv("ECS_HOST", "115.29.196.253")
USER = os.getenv("ECS_USER", "root")
PASS = os.getenv("ECS_PASS", "")
ROOT = Path(__file__).resolve().parents[1]
REMOTE_DIR = "/opt/xiaopeng-agent"

# 不打包进服务器的内容
EXCLUDE = {".venv", ".git", ".pytest_cache", "__pycache__", "docs/video", "node_modules", ".idea"}


def connect() -> paramiko.SSHClient:
    if not PASS:
        print("错误：请先设置环境变量 ECS_PASS", file=sys.stderr)
        sys.exit(1)
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(HOST, username=USER, password=PASS, timeout=20)
    return client


def run(client: paramiko.SSHClient, cmd: str, timeout: int = 300) -> tuple[int, str, str]:
    stdin, stdout, stderr = client.exec_command(cmd, timeout=timeout)
    out = stdout.read().decode("utf-8", errors="replace")
    err = stderr.read().decode("utf-8", errors="replace")
    return stdout.channel.recv_exit_status(), out, err


def cmd_probe(client: paramiko.SSHClient) -> None:
    for cmd in [
        "uname -a && echo --- && nproc && free -h | head -2 && df -h / | tail -1",
        "which docker && docker --version || echo DOCKER_NOT_INSTALLED",
        "which docker-compose || which 'docker compose' || echo NO_COMPOSE",
        "curl -s -o /dev/null -w 'deepseek api http=%{http_code} (%{time_total}s)\n' --max-time 10 https://api.deepseek.com/ 2>&1 || echo DEEPSEEK_UNREACHABLE",
    ]:
        code, out, err = run(client, cmd, timeout=30)
        print(f"$ {cmd}\n{out.strip() or err.strip()}")
    # 80 端口是否已放行（从服务器视角连自己）
    code, out, _ = run(client, "curl -s -o /dev/null -w '%{http_code}' --max-time 5 http://127.0.0.1/ || echo NO_SERVICE", timeout=15)
    print(f"本机 80 端口探测: {out}")


def cmd_upload(client: paramiko.SSHClient) -> None:
    """本地 tar 打包（排除大目录）→ SFTP 上传 → 服务器解压。"""
    print("本地打包…")
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for p in ROOT.rglob("*"):
            rel = p.relative_to(ROOT)
            if any(part in EXCLUDE for part in rel.parts):
                continue
            if p.is_file():
                tar.add(p, arcname=f"xiaopeng-agent/{rel}")
    data = buf.getvalue()
    print(f"包大小: {len(data) / 1024 / 1024:.1f} MB")

    sftp = client.open_sftp()
    try:
        sftp.mkdir(REMOTE_DIR)
    except IOError:
        pass
    remote_tar = f"/tmp/xpagent.tar.gz"
    with sftp.open(remote_tar, "wb") as f:
        f.write(data)
    sftp.close()
    print("上传完成，解压…")
    # 包内目录前缀为 xiaopeng-agent/，解压到 /opt 下即 /opt/xiaopeng-agent
    code, out, err = run(client, f"mkdir -p /opt && tar -xzf {remote_tar} -C /opt && rm {remote_tar} && ls {REMOTE_DIR}", timeout=60)
    print(out or err)


def cmd_setup(client: paramiko.SSHClient) -> None:
    code, out, err = run(client, "which docker || echo NO", timeout=15)
    if "NO" in out:
        print("安装 Docker…")
        run(client, "curl -fsSL https://get.docker.com | sh", timeout=600)
        run(client, "systemctl enable --now docker", timeout=60)
    # docker compose 插件（Docker 29 通常自带，缺则装）
    code, out, err = run(client, "docker compose version || docker-compose --version || echo NO_COMPOSE", timeout=30)
    if "NO_COMPOSE" in out:
        print("安装 docker compose 插件…")
        run(client, "apt-get install -y -qq docker-compose-plugin", timeout=300)
    print(out.strip())
    code, out, err = run(client, f"cd {REMOTE_DIR} && docker compose up -d --build", timeout=600)
    print(out[-2000:] if len(out) > 2000 else out or err)
    time.sleep(3)
    code, out, err = run(client, "curl -s http://127.0.0.1:8000/api/health", timeout=15)
    print("health:", out or err)


def cmd_build(client: paramiko.SSHClient) -> None:
    """setsid 后台构建（SSH 断开不中断），轮询容器状态直到完成。

    注意：后台命令必须 < /dev/null 且重定向输出，否则持有 SSH 通道 fd，
    通道永不 EOF，paramiko recv 超时。
    """
    code, out, err = run(
        client,
        f"cd {REMOTE_DIR} && setsid nohup docker compose up -d --build "
        f"> /tmp/xp_build.log 2>&1 < /dev/null & echo started",
        timeout=30,
    )
    print(out or err)
    # 注意：build 进行中 docker daemon 繁忙，轮询只查日志文件（不碰 daemon，避免 exec 排队超时）
    for i in range(40):  # 最多 ~10 分钟
        time.sleep(15)
        code, out, err = run(client, "grep -c 'Container.*Started' /tmp/xp_build.log || true", timeout=30)
        if out.strip() not in ("", "0"):
            code, out, err = run(client, "tail -4 /tmp/xp_build.log", timeout=30)
            print(out or err)
            time.sleep(3)
            code, out, err = run(client, "curl -s http://127.0.0.1:8000/api/health", timeout=15)
            print("health:", out or err)
            return 0
        if i % 4 == 0:  # 每 ~60s 报一次日志尾部
            code, out, _ = run(client, "tail -c 300 /tmp/xp_build.log 2>/dev/null | tr '\\r' '\\n' | tail -2", timeout=30)
            print(f"[{i * 15}s] {out.strip()}")
            # 构建失败早退（日志有 ERROR/failed 关键字）
            code, out, _ = run(client, "grep -cE 'ERROR|error:|failed' /tmp/xp_build.log || true", timeout=30)
            if out.strip() not in ("", "0"):
                code, out, err = run(client, "tail -10 /tmp/xp_build.log", timeout=30)
                print("构建失败：", out or err, file=sys.stderr)
                return 1
    print("构建超时（>10 分钟），请检查 /tmp/xp_build.log", file=sys.stderr)
    return 1


def cmd_nginx(client: paramiko.SSHClient) -> None:
    # 高位端口 8080（国内服务器 80/443 需备案域名，IP 直访用高位端口合法常规）
    # 限流防刷：20r/m 对手动演示（评委操作 >6s/次）和自动化测试足够，爬虫远超此频率被拦
    conf = """limit_req_zone $binary_remote_addr zone=api:10m rate=20r/m;
limit_req_zone $binary_remote_addr zone=static:10m rate=60r/m;
server {
    listen 8080;
    server_name _;
    server_tokens off;
    client_max_body_size 10m;

    location /api/ {
        limit_req zone=api burst=5 nodelay;
        proxy_pass http://127.0.0.1:8000;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_read_timeout 300s;
        proxy_buffering off;
    }
    location /ws/ {
        limit_req zone=api burst=5 nodelay;
        proxy_pass http://127.0.0.1:8000;
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_read_timeout 300s;
        proxy_buffering off;
    }
    location / {
        limit_req zone=static burst=20 nodelay;
        proxy_pass http://127.0.0.1:8000;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_read_timeout 300s;
        proxy_buffering off;
    }
}"""
    code, out, err = run(client, "which nginx || echo NO_NGINX", timeout=15)
    if "NO_NGINX" in out:
        print("安装 Nginx…")
        run(client, "apt-get update -qq && apt-get install -y -qq nginx", timeout=300)
    sftp = client.open_sftp()
    with sftp.open("/etc/nginx/sites-available/xpagent", "w") as f:
        f.write(conf)
    sftp.close()
    code, out, err = run(client, "ln -sf /etc/nginx/sites-available/xpagent /etc/nginx/sites-enabled/xpagent && rm -f /etc/nginx/sites-enabled/default && nginx -t && systemctl reload nginx", timeout=30)
    print(out or err)


def cmd_verify(client: paramiko.SSHClient) -> None:
    # 服务在 8080 高位端口（80/443 需备案，IP 直访用高位端口合法常规）
    for url in [f"http://{HOST}:8080/api/health", f"http://{HOST}:8080/"]:
        code, out, err = run(client, f"curl -s -o /dev/null -w '%{{http_code}} %{{size_download}}B %{{time_total}}s' --max-time 15 {url}", timeout=30)
        print(f"{url} -> {out or err}")


def main() -> int:
    if len(sys.argv) < 2 or sys.argv[1] not in ("probe", "upload", "setup", "build", "nginx", "verify"):
        print(__doc__)
        return 1
    client = connect()
    try:
        globals()[f"cmd_{sys.argv[1]}"](client)
    finally:
        client.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
