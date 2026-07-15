"""
问答对自动生成器
"""
from typing import List, Dict, Any
from app.core.logging import logger


class QAGenerator:
    """基于文档片段自动生成问答对"""

    async def generate_qa_pairs(self, chunk: str, metadata: dict = None) -> List[Dict[str, Any]]:
        """生成问答对"""
        qa_pairs = []

        # 事实型问答
        factual = await self._generate_factual_qa(chunk)
        qa_pairs.extend(factual)

        # 推理性问答
        reasoning = await self._generate_reasoning_qa(chunk)
        qa_pairs.extend(reasoning)

        # 程序性问答
        procedural = await self._generate_procedural_qa(chunk)
        qa_pairs.extend(procedural)

        # 评分
        scored = await self._score_qa_pairs(qa_pairs, chunk)
        return scored

    async def _generate_factual_qa(self, chunk: str) -> List[Dict[str, Any]]:
        """生成事实型问答（基于关键信息提取）"""
        pairs = []
        sentences = chunk.replace("。", "。\n").replace("；", "；\n").split("\n")

        for sentence in sentences[:3]:
            sentence = sentence.strip()
            if len(sentence) > 20:
                pairs.append({
                    "question": f"文档中提到：{sentence[:50]}...，具体内容是什么？",
                    "answer": sentence,
                    "qa_type": "factual",
                })
        return pairs

    async def _generate_reasoning_qa(self, chunk: str) -> List[Dict[str, Any]]:
        """生成推理性问答"""
        if len(chunk) > 200:
            return [{
                "question": f"根据以下内容，请分析其中的关键要点：{chunk[:80]}...",
                "answer": f"基于文档内容分析：{chunk[:300]}",
                "qa_type": "reasoning",
            }]
        return []

    async def _generate_procedural_qa(self, chunk: str) -> List[Dict[str, Any]]:
        """生成程序性问答"""
        if any(kw in chunk for kw in ["步骤", "流程", "操作", "方法", "首先", "然后"]):
            return [{
                "question": f"请描述以下内容的操作流程：{chunk[:80]}...",
                "answer": f"操作流程如下：\n{chunk[:300]}",
                "qa_type": "procedural",
            }]
        return []

    async def _score_qa_pairs(self, pairs: List[Dict], original_chunk: str) -> List[Dict[str, Any]]:
        """质量评分"""
        scored = []
        for pair in pairs:
            score = 0.7  # 基础分
            if len(pair["answer"]) > 50:
                score += 0.1
            if len(pair["question"]) > 10:
                score += 0.1
            scored.append({**pair, "quality_score": min(score, 1.0)})
        return scored


qa_generator = QAGenerator()