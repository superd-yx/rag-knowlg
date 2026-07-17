# Elasticsearch 8.12.0 with analysis-ik 插件（中文分词）
# 镜像源使用 infinilabs 官方 release（medcl/elasticsearch-analysis-ik 已迁移至 infinilabs）
FROM elasticsearch:8.12.0

# 安装 IK 分词器插件（版本必须与 ES 版本一致）
RUN bin/elasticsearch-plugin install --batch \
    "https://release.infinilabs.com/analysis-ik/stable/elasticsearch-analysis-ik-8.12.0.zip"
