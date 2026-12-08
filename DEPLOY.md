# 公开域名与免费云端部署指南

本项目后端基于 Python 标准库（零第三方依赖），已预置 `Dockerfile`、`render.yaml`、`Procfile` 和 `/healthz` 健康检查接口，可直接部署到以下免费云平台获取 **永久 HTTPS 公开域名**：

---

## 方案一：Hugging Face Spaces（免绑卡、永久免费、国内可直连访问体验较好）

1. 登录 [Hugging Face](https://huggingface.co/)，点击右上角 **New Space**。
2. 填写 Space 名称（例如 `board-debug-agent`），**Space SDK** 选择 **Docker** → **Blank**，点击 Create Space。
3. 将 `board-debug-agent-web` 目录内的所有文件上传到该 Space（网页端 `Files -> Add file -> Upload files` 或 `git push`）。
4. 在 Space 根目录的 `README.md` 顶部确保包含如下元数据（或新建 Space 时已自动生成，只需保留 `app_port: 7860`）：
   ```yaml
   ---
   title: Board Debug Agent
   sdk: docker
   app_port: 7860
   ---
   ```
5. 构建完成后即可获得公开 HTTPS 域名：
   - 展示页：`https://huggingface.co/spaces/<你的用户名>/board-debug-agent`
   - 独立域名：`https://<你的用户名>-board-debug-agent.hf.space`

---

## 方案二：Render（一键 Blueprint 或 Web Service，自动分配 `.onrender.com` 公开域名）

1. 将本目录的文件推送或上传到您的 GitHub 仓库（本机若未安装 `git`，可直接在 GitHub 网页仓库点击 **Add file -> Upload files** 将 `board-debug-agent-web` 内全部文件拖入上传）。
2. 登录 [Render](https://render.com/)：
   - **情况 A（文件在仓库根目录）**：点击 **New +** → **Blueprint**，选择仓库后 Render 会自动读取 [render.yaml](render.yaml) 完成构建。
   - **情况 B（文件放在子目录如 `web/`，例如直接合并进 `LeitingZ/board-debug-agent`）**：点击 **New +** → **Web Service**，关联仓库后填写：
     - **Root Directory**: `web`（您的子目录名）
     - **Runtime**: `Python 3`
     - **Build Command**: `python -m unittest discover -s tests -v`
     - **Start Command**: `python server.py --host 0.0.0.0 --port $PORT`
     - **Health Check Path**: `/healthz`
     - **Instance Type**: `Free`
3. 部署成功后，Render 会自动签发并分配公开 HTTPS 域名（如 `https://board-debug-agent-web.onrender.com`）。可在 Render 控制台 `Settings -> Custom Domains` 绑定自定义域名。

---

## 方案三：Zeabur / Railway（支持 GitHub 一键部署并分配 `.zeabur.app` / `.up.railway.app` 域名）

1. 将代码推送至 GitHub。
2. 在 [Zeabur](https://zeabur.com/) 或 [Railway](https://railway.app/) 中导入仓库（会自动识别 `Dockerfile` 或 `Procfile`）。
3. 在服务控制台的 **Networking / Domains** 中点击 **Generate Domain**，即可自动签发带 HTTPS 证书的公开域名。

---

## 附：独立顶级域名说明

- 若需自定义域名（如 `boarddebug.cn` / `boarddebug.com`），需由您本人在域名注册商（阿里云万网、腾讯云 DNSPod、Cloudflare Registrar 等）完成账号实名与购买；
- 购买后，只需在注册商 DNS 中添加一条 `CNAME` 记录指向上述平台分配的域名（如 `<your-app>.onrender.com` 或 `<user>-board-debug-agent.hf.space`），平台会自动签发免费 SSL 证书（HTTPS）。
