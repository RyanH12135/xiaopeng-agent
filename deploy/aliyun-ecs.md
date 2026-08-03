# 阿里云 ECS 部署手册

## 1. 购买 ECS

- 地域：就近（cn-shanghai / cn-hangzhou）
- 实例：2vCPU / 4GB 起（ecs.t6-c1m2.large 或更小都够）
- 系统：Ubuntu 22.04 / Alibaba Cloud Linux 3
- 带宽：按流量计费，峰值 100Mbps 起
- 安全组放行：22（SSH）、80（HTTP）、8000（可选直连调试）

## 2. 部署

```bash
# SSH 登录
ssh root@<ECS公网IP>

# 安装 Docker
curl -fsSL https://get.docker.com | sh
systemctl enable --now docker

# 拉取代码（若 GitHub 访问慢，可先本地 zip 上传）
git clone https://github.com/RyanH12135/xiaopeng-agent.git /opt/xiaopeng-agent
cd /opt/xiaopeng-agent

# 配置环境变量
echo "DEEPSEEK_API_KEY=sk-xxx" >> .env
echo "DEEPSEEK_BASE_URL=https://api.deepseek.com" >> .env

# 启动
docker compose up -d --build

# 验证
curl http://localhost:8000/api/health
# {"status":"healthy","llm_configured":true,...}
```

## 3. Nginx 反向代理（可选，80 端口直出）

```bash
apt install nginx -y
cat > /etc/nginx/sites-available/xpagent <<'EOF'
server {
    listen 80;
    server_name _;

    client_max_body_size 10m;

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_read_timeout 300s;
        # WebSocket 与流式响应
        proxy_buffering off;
    }
}
EOF
ln -s /etc/nginx/sites-available/xpagent /etc/nginx/sites-enabled/
nginx -t && systemctl reload nginx
```

## 4. 验证

- 打开 `http://<ECS公网IP>/` → 座舱界面
- 点击 8 个场景按钮逐一体验
- 无 Key 时自动降级规则规划器，演示不会中断
