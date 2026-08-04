"""
实体抽取模块（规则优先 + 同义词词典 + 缩写映射，CPU 跑）

设计要点：
1. jieba 分词 + 自定义词典 + 正则模式匹配 + 同义词扩展
2. 5 类实体：设备 / 工艺 / 故障 / 参数 / 标准
3. 从 KnowledgeItem.title + tags 提取，写入 Neo4j
4. 从 query 提取实体用于图谱检索
5. 同义词词典：支持专业术语变体和缩写查询

符合 memory 硬约束：意图分类器/实体抽取在 CPU 上跑。
"""
import re
from typing import List, Dict, Optional
from dataclasses import dataclass

from app.core.logging import logger


# 实体类型
ENTITY_DEVICE = "device"        # 设备
ENTITY_PROCESS = "process"      # 工艺
ENTITY_FAILURE = "failure"      # 故障
ENTITY_PARAM = "param"          # 参数
ENTITY_STANDARD = "standard"    # 标准


# 实体类型关键词模式（按优先级匹配）
ENTITY_PATTERNS: Dict[str, List[str]] = {
    ENTITY_DEVICE: [
        "设备", "机器", "装置", "系统", "容器", "泵", "阀", "电机", "传感器", "控制器",
        "机床", "机器人", "传送带", "锅炉", "反应釜", "管道", "电源", "开关",
        "数控", "CNC", "液压", "气缸", "齿轮", "轴承", "联轴器", "减速机", "变频器",
        "压缩机", "换热器", "冷凝器", "蒸发器", "干燥机", "注塑机", "冲压机", "铣床", "车床",
        "贴片机", "回流焊炉", "波峰焊机", "AOI检测机", "SPI检测机",
    ],
    ENTITY_PROCESS: [
        "工艺", "流程", "工序", "步骤", "方法", "操作", "加工", "装配", "焊接",
        "热处理", "表面处理", "喷涂", "检测", "包装", "清洗", "调试", "校准",
        "淬火", "回火", "退火", "正火", "渗碳", "氮化", "电镀", "阳极氧化",
    ],
    ENTITY_FAILURE: [
        "故障", "异常", "错误", "报警", "失效", "损坏", "磨损", "泄漏", "卡死",
        "短路", "断路", "过载", "过热", "振动", "噪声", "腐蚀", "老化", "裂纹",
        "变形", "断裂", "松动", "堵塞", "偏移", "跑偏",
    ],
    ENTITY_PARAM: [
        "参数", "温度", "压力", "流量", "速度", "电压", "电流", "功率", "频率",
        "转速", "扭矩", "湿度", "PH值", "浓度", "尺寸", "公差", "硬度", "强度",
        "精度", "粗糙度", "间隙", "电阻", "电容", "电感",
    ],
    ENTITY_STANDARD: [
        "标准", "规范", "规程", "要求", "准则", "GB", "ISO", "ASTM", "DIN",
        "国标", "行标", "企标", "JIS", "ANSI", "API", "EN", "IEC",
    ],
}


# 同义词/缩写映射表（支持查询扩展）
ENTITY_SYNONYMS: Dict[str, str] = {
    # 设备缩写
    "CNC": "数控加工中心",
    "CNC加工中心": "数控加工中心",
    "数控机床": "数控加工中心",
    "PLC": "可编程逻辑控制器",
    "可编程控制器": "可编程逻辑控制器",
    "ERP": "企业资源计划",
    "企业资源规划": "企业资源计划",
    "MES": "制造执行系统",
    "HMI": "人机界面",
    "SCADA": "数据采集与监控系统",
    "DCS": "分布式控制系统",
    "AGV": "自动导引车",
    # 工艺缩写
    "SMT": "表面贴装技术",
    "THT": "通孔插装技术",
    "SPC": "统计过程控制",
    "FMEA": "失效模式与影响分析",
    "TPM": "全员生产维护",
    "5S": "5S现场管理",
    "6σ": "六西格玛",
    # 标准缩写
    "ISO9001": "ISO 9001质量管理体系",
    "ISO14001": "ISO 14001环境管理体系",
    "OHSAS18001": "OHSAS 18001职业健康安全管理体系",
    "IATF16949": "IATF 16949汽车行业质量管理体系",
    # 常见术语变体
    "定期保养": "定期维护",
    "预防性维护": "定期维护",
    "备品备件": "备件",
    "易损件": "备件",
    "润滑": "润滑系统",
    "冷却液": "切削液",
    "切削油": "切削液",
    "工装夹具": "夹具",
    "量具": "测量工具",
    "检具": "检测工具",
}


