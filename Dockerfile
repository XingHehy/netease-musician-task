# 多阶段构建：浏览器下载放在独立阶段，只有 requirements 或基础镜像变更时才重下；改代码只影响最后一层

# ---------- 阶段 1：仅下载 Chromium，便于 Docker 层缓存 ----------
# 只有 requirements.txt / 基础镜像变化时此阶段才重建，改业务代码不会触发重下浏览器
FROM python:3.12-slim AS playwright-browser
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir \
    --default-timeout=100 \
    --retries=5 \
    --index-url https://mirrors.aliyun.com/pypi/simple/ \
    --extra-index-url https://pypi.org/simple \
    --trusted-host mirrors.aliyun.com \
    -r requirements.txt
ENV PLAYWRIGHT_DOWNLOAD_HOST=https://npmmirror.com/mirrors/playwright/
RUN python -m playwright install chromium-headless-shell

# ---------- 阶段 2：最终运行镜像 ----------
FROM python:3.12-slim

WORKDIR /app

# 系统依赖（apt 源 + Node.js，Playwright 需要）
RUN set -eux; \
    . /etc/os-release; \
    codename="${VERSION_CODENAME:-stable}"; \
    echo "deb http://mirrors.aliyun.com/debian ${codename} main contrib non-free non-free-firmware" > /etc/apt/sources.list; \
    echo "deb http://mirrors.aliyun.com/debian ${codename}-updates main contrib non-free non-free-firmware" >> /etc/apt/sources.list; \
    echo "deb http://mirrors.aliyun.com/debian-security ${codename}-security main contrib non-free non-free-firmware" >> /etc/apt/sources.list; \
    apt-get update; \
    apt-get install -y --no-install-recommends nodejs; \
    rm -rf /var/lib/apt/lists/*

COPY requirements.txt ./
RUN pip install --no-cache-dir \
    --default-timeout=100 \
    --retries=5 \
    --index-url https://mirrors.aliyun.com/pypi/simple/ \
    --extra-index-url https://pypi.org/simple \
    --trusted-host mirrors.aliyun.com \
    -r requirements.txt

# 只装 Chromium 的系统依赖；浏览器二进制从上一阶段拷贝，不重复下载
# 浏览器放共享路径而非 /root/.cache，这样非 root 用户也能读
ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
RUN python -m playwright install-deps chromium
COPY --from=playwright-browser /root/.cache/ms-playwright /ms-playwright

# 项目代码（改代码只影响本层及之后，前面的浏览器层继续用缓存）
# .dockerignore 已排除 app/data、.env 等本地数据与凭据，不会打进镜像
COPY . /app

# 非 root 运行：数据目录归 app 用户。注意 bind mount 的宿主机目录若此前
# 由 root 写入过，需先 chown 给 10001（或给目录放宽写权限），见 README。
RUN groupadd --gid 10001 app \
    && useradd --uid 10001 --gid app --home-dir /app --no-create-home app \
    && mkdir -p /app/app/data/profiles /app/app/data/log /app/app/data/debug \
    && chown -R app:app /app /ms-playwright
USER app

# Web 服务：FastAPI + Uvicorn；容器内默认无头
ENV PLAYWRIGHT_HEADLESS=1 APP_HOST=0.0.0.0 APP_PORT=8000
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import os,urllib.request; urllib.request.urlopen(f\"http://127.0.0.1:{os.getenv('APP_PORT','8000')}/healthz\", timeout=3)"
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
