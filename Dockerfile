# syntax=docker/dockerfile:1
# ===========================================================================
# Trae2API-Hub —— Trae 双区（国内版 CN / 国际版 INTL）OpenAI 兼容网关
#
# 零 pip 依赖：协议、SSE 解析、SOCKS5 隧道、AES 凭证解密全部为 Python 标准库实现。
# 镜像内也带自检脚本，便于容器内排障：
#   docker run --rm trae2api-hub:latest python tests/_test_trae.py
#   docker run --rm trae2api-hub:latest python _diag_gateway.py --help
# ===========================================================================
FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    HOST=0.0.0.0 \
    PORT=8791 \
    API_KEY= \
    TZ=Asia/Shanghai

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates tzdata \
    && rm -rf /var/lib/apt/lists/* \
    && ln -snf /usr/share/zoneinfo/${TZ} /etc/localtime \
    && echo "${TZ}" > /etc/timezone

# 整目录拷贝（.dockerignore 已排除 .git / tests / accounts / usage / docs 等）
COPY . /app/

# 补执行位 + 非 root 运行（与 raccoon2api-hub / workbuddy2api-hub 同一加固基线）
RUN chmod +x /app/*.sh 2>/dev/null || true \
    && mkdir -p /app/accounts /app/usage \
    && useradd --uid 10001 --create-home --shell /usr/sbin/nologin trae \
    && chown -R 10001:10001 /app

# 发布面自检：关键模块 / 面板静态资源 / 目录快照缺失时构建阶段直接失败
RUN python -c "import os,sys; req=['trae2api.py','trae_client.py','trae_accounts.py','trae_account_types.py','trae_settings.py','trae_catalog.py','trae_oauth.py','trae_qoder.py','trae_socks5.py','trae_loopguard.py','trae_alerts.py','trae_live.py','trae_pacing.py','trae_continue.py','trae_automodel.py','trae_checkin_plan.py','panel.html','panel.css','panel.js','panel-charts.js','i18n/en.json','pricing/trae_pricing.json','trae_catalog_cn.json','trae_catalog_intl.json']; miss=[p for p in req if not os.path.isfile(os.path.join('/app',p))]; print('[packaging] missing: %s' % miss if miss else '[packaging] assets ok'); sys.exit(1 if miss else 0)"

# 凭证与用量必须挂卷，否则重建容器就丢账号、丢流水
VOLUME ["/app/accounts", "/app/usage"]

EXPOSE 8791
USER 10001:10001

# 健康探针：/ping 永远 200、不查账号池、不需要 Key；URL 跟随 PORT
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import os,urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/ping' % os.environ.get('PORT','8791'), timeout=3)" || exit 1

# --lan：监听全部网卡并强制生成随机 API Key（首启写入 /app/accounts/settings.json
# 并打印在日志）。显式 -e API_KEY=... 时以环境变量为准。
CMD ["python", "trae2api.py", "--lan"]
