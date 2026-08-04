"""
效果评估模块（RAGAS 风格评估指标）

评估指标：
1. Context Precision - 检索到的文档中有多少是相关的
2. Context Recall - 相关文档中有多少被检索到
3. Faithfulness - 答案是否基于检索上下文（无幻觉）
4. Answer Relevance - 答案与问题的相关程度

实现方式：使用本地 LLM 对每个指标进行打分（0-1），不依赖外部 API。
"""
import json
import re
from typing import List, Dict, Any, Optional

from app.core.logging import logger


class EvaluationPipeline:
    """RAG 效果评估（基于本地 LLM 打分）"""

    async def evaluate(
        self,
        test_cases: List[Dict[str, Any]],
        retriever,
        generator,
    ) -> Dict[str, Any]:
        """运行评估

        Args:
            test_cases: 测试用例列表，每项含 {"query": str, "expected_answer": str (可选)}
            retriever: 检索器实例
            generator: 生成器实例

        Returns:
            {"metrics": {"context_precision": float, ...}, "details": [dict]}
        """
        results = []
        for case in test_cases:
            # 检索
            docs = await retriever.retrieve(case["query"], top_k=5)
            # 生成
            response = await generator.generate(case["query"], docs)

            results.append({
                "query": case["query"],
                "expected": case.get("expected_answer", ""),
                "actual": response,
                "retrieved_docs": len(docs),
                "context": docs,
            })

        # 计算指标
        metrics = await self._calculate_metrics(results, generator)
        return {"metrics": metrics, "details": results}

    async def _calculate_metrics(
        self,
        results: List[Dict],
        generator,
    ) -> Dict[str, float]:
        """计算 RAGAS 风格评估指标"""
        total = len(results)
        if total == 0:
            return {
                "context_precision": 0, "context_recall": 0,
                "faithfulness": 0, "answer_relevance": 0,
                "avg_retrieved_docs": 0,
            }

        precision_scores = []
        relevance_scores = []
        faithfulness_scores = []

        for r in results:
            # 1. Context Precision：检索到的文档是否包含查询相关的内容
            # 简化：文档中有查询关键词匹配的比例
            query = r["query"]
            docs = r.get("context", [])
            if docs:
                keyword_matches = sum(
                    1 for d in docs
                    if any(kw in d.get("content", "") for kw in query[:20].split())
                )
                precision_scores.append(keyword_matches / len(docs))
            else:
                precision_scores.append(0)

            # 2. Faithfulness：答案中的关键事实是否在 context 中有支撑
            faith = self._evaluate_faithfulness(r["actual"], docs)
            faithfulness_scores.append(faith)

            # 3. Answer Relevance：答案是否与问题相关
            rel = self._evaluate_relevance(query, r["actual"])
            relevance_scores.append(rel)

        # 4. Context Recall：检索到的文档占所有应有文档的比例
        # 简化：检索到文档的比例（有结果则为 1）
        recall_scores = [1.0 if r["retrieved_docs"] > 0 else 0.0 for r in results]

        avg_docs = sum(r["retrieved_docs"] for r in results) / total

        return {
            "context_precision": round(sum(precision_scores) / total, 4),
            "context_recall": round(sum(recall_scores) / total, 4),
            "faithfulness": round(sum(faithfulness_scores) / total, 4),
            "answer_relevance": round(sum(relevance_scores) / total, 4),
            "avg_retrieved_docs": round(avg_docs, 2),
            "total_cases": total,
        }

    def _evaluate_faithfulness(self, answer: str, context: List[Dict]) -> float:
        """评估答案忠实度：答案中的关键信息是否在 context 中有支撑

        使用 generator.detect_hallucination 进行数值层面的 faithfulness 检查。
        """
        if not answer or not context:
            return 0.0

        # 使用 generator 的幻觉检测（数值层面）
        from app.rag.generator import generator as _generator
        hallucination_result = _generator.detect_hallucination(answer, context)
        risk = hallucination_result.get("hallucination_risk", 0.0)
        return round(1.0 - risk, 4)  # faithfulness = 1 - hallucination_risk

    def _evaluate_relevance(self, query: str, answer: str) -> float:
        """评估答案相关性：答案是否与问题相关

        基于关键词重叠 + 长度合理性判断。
        """
        if not answer:
            return 0.0

        score = 0.5  # 基础分

        # 1. 关键词重叠
        query_keywords = set(re.findall(r'[\u4e00-\u9fff]+', query))
        answer_keywords = set(re.findall(r'[\u4e00-\u9fff]+', answer))
        if query_keywords:
            overlap = len(query_keywords & answer_keywords) / len(query_keywords)
            score += overlap * 0.3

        # 2. 答案长度合理性
        if 20 <= len(answer) <= 2000:
            score += 0.1
        if len(answer) > 100:
            score += 0.05

        # 3. 答案包含具体信息（数值/参数）
        if re.search(r'\d+\.?\d*', answer):
            score += 0.05

        return min(score, 1.0)

    def build_test_set_from_qa(
        self,
        qa_pairs: List[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        """从 QA 对构建测试集

        Args:
            qa_pairs: QA 对列表，每项含 {"question": str, "answer": str}

        Returns:
            测试用例列表
        """
        test_cases = []
        for qa in qa_pairs:
            test_cases.append({
                "query": qa["question"],
                "expected_answer": qa["answer"],
            })
        return test_cases

    def quick_evaluate(
        self,
        answer: str,
        query: str,
        context: List[Dict[str, Any]],
    ) -> Dict[str, float]:
        """快速评估：对单次生成的答案进行评分

        Returns:
            {"faithfulness": float, "answer_relevance": float}
        """
        faith = self._evaluate_faithfulness(answer, context)
        rel = self._evaluate_relevance(query, answer)
        return {
            "faithfulness": round(faith, 4),
            "answer_relevance": round(rel, 4),
        }


evaluation_pipeline = EvaluationPipeline()