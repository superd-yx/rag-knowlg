"""
问答对自动生成器 — LLM 优先 + 规则辅助 + 语义去重 + 多维打分

三阶段 QA 生成管线（v2 重构）：
- 阶段 A：LLM 主路径生成（few-shot prompt + 类型引导）
- 阶段 B：规则辅助补充（仅提取 LLM 可能遗漏的数值型 QA）
- 阶段 C：语义去重 + 多维质量打分（含 faithfulness 检查）
"""
import json
import re
import difflib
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
    """基于文档片段内容自动生成问答对（LLM 优先 + 规则辅助 + 语义去重 + 多维打分）"""

    def __init__(self):
        if _JIEBA_AVAILABLE:
            try:
                jieba.initialize()
                logger.info("jieba 词典预加载完成")
            except Exception as e:
                logger.warning(f"jieba 词典加载失败: {e}")

    def async_generate_qa_pairs(self, chunk: str, metadata: dict = None) -> List[Dict[str, Any]]:
        import asyncio
        return asyncio.run(self.generate_qa_pairs(chunk, metadata))

    async def generate_qa_pairs(self, chunk: str, metadata: dict = None) -> List[Dict[str, Any]]:
        return await self._generate(chunk, metadata or {})

    async def _generate(self, chunk: str, metadata: dict) -> List[Dict[str, Any]]:
        if not chunk or len(chunk.strip()) < 10:
            return []

        title = metadata.get("title", "")
        section = metadata.get("section", "")
        qa_pairs: List[Dict[str, Any]] = []

        # ===== 阶段 A（重构）：LLM 主路径生成 =====
        if settings.QA_LLM_FALLBACK_ENABLED and len(chunk) > 80:
            try:
                llm_pairs = await self._llm_generate_enhanced(chunk, title, section)
                qa_pairs.extend(llm_pairs)
            except Exception as e:
                logger.warning(f"QA LLM 主路径生成失败: {e}")

        # ===== 阶段 B（重构）：规则辅助补充（仅提取 LLM 可能遗漏的数值型 QA）=====
        if len(qa_pairs) < 4:
            sentences = self._split_sentences(chunk)
            for sent in sentences:
                words = list(pseg.cut(sent)) if _JIEBA_AVAILABLE else []
                qa_pairs.extend(self._extract_parameter_qa(sent, title, words))
                if len(qa_pairs) >= 6:
                    break

        # ===== 阶段 C（重构）：语义去重 + 多维打分 =====
        unique = self._semantic_dedup(qa_pairs, max_per_chunk=8)
        for qa in unique:
            qa["quality_score"] = self._score_enhanced(qa, chunk)

        return unique

    def _split_sentences(self, text: str) -> list:
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        parts = re.split(r'(?<=[。；！？\n])', text)
        return [p.strip() for p in parts if p.strip() and len(p.strip()) > 5]

    # ==================== 语义去重 ====================

    def _semantic_dedup(self, qa_pairs: List[Dict], max_per_chunk: int = 8) -> List[Dict]:
        """基于问题相似度的语义去重（替代 question[:30] 前缀匹配）"""
        if not qa_pairs:
            return []

        unique: List[Dict] = []
        for qa in qa_pairs:
            q = qa["question"]
            is_dup = False
            for existing in unique:
                if self._question_similarity(q, existing["question"]) > 0.85:
                    is_dup = True
                    break
            if not is_dup:
                unique.append(qa)
                if len(unique) >= max_per_chunk:
                    break
        return unique

    def _question_similarity(self, a: str, b: str) -> float:
        """轻量问题相似度（字符重叠率 + 编辑距离）"""
        return difflib.SequenceMatcher(None, a, b).ratio()

    # ==================== 规则 Extractor（仅保留数值型） ====================

    def _extract_parameter_qa(self, sent: str, title: str, words: list) -> List[Dict]:
        """提取数值/参数型问答（LLM 可能遗漏的精确数值型）"""
        results = []
        nums = re.findall(
            r'\d+\.?\d*\s*(?:mm|cm|m|kg|g|℃|°C|MPa|kPa|V|A|W|kW|Hz|r/min|rpm|%|±|度|倍|次|小时|分钟|秒|天|周|月|年)',
            sent,
        )
        if not nums or len(sent) < 15:
            return results

        param_context = title or "该文档"
        if "：" in sent or ":" in sent:
            param_name = sent.split("：")[0].split(":")[0].strip()[:20]
        else:
            param_name = sent[:20].strip()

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

    # ==================== LLM 增强生成（few-shot + 类型引导） ====================

    async def _llm_generate_enhanced(self, chunk_text: str, title: str, section: str) -> List[Dict]:
        """LLM 增强 QA 生成：few-shot 示例 + 类型引导 + 文档上下文"""
        try:
            from langchain_core.messages import HumanMessage
        except ImportError:
            return []

        from app.rag.llm_router import get_llm_for, TASK_QA_GENERATE
        from app.rag.llm_output import parse_json_llm_output
        llm = get_llm_for(TASK_QA_GENERATE)
        if llm is None:
            return []

        # 智能截断：保留头尾 + 高信息密度中段
        chunk_for_llm = self._smart_truncate(chunk_text, max_chars=1200)

        max_qa = settings.QA_LLM_FALLBACK_MAX_PER_CHUNK

        prompt = f"""你是制造业知识库的问答对生成助手。请基于以下文档片段生成 {max_qa}-{max_qa + 1} 个高质量问答对。

## 生成要求
1. **问题多样性**：必须包含以下类型各至少 1 个：
   - 事实型：什么是XXX / XXX的参数是多少
   - 步骤型：如何操作XXX / XXX的具体步骤
   - 原因型：为什么需要XXX / XXX的目的是什么
2. **答案要求**：基于文档内容，简洁完整，不能编造；答案需包含足够上下文，可独立理解
3. **问题自然**：避免模板化句式，使用自然疑问句，用词贴近制造业从业者
4. 如果文档片段内容不足，可以少生成，但至少保证质量

## 文档信息
- 标题：{title or "未标注"}
- 章节：{section or "未标注"}

## 文档片段
{chunk_for_llm}

## 输出示例
```json
[
  {{"question": "热处理工艺的淬火温度是多少度？", "answer": "根据文档，淬火温度为 850±10℃，保温时间不少于 30 分钟。", "qa_type": "factual"}},
  {{"question": "如何进行设备的日常维护？", "answer": "日常维护包括：1) 检查润滑系统油位；2) 确认各紧固件无松动；3) 清理过滤网。", "qa_type": "procedural"}},
  {{"question": "为什么需要定期更换液压油？", "answer": "定期更换液压油可以防止油液氧化变质导致系统堵塞和磨损，保证液压系统稳定运行。", "qa_type": "reasoning"}}
]
```

请直接输出 JSON 数组，不要包含其他文字："""

        try:
            response = await llm.ainvoke([HumanMessage(content=prompt)])
            parsed = parse_json_llm_output(response.content)
            return self._parse_llm_qa_response(parsed)
        except Exception as e:
            logger.warning(f"LLM QA 生成调用失败: {e}")
            return []

    def _smart_truncate(self, text: str, max_chars: int = 1200) -> str:
        """智能截断：保留头尾 + 信息密度最高的中间段"""
        if len(text) <= max_chars:
            return text

        head = text[:400]
        tail = text[-200:]
        middle = text[400:-200]
        if len(middle) > max_chars - 600:
            sentences = self._split_sentences(middle)
            scored = [(s, len(re.findall(r'\d+\.?\d*', s)) / max(len(s), 1)) for s in sentences]
            scored.sort(key=lambda x: x[1], reverse=True)
            middle = "\n".join([s for s, _ in scored[:5]])
        return f"{head}\n...\n{middle}\n...\n{tail}"

    def _parse_llm_qa_response(self, parsed: Any) -> List[Dict]:
        """解析 LLM 返回的 QA JSON"""
        if not isinstance(parsed, list):
            return []
        results = []
        for p in parsed:
            if isinstance(p, dict) and "question" in p and "answer" in p:
                q = str(p["question"]).strip()
                a = str(p["answer"]).strip()
                if q and a and len(q) > 5 and len(a) > 5:
                    qa_type = str(p.get("qa_type", "factual")).strip()
                    results.append({
                        "question": q,
                        "answer": a,
                        "qa_type": qa_type if qa_type in ("factual", "procedural", "reasoning") else "factual",
                        "source": "llm",
                    })
        return results[:settings.QA_LLM_FALLBACK_MAX_PER_CHUNK]

    # ==================== 增强打分（含 faithfulness 检查） ====================

    def _score_enhanced(self, qa: Dict, original_chunk: str) -> float:
        """多维质量评分：基础分 + 答案支撑度 + 问题质量 + 信息密度 + 来源加权"""
        source = qa.get("source", "rule")
        q = qa["question"]
        a = qa["answer"]
        score = 0.5  # 基础分

        # 1. 答案可溯源性（faithfulness）：答案中的数字是否在原文中出现
        numbers_in_answer = set(re.findall(r'\d+\.?\d*', a))
        numbers_in_chunk = set(re.findall(r'\d+\.?\d*', original_chunk))
        if numbers_in_answer:
            coverage = len(numbers_in_answer & numbers_in_chunk) / len(numbers_in_answer)
            score += coverage * 0.2  # 数值覆盖率，最高 0.2
        else:
            score += 0.05  # 无数值的答案给基础分

        # 2. 问题质量
        has_question_word = any(kw in q for kw in ["什么", "如何", "为什么", "哪些", "哪个", "多少", "怎样", "是否"])
        if has_question_word:
            score += 0.1
        if "?" in q or "？" in q:
            score += 0.05
        if 10 <= len(q) <= 50:
            score += 0.05

        # 3. 答案完整性
        if 30 <= len(a) <= 300:
            score += 0.1
        if len(a) > 100:
            score += 0.05

        # 4. 信息密度（数值/术语密度）
        term_density = len(re.findall(r'\d+\.?\d*[a-zA-Z%℃°]*', a)) / max(len(a), 1)
        if 0.02 < term_density < 0.15:
            score += 0.05

        # 5. 来源加权：LLM 生成的天然质量更高
        if source == "llm":
            score += 0.1

        # 6. 类型奖励
        type_bonus = {"procedural": 0.05, "reasoning": 0.05, "factual": 0.03}
        score += type_bonus.get(qa.get("qa_type"), 0)

        return min(score, 1.0)

    # ==================== P2: 跨 chunk 全局 QA 生成 ====================

    async def generate_global_qa(self, chunks: List[str], metadata: dict = None) -> List[Dict[str, Any]]:
        """[P2] 跨 chunk 全局 QA：基于文档级摘要生成宏观问答对

        取每个 chunk 首句拼接为文档摘要，LLM 生成 2-3 个全局性问答对，
        覆盖文档核心要点、主要安全注意事项等文档级知识。
        """
        if not chunks or len(chunks) < 2:
            return []

        meta = metadata or {}
        title = meta.get("title", "")

        # 构造文档摘要：每个 chunk 首句
        summary_parts = []
        for i, chunk in enumerate(chunks[:20]):  # 最多 20 个 chunk
            first_sent = re.split(r'[。；\n]', chunk)[0].strip()
            if first_sent and len(first_sent) > 10:
                summary_parts.append(f"[{i+1}] {first_sent[:200]}")
        if not summary_parts:
            return []

        doc_summary = "\n".join(summary_parts)

        try:
            from langchain_core.messages import HumanMessage
            from app.rag.llm_router import get_llm_for, TASK_QA_GENERATE
            from app.rag.llm_output import parse_json_llm_output

            llm = get_llm_for(TASK_QA_GENERATE)
            if llm is None:
                return []

            prompt = f"""你是制造业知识库的问答对生成助手。请基于以下文档摘要生成 2-3 个全局性问答对。

## 文档信息
- 标题：{title or "未标注"}

## 文档摘要（各章节要点）
{doc_summary}

## 生成要求
1. 问题应覆盖文档核心主题（如"本文档的核心要点是什么""主要安全注意事项有哪些"）
2. 答案需基于摘要内容，简洁完整，可独立理解
3. 不要生成已经出现在各章节细节中的问题

## 输出示例
```json
[
  {{"question": "本文档的核心要点是什么？", "answer": "本文档主要涵盖...", "qa_type": "factual"}},
  {{"question": "文档中提到的主要安全注意事项有哪些？", "answer": "主要安全注意事项包括：1)...", "qa_type": "reasoning"}}
]
```

请直接输出 JSON 数组，不要包含其他文字："""

            response = await llm.ainvoke([HumanMessage(content=prompt)])
            parsed = parse_json_llm_output(response.content)
            if isinstance(parsed, list):
                results = []
                for p in parsed:
                    if isinstance(p, dict) and "question" in p and "answer" in p:
                        results.append({
                            "question": str(p["question"]).strip(),
                            "answer": str(p["answer"]).strip(),
                            "qa_type": str(p.get("qa_type", "factual")).strip(),
                            "source": "llm_global",
                        })
                return results[:3]
            return []
        except Exception as e:
            logger.warning(f"全局 QA 生成失败: {e}")
            return []


qa_generator = QAGenerator()