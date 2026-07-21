"""
实体抽取模块（规则优先，CPU 跑）

设计要点：
1. jieba 分词 + 自定义词典 + 正则模式匹配
2. 5 类实体：设备 / 工艺 / 故障 / 参数 / 标准
3. 从 KnowledgeItem.title + tags 提取，写入 Neo4j
4. 从 query 提取实体用于图谱检索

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
    ],
    ENTITY_PROCESS: [
        "工艺", "流程", "工序", "步骤", "方法", "操作", "加工", "装配", "焊接",
        "热处理", "表面处理", "喷涂", "检测", "包装", "清洗",
    ],
    ENTITY_FAILURE: [
        "故障", "异常", "错误", "报警", "失效", "损坏", "磨损", "泄漏", "卡死",
        "短路", "断路", "过载", "过热", "振动", "噪声",
    ],
    ENTITY_PARAM: [
        "参数", "温度", "压力", "流量", "速度", "电压", "电流", "功率", "频率",
        "转速", "扭矩", "湿度", "PH值", "浓度", "尺寸", "公差",
    ],
    ENTITY_STANDARD: [
        "标准", "规范", "规程", "要求", "准则", "GB", "ISO", "ASTM", "DIN",
        "国标", "行标", "企标",
    ],
}


@dataclass
class Entity:
    """实体"""
    name: str
    type: str


class EntityExtractor:
    """实体抽取器（jieba 分词 + 关键词模式）"""

    def __init__(self):
        self._jieba_available = False
        self._init_jieba()

    def _init_jieba(self):
        """初始化 jieba 分词"""
        try:
            import jieba
            # 加入自定义词典（实体类型关键词）
            for entity_type, keywords in ENTITY_PATTERNS.items():
                for kw in keywords:
                    jieba.add_word(kw)
            self._jieba_available = True
            logger.info("[entity_extractor] jieba 分词初始化完成")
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
                entities.append(Entity(name=token, type=entity_type))
                seen_names.add(token)

            if len(entities) >= max_entities:
                break

        return entities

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
        # 大写缩写（GB/ISO 等）直接匹配
        if re.match(r"^[A-Z]{2,5}$", token):
            return ENTITY_STANDARD
        return None


# 模块级单例
entity_extractor = EntityExtractor()