@dataclass
class Entity:
    """实体"""
    name: str
    type: str
    synonyms: List[str] = None  # 同义词列表

    def __post_init__(self):
        if self.synonyms is None:
            self.synonyms = []


class EntityExtractor:
    """实体抽取器（jieba 分词 + 关键词模式 + 同义词扩展）"""

    def __init__(self):
        self._jieba_available = False
        self._init_jieba()

    def _init_jieba(self):
        """初始化 jieba 分词"""
        try:
            import jieba
            # 加入自定义词典（实体类型关键词 + 同义词）
            for entity_type, keywords in ENTITY_PATTERNS.items():
                for kw in keywords:
                    jieba.add_word(kw)
            # 添加同义词到词典
            for abbr, full in ENTITY_SYNONYMS.items():
                jieba.add_word(abbr)
                jieba.add_word(full)
            self._jieba_available = True
            logger.info("[entity_extractor] jieba 分词初始化完成（含同义词词典）")
        except ImportError:
            logger.warning("[entity_extractor] jieba 未安装，降级为简单分词")
            self._jieba_available = False
        except Exception as e:
            logger.warning(f"[entity_extractor] jieba 初始化失败: {e}")
            self._jieba_available = False

    def extract(self, text: str, max_entities: int = 10) -> List[Entity]:
        """从文本抽取实体

        Args:
            text: 输入文本（标题/tags/query 等）
            max_entities: 最多返回实体数

        Returns:
            List[Entity]，去重后按出现顺序排序
        """
        if not text or not text.strip():
            return []

        # 1. 分词
        tokens = self._tokenize(text)

        # 2. 关键词模式匹配实体类型
        entities: List[Entity] = []
        seen_names = set()

        for token in tokens:
            token = token.strip()
            if not token or len(token) < 2:
                continue
            if token in seen_names:
                continue

            entity_type = self._match_entity_type(token)
            if entity_type:
                # 获取同义词
                synonyms = self._get_synonyms(token)
                entities.append(Entity(name=token, type=entity_type, synonyms=synonyms))
                seen_names.add(token)

            if len(entities) >= max_entities:
                break

        return entities

    def expand_query(self, query: str) -> List[str]:
        """查询扩展：将缩写/别名扩展为同义词，返回扩展后的查询变体"""
        if not query:
            return [query]

        expanded = [query]
        for abbr, full in ENTITY_SYNONYMS.items():
            if abbr in query and full not in query:
                expanded.append(query.replace(abbr, full))
            elif full in query and abbr not in query:
                expanded.append(query.replace(full, abbr))
        return expanded

    def extract_from_item(self, title: str, tags: Optional[List[str]] = None) -> List[Entity]:
        """从 KnowledgeItem 抽取实体（title + tags 合并）"""
        combined = title or ""
        if tags:
            combined += " " + " ".join(tags)
        return self.extract(combined)

    def _tokenize(self, text: str) -> List[str]:
        """分词"""
        if self._jieba_available:
            try:
                import jieba
                return list(jieba.cut(text))
            except Exception:
                pass
        # 降级：简单按空格和标点分词
        return re.split(r"[\s,，。、；;:：!！?？]+", text)

    def _match_entity_type(self, token: str) -> Optional[str]:
        """匹配实体的类型"""
        for entity_type, keywords in ENTITY_PATTERNS.items():
            for kw in keywords:
                if kw in token:
                    return entity_type
        # 大写缩写（GB/ISO/PLC 等）直接匹配
        if re.match(r"^[A-Z]{2,5}$", token):
            return ENTITY_STANDARD
        return None

    def _get_synonyms(self, token: str) -> List[str]:
        """获取实体的同义词列表"""
        synonyms = []
        # 直接匹配
        if token in ENTITY_SYNONYMS:
            synonyms.append(ENTITY_SYNONYMS[token])
        # 反向匹配（如果 token 是某个同义词的目标值）
        for abbr, full in ENTITY_SYNONYMS.items():
            if full == token and abbr not in synonyms:
                synonyms.append(abbr)
        return synonyms

    # ==================== P2: 知识图谱关系抽取 ====================

    async def extract_relations(
        self, content: str, title: str = "", kb_id: str = ""
    ) -> List[Dict[str, str]]:
        """[P2] LLM 三元组抽取：从文档内容提取 (subject, predicate, object) 写入 Neo4j

        支持"设备A的故障原因"等关系查询，增强知识图谱检索能力。
        """
        if not content or len(content.strip()) < 50:
            return []

        try:
            from langchain_core.messages import HumanMessage
            from app.rag.llm_router import get_llm_for, TASK_QA_GENERATE
            from app.rag.llm_output import parse_json_llm_output

            llm = get_llm_for(TASK_QA_GENERATE)
            if llm is None:
                return []

            # 截断过长内容
            snippet = content[:1500]

            prompt = f"""从以下制造业文档片段中提取实体关系三元组。

## 文档信息
- 标题：{title or "未标注"}

## 文档片段
{snippet}

## 抽取要求
1. 提取 (主体, 关系, 客体) 三元组，如：
   - 设备与参数的关系：("CNC加工中心", "主轴转速", "8000 r/min")
   - 设备与故障的关系：("液压系统", "常见故障", "油温过高")
   - 工艺与参数的关系：("淬火工艺", "温度要求", "850±10℃")
   - 标准与设备的关系：("ISO9001", "适用于", "数控加工中心")
2. 仅提取明确的、有依据的关系，不要编造
3. 最多提取 5 个三元组

## 输出格式
```json
[
  {{"subject": "实体A", "predicate": "关系", "object": "实体B"}},
  {{"subject": "实体C", "predicate": "关系", "object": "实体D"}}
]
```

请直接输出 JSON 数组，不要包含其他文字："""

            response = await llm.ainvoke([HumanMessage(content=prompt)])
            parsed = parse_json_llm_output(response.content)
            if isinstance(parsed, list):
                triples = []
                for t in parsed:
                    if isinstance(t, dict) and all(k in t for k in ("subject", "predicate", "object")):
                        triples.append({
                            "subject": str(t["subject"]).strip(),
                            "predicate": str(t["predicate"]).strip(),
                            "object": str(t["object"]).strip(),
                        })
                return triples[:5]
            return []
        except Exception as e:
            logger.warning(f"知识图谱关系抽取失败: {e}")
            return []

    async def write_relations_to_neo4j(
        self, triples: List[Dict[str, str]], kb_id: str = ""
    ) -> int:
        """[P2] 将三元组写入 Neo4j 知识图谱

        创建节点和关系，支持后续图检索查询。
        """
        if not triples:
            return 0

        try:
            from app.core.config import settings
            from neo4j import GraphDatabase

            uri = settings.NEO4J_URI
            user = settings.NEO4J_USER
            password = settings.NEO4J_PASSWORD

            if not uri:
                logger.warning("[P2] Neo4j 未配置，跳过关系写入")
                return 0

            driver = GraphDatabase.driver(uri, auth=(user, password))
            written = 0

            def _write_tx(tx, s, p, o):
                # 创建或合并节点和关系
                tx.run(
                    """
                    MERGE (s:Entity {name: $subject})
                    MERGE (o:Entity {name: $object})
                    MERGE (s)-[r:RELATES_TO {predicate: $predicate}]->(o)
                    SET r.kb_id = $kb_id, r.updated_at = datetime()
                    """,
                    subject=s, predicate=p, object=o, kb_id=kb_id,
                )

            with driver.session() as session:
                for triple in triples:
                    try:
                        session.execute_write(
                            _write_tx,
                            triple["subject"],
                            triple["predicate"],
                            triple["object"],
                        )
                        written += 1
                    except Exception as e:
                        logger.warning(f"[P2] 写入 Neo4j 关系失败: {triple}, {e}")

            driver.close()
            if written > 0:
                logger.info(f"[P2] 知识图谱关系写入成功: {written} 条三元组")
            return written
        except ImportError:
            logger.warning("[P2] neo4j 驱动未安装，跳过关系写入")
            return 0
        except Exception as e:
            logger.warning(f"[P2] 写入 Neo4j 失败: {e}")
            return 0


# 模块级单例
entity_extractor = EntityExtractor()
