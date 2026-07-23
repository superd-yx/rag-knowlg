# Nginx 反向代理镜像 - 企业生产部署
# 基于 nginx:1.27-alpine，覆盖默认配置
FROM nginx:1.27-alpine

# 覆盖默认 nginx.conf（镜像内 /etc/nginx/mime.types 已存在）
COPY nginx.conf /etc/nginx/nginx.conf

EXPOSE 80

CMD ["nginx", "-g", "daemon off;"]
