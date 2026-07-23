#!/bin/sh
# Alertmanager entrypoint：将 alertmanager.yml 模板中的
# ${SMTP_SMARTHOST} / ${SMTP_FROM} / ${SMTP_AUTH_USERNAME} / ${SMTP_AUTH_PASSWORD}
# / ${ALERT_EMAIL_TO} 替换为实际环境变量值，再启动 alertmanager。
#
# 使用 awk 替代 envsubst（alpine 镜像默认不带 envsubst/gettext）
#
# 部署示例：
#   docker run -e SMTP_SMARTHOST=smtp.qq.com:587 \
#              -e SMTP_FROM=alert@xxx.com \
#              -e SMTP_AUTH_USERNAME=alert@xxx.com \
#              -e SMTP_AUTH_PASSWORD=xxx \
#              -e ALERT_EMAIL_TO=ops@xxx.com \
#              ...
set -e

TEMPLATE_FILE="/etc/alertmanager/alertmanager.tmpl.yml"
OUTPUT_FILE="/etc/alertmanager/alertmanager.yml"

if [ -f "$TEMPLATE_FILE" ]; then
    awk '
    {
        gsub(/\$\{SMTP_SMARTHOST\}/, ENVIRON["SMTP_SMARTHOST"]);
        gsub(/\$\{SMTP_FROM\}/, ENVIRON["SMTP_FROM"]);
        gsub(/\$\{SMTP_AUTH_USERNAME\}/, ENVIRON["SMTP_AUTH_USERNAME"]);
        gsub(/\$\{SMTP_AUTH_PASSWORD\}/, ENVIRON["SMTP_AUTH_PASSWORD"]);
        gsub(/\$\{ALERT_EMAIL_TO\}/, ENVIRON["ALERT_EMAIL_TO"]);
        print;
    }' "$TEMPLATE_FILE" > "$OUTPUT_FILE"
    echo "[alertmanager-entrypoint] 配置已从模板生成: $OUTPUT_FILE"
else
    echo "[alertmanager-entrypoint] 警告：模板文件 $TEMPLATE_FILE 不存在，直接使用 $OUTPUT_FILE"
fi

exec alertmanager \
    --config.file="$OUTPUT_FILE" \
    --storage.path=/alertmanager \
    "$@"
