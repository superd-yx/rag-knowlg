"""
问答对自动生成器 — 基于文档内容结构分析 + jieba 句法分析 + 本地 LLM 兜底

三阶段 QA 生成管线：
- 阶段 A：jieba 词性标注增强的 7 个规则 extractor（主路径，快速、可控）
- 阶段 B：本地 Qwen2.5-1.5B 兜底生成（规则提取不足时补充，不走外部 API）
- 阶段 C：统一去重 + 多维度打分
"""
import json
import re
from typing import List, Dict, Any

from app.core.config import settings
from app.core.logging import logger

# jieba 分词 + 词性标注
try:
    import jieba
    import jieba.posseg as pseg
    _JIEBA_AVAILABLE = True
except ImportError:
    _JIEBA_AVAILABLE = False
    jieba = None
    pseg = None


class QAGenerator:
    """基于文档片段内容结构自动生成问答对（规则 + 句法分析 + LLM 兜底）"""

    def __init__(self):
        # 预加载 jieba 词典（约 0.5s，启动时完成避免首次请求慢）
        if _JIEBA_AVAILABLE:
            try:
                jieba.initialize()
                logger.info("jieba 词典预加载完成")
            except Exception as e:
                logger.warning(f"jieba 词典加载失败: {e}")

    def async_generate_qa_pairs(self, chunk: str, metadata: dict = None) -> List[Dict[str, Any]]:
        """同步入口，生成问答对"""
        import asyncio
        return asyncio.run(self.generate_qa_pairs(chunk, metadata))

    async def generate_qa_pairs(self, chunk: str, metadata: dict = None) -> List[Dict[str, Any]]:
        """异步入口，生成问答对"""
        return await self._generate(chunk, metadata or {})

    async def _generate(self, chunk: str, metadata: dict) -> List[Dict[str, Any]]:
        if not chunk or len(chunk.strip()) < 10:
            return []

        title = metadata.get("title", "")
        qa_pairs: List[Dict[str, Any]] = []

        # ===== 阶段 A：jieba 句法分析增强规则提取 =====
        sentences = self._split_sentences(chunk)
        for sent in sentences:
            # jieba 词性标注（若可用）
            words = list(pseg.cut(sent)) if _JIEBA_AVAILABLE else []

            qa_pairs.extend(self._extract_parameter_qa(sent, title, words))
            qa_pairs.extend(self._extract_definition_qa(sent, title, words))
            qa_pairs.extend(self._extract_procedural_qa(sent, title, words))
            qa_pairs.extend(self._extract_list_qa(sent, title, words))
            qa_pairs.extend(self._extract_causal_qa(sent, title, words))
            qa_pairs.extend(self._extract_comparison_qa(sent, title, words))
            qa_pairs.extend(self._extract_conditional_qa(sent, title, words))

        # ===== 阶段 B：本地 LLM 兜底生成 =====
        if (settings.QA_LLM_FALLBACK_ENABLED
                and len(chunk) > 200
                and len(qa_pairs) < settings.QA_LLM_FALLBACK_MIN_RULE_QA):
            try:
                llm_pairs = await self._llm_fallback_generate(chunk, qa_pairs, title)
                qa_pairs.extend(llm_pairs)
            except Exception as e:
                logger.warning(f"QA LLM 兜底生成失败: {e}")

        # ===== 阶段 C：统一去重 + 打分 =====
        unique = self._dedup(qa_pairs, max_per_chunk=8)
        for qa in unique:
            qa["quality_score"] = self._score(qa, chunk)

        return unique

    def _split_sentences(self, text: str) -> list:
        """将文本拆分为句子"""
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        parts = re.split(r'(?<=[。；！？\n])', text)
        return [p.strip() for p in parts if p.strip() and len(p.strip()) > 5]

    def _dedup(self, qa_pairs: List[Dict], max_per_chunk: int = 8) -> List[Dict]:
        """去重：以 question 前 30 字符为 key，限制每 chunk 最多 max_per_chunk 个"""
        seen = set()
        unique = []
        for qa in qa_pairs:
            key = qa["question"][:30]
            if key not in seen:
                seen.add(key)
                unique.append(qa)
                if len(unique) >= max_per_chunk:
                    break
        return unique

    # ==================== 7 个 Extractor ====================

    def _extract_parameter_qa(self, sent: str, title: str, words: list) -> List[Dict]:
        """提取数值/参数型问答（增强：允差/公差/精度/误差/偏差）"""
        results = []
        patterns = [
            r'([^\n，。；]{2,30})\s*(?:为|是|不超过|不低于|不超过|应保持|控制在?|允差|公差|精度|误差|偏差)\s*(\d+\.?\d*\s*[^\n，。；]*)',
            r'(\d+\.?\d*\s*[a-zA-Z%℃°]+)\s*(?:[是为]|范围|值|允差|公差)',
        ]

        nums = re.findall(
            r'\d+\.?\d*\s*(?:mm|cm|m|kg|g|℃|°C|MPa|kPa|V|A|W|kW|Hz|r/min|rpm|%|±|度|倍|次|小时|分钟|秒|天|周|月|年)',
            sent,
        )
        if nums and len(sent) > 15:
            param_context = title or "该文档"
            if "：" in sent or ":" in sent:
                param_name = sent.split("：")[0].split(":")[0].strip()[:20]
            else:
                param_name = sent[:20].strip()

            # jieba 增强：识别数词(m)+量词(q)组合，提取更准确的参数名
            if words:
                nq_terms = [w.word for w in words if w.flag in ('m', 'q', 'mq')]
                if nq_terms:
                    param_name = param_name or nq_terms[0]

            question = f"{param_context}中提到的{param_name}相关参数要求是什么？"
            results.append({
                "question": question,
                "answer": sent,
                "qa_type": "factual",
                "source": "rule",
            })
        return results

    def _extract_definition_qa(self, sent: str, title: str, words: list) -> List[Dict]:
        """提取定义型问答（增强：系/为/即/乃是）"""
        results = []
        match = re.search(r'(.{2,30})\s*(?:是指|是|定义为|叫做|称为|指的是|系|为|即|乃是)', sent)
        if match:
            term = match.group(1).strip()
            if 2 <= len(term) <= 20:
                # jieba 增强：识别名词(n)+动词(v)+名词(n)结构
                if words:
                    n_terms = [w.word for w in words if w.flag.startswith('n')]
                    if n_terms:
                        term = n_terms[0]

                question = f"什么是{term}？"
                results.append({
                    "question": question,
                    "answer": sent,
                    "qa_type": "factual",
                    "source": "rule",
                })
        return results

    def _extract_procedural_qa(self, sent: str, title: str, words: list) -> List[Dict]:
        """提取步骤/流程型问答（增强：第一步/第二步/步骤1/STEP 1）"""
        results = []
        step_keywords = [
            "步骤", "流程", "操作", "方法", "首先", "然后", "最后",
            "第一步", "第二步", "第三步", "第1步", "第2步", "第3步",
            "步骤1", "步骤2", "步骤3", "STEP 1", "STEP 2",
            "1.", "2.", "3.", "①", "②", "③",
        ]
        has_steps = any(kw in sent for kw in step_keywords)
        if has_steps and len(sent) > 15:
            context = title or "该操作"
            question = f"{context}的具体操作步骤是什么？"
            results.append({
                "question": question,
                "answer": sent,
                "qa_type": "procedural",
                "source": "rule",
            })
        return results

    def _extract_list_qa(self, sent: str, title: str, words: list) -> List[Dict]:
        """提取列表/要点型问答（增强：①②③④⑤/第一/第二/首先/其次/最后）"""
        results = []
        list_patterns = [
            r'^[-•*]\s+',
            r'^\d+[.、]\s+',
            r'^[①②③④⑤⑥]\s*',
            r'^(?:第一|第二|第三|首先|其次|最后)[，,]?\s*',
        ]
        is_list_item = any(re.match(p, sent) for p in list_patterns)
        if is_list_item and len(sent) > 10:
            context = title or "该文档"
            topic = self._guess_topic(sent, sent)
            question = f"{context}中的主要{topic}有哪些？"
            results.append({
                "question": question,
                "answer": sent,
                "qa_type": "factual",
                "source": "rule",
            })
        return results

    def _guess_topic(self, context: str, first_item: str) -> str:
        """猜测列表主题"""
        if any(kw in context for kw in ["维护", "保养"]):
            return "维护项目"
        if any(kw in context for kw in ["故障", "问题"]):
            return "常见故障"
        if any(kw in context for kw in ["安全", "注意"]):
            return "安全注意事项"
        if any(kw in context for kw in ["参数", "设置"]):
            return "关键参数"
        return "要点"

    def _extract_causal_qa(self, sent: str, title: str, words: list) -> List[Dict]:
        """提取原因/目的型问答（增强：以防/以免/从而/进而/因此/导致/致使）"""
        results = []
        causal_keywords = ["为了", "目的是", "原因是", "因为", "由于", "以防", "以免", "从而", "进而", "因此", "导致", "致使"]
        if any(kw in sent for kw in causal_keywords) and len(sent) > 15:
            match = re.search(
                r'(?:为了|目的是|原因是|因为|由于|以防|以免|从而|进而|因此|导致|致使)\s*(.{5,60})',
                sent,
            )
            if match:
                reason = match.group(1).strip()
                question = f"为什么需要{reason[:30]}？"
                results.append({
                    "question": question,
                    "answer": sent,
                    "qa_type": "reasoning",
                    "source": "rule",
                })
        return results

    def _extract_comparison_qa(self, sent: str, title: str, words: list) -> List[Dict]:
        """提取对比型问答（新增：相比/区别/差异/不同/优于/低于/高于）"""
        results = []
        comparison_keywords = ["相比", "区别", "差异", "不同", "优于", "低于", "高于", "区别于"]
        if any(kw in sent for kw in comparison_keywords) and len(sent) > 15:
            context = title or "该文档"
            question = f"{context}中提到的对比关系是什么？"
            results.append({
                "question": question,
                "answer": sent,
                "qa_type": "reasoning",
                "source": "rule",
            })
        return results

    def _extract_conditional_qa(self, sent: str, title: str, words: list) -> List[Dict]:
        """提取条件型问答（新增：如果/当/若/假设/一旦/在...情况下）"""
        results = []
        conditional_keywords = ["如果", "当", "若", "假设", "一旦", "情况下", "条件下"]
        if any(kw in sent for kw in conditional_keywords) and len(sent) > 15:
            match = re.search(
                r'(?:如果|当|若|假设|一旦|在.{2,20}情况[下]|在.{2,20}条件[下])\s*(.{5,60})',
                sent,
            )
            if match:
                condition = match.group(1).strip()
                context = title or "该文档"
                question = f"{context}中，什么情况下{condition[:30]}？"
                results.append({
                    "question": question,
                    "answer": sent,
                    "qa_type": "reasoning",
                    "source": "rule",
                })
        return results

    # ==================== LLM 兜底生成 ====================

    async def _llm_fallback_generate(self, chunk_text: str, existing_qa: list, title: str) -> List[Dict]:
        """本地 Qwen2.5-1.5B 兜底 QA 生成（仅在规则提取不足时触发）

        复用 LangChain ChatOpenAI 客户端（OpenAI 兼容协议），通过 LLM_BASE_URL 切换后端。
        不走外部 API，符合本地优先架构。
        """
        try:
            from langchain_openai import ChatOpenAI
            from langchain_core.messages import HumanMessage
        except ImportError:
            return []

        if not settings.LLM_API_KEY:
            return []

        base_url = settings.LLM_BASE_URL or "http://localhost:11434/v1"
        llm = ChatOpenAI(
            model=settings.LLM_MODEL,
            api_key=settings.LLM_API_KEY,
            base_url=base_url,
            temperature=0.3,
            max_tokens=512,
            timeout=30,
        )

        max_qa = settings.QA_LLM_FALLBACK_MAX_PER_CHUNK
        existing_summary = json.dumps(
            [{"q": p["question"][:30]} for p in existing_qa],
            ensure_ascii=False,
        )
        prompt = f"""基于以下文档片段，生成 {max_qa} 个问答对。要求：
1. 问题必须是完整的疑问句
2. 答案必须基于文档内容，不能编造
3. 输出 JSON 数组格式：[{{"question":"...","answer":"..."}}]

文档标题：{title or "未知"}
文档片段：
{chunk_text[:800]}

已生成的 QA（避免重复）：
{existing_summary}

请直接输出 JSON 数组，不要包含其他文字："""

        try:
            response = await llm.ainvoke([HumanMessage(content=prompt)])
            return self._parse_llm_qa_response(response.content)
        except Exception as e:
            logger.warning(f"LLM 兜底 QA 生成调用失败: {e}")
            return []

    def _parse_llm_qa_response(self, response_text: str) -> List[Dict]:
        """解析 LLM 返回的 QA JSON，容错处理"""
        if not response_text:
            return []
        # 尝试提取 JSON 数组（LLM 可能返回带 markdown 代码块的文本）
        text = response_text.strip()
        # 去除可能的 markdown 代码块标记
        if text.startswith("```"):
            lines = text.split("\n")
            text = "\n".join(lines[1:-1]) if lines[-1].strip() == "```" else "\n".join(lines[1:])

        try:
            pairs = json.loads(text)
            if not isinstance(pairs, list):
                return []
            results = []
            for p in pairs:
                if isinstance(p, dict) and "question" in p and "answer" in p:
                    q = str(p["question"]).strip()
                    a = str(p["answer"]).strip()
                    if q and a and len(q) > 5 and len(a) > 5:
                        results.append({
                            "question": q,
                            "answer": a,
                            "qa_type": "factual",
                            "source": "llm",
                        })
            return results[:settings.QA_LLM_FALLBACK_MAX_PER_CHUNK]
        except (json.JSONDecodeError, TypeError):
            return []

    # ==================== 打分 ====================

    def _score(self, qa: Dict, original_chunk: str) -> float:
        """多维度质量评分"""
        # LLM 生成的 QA 基础分略低（模型生成质量略低于规则精确提取）
        source = qa.get("source", "rule")
        score = 0.7 if source == "llm" else 0.6

        q = qa["question"]
        a = qa["answer"]

        # 答案完整性
        if len(a) > 50:
            score += 0.1
        if len(a) > 100:
            score += 0.05

        # 问题清晰度
        if "?" in q or "？" in q:
            score += 0.05

        # 问题长度适中
        if 10 <= len(q) <= 40:
            score += 0.05

        # 答案包含数值（具体数据）
        if re.search(r'\d+\.?\d*', a):
            score += 0.05

        # 问题含疑问代词（新增维度）
        if any(kw in q for kw in ["什么", "如何", "为什么", "哪些", "哪个", "多少", "怎样"]):
            score += 0.05

        # 答案含枚举（新增维度）
        if re.search(r'[①②③④⑤]|^\d+[.、]', a, re.MULTILINE):
            score += 0.05

        # 类型奖励
        if qa.get("qa_type") == "procedural":
            score += 0.05
        elif qa.get("qa_type") == "reasoning":
            score += 0.03

        return min(score, 1.0)


qa_generator = QAGenerator()
