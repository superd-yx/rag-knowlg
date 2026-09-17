"""
效果评估模块（RAGAS 风格评估指标）

评估指标：
1. Context Precision - 检索到的文档中有多少是相关的
2. Context Recall - 标注答案的关键信息点被检索上下文覆盖的比例（无标注时退化为"有结果即 1"）
3. Faithfulness - 答案是否基于检索上下文（无幻觉）
4. Answer Relevance - 答案与问题的相关程度
5. Numeric Match Rate - 答案覆盖标注期望数值/型号的比例（A2 新增）
6. Source Accuracy - 命中来源是否指向标注的期望文档标题/章节路径（A2 新增）

口径说明：本模块指标均为 CPU 层启发式计算，**不发起网络调用**。
LLM 判卷由 ``scripts/eval_accuracy.py --llm`` 通过 ``app.rag.llm_router`` 提供（可优雅降级）。
"""
import re
from typing import Any

# ============================================================================
# A2：取值归一化 / 匹配规则（供 Numeric Match Rate、Source Accuracy、Context Recall 共用）
# ----------------------------------------------------------------------------
# 归一化规则（对"答案 / 检索上下文 / 标注期望值"一视同仁）：
#   1) 剥离千分位逗号：``18,000`` -> ``18000``
#   2) 只抓取数字本体与型号代码，前后缀符号与单位（``±`` / ``φ`` / ``Φ`` / ``ø`` / ``°`` /
#      ``mm`` / ``r/min`` / ``kW`` 等）自然不进入取值集合：``±0.005`` -> ``0.005``，``φ28.00`` -> ``28.0``
#   3) 浮点去尾零：``28.00`` -> ``28.0``，``0.500`` -> ``0.5``
#   4) 型号代码大写化去空格：``sk40`` -> ``SK40``，``TNC 640`` -> ``TNC640``
#   5) 斜杠 / 顿号 / 分号 / 全角逗号分隔的多值拆分为独立取值：
#      ``500/450/400`` -> ``{500.0, 450.0, 400.0}``（半角逗号不作拆分，避免误拆千分位）
#
# 匹配容忍边界（常量可调）：
#   - 数值：``|a-b| <= max(NUM_ABS_TOL, NUM_REL_TOL * max(|a|,|b|))``，
#     NUM_ABS_TOL=1e-9、NUM_REL_TOL=1e-6：**仅容忍浮点表示误差**，不做四舍五入、不做量纲换算。
#     因此 ``0.005`` 与 ``0.005mm`` 匹配、``28.00`` 与 ``28`` 匹配，但 ``0.005`` 与 ``0.01`` 不匹配。
#   - 型号代码：大写化后严格字符串相等。
#   局限：不区分量纲，``8000 r/min`` 与 ``8000 mm`` 视为同一取值（评测场景中同一文档内冲突概率极低）。
NUM_ABS_TOL = 1e-9
NUM_REL_TOL = 1e-6

# 取值 token：型号代码（字母开头，可带空格/连字符 + 数字）或纯数值
_VALUE_TOKEN_RE = re.compile(r"[A-Za-z]{1,6}\s?-?\d+(?:[.,]\d+)?|\d+(?:[.,]\d+)?")
# 多值分隔符（不含半角逗号，避免误拆千分位）
_MULTI_VALUE_SEP_RE = re.compile(r"[/、;；，]")
# 中文关键词（2 字符以上）
_CN_WORD_RE = re.compile(r"[\u4e00-\u9fff]{2,}")
_CN_STOPWORDS = {
    "一个", "一些", "以及", "或者", "的是", "可以", "进行", "相关", "如下",
    "分别", "约为", "大约", "以上", "以下", "是的", "这是", "其为", "那么",
}


def _to_number(token: str) -> float | None:
    """``1,800`` -> 1800.0；非数值返回 None"""
    s = token.strip().replace(",", "")
    if not s:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _extract_values(text: str) -> set:
    """抽取文本中的取值集合（数值为 float、型号代码为大写 str，均归一化）"""
    out: set = set()
    for m in _VALUE_TOKEN_RE.finditer(text or ""):
        tok = m.group(0)
        if tok[:1].isascii() and tok[:1].isalpha():
            out.add(re.sub(r"\s+", "", tok).upper())
        else:
            num = _to_number(tok)
            if num is not None:
                out.add(num)
    return out


def _parse_expected_values(values: Any) -> set:
    """把标注的期望取值（字符串/数字/列表，可能含 ``500/450/400``、``±0.005``）解析为归一化集合"""
    if values is None:
        return set()
    if isinstance(values, str | int | float):
        values = [values]
    out: set = set()
    for v in values:
        for part in _MULTI_VALUE_SEP_RE.split(str(v)):
            out |= _extract_values(part)
    return out


def _values_equal(a: float, b: float) -> bool:
    return abs(a - b) <= max(NUM_ABS_TOL, NUM_REL_TOL * max(abs(a), abs(b)))


def _value_present(expected: float | str, actual: set) -> bool:
    """归一化取值是否出现在 actual 集合中（数值带容忍边界，型号严格相等）"""
    if isinstance(expected, float):
        return any(isinstance(x, float) and _values_equal(expected, x) for x in actual)
    return expected in actual


def _key_points(expected_answer: str, expected_values: Any) -> tuple[set, list[str]]:
    """从标注中提取关键信息点：(归一化取值集合, 中文关键词列表)

    优先使用显式 ``expected_values``；缺省时从 ``expected_answer`` 抽取取值。
    """
    values = _parse_expected_values(expected_values)
    if not values and expected_answer:
        values = _extract_values(expected_answer)
    keywords: list[str] = []
    seen: set = set()
    for w in _CN_WORD_RE.findall(expected_answer or ""):
        if w in _CN_STOPWORDS or w in seen:
            continue
        seen.add(w)
        keywords.append(w)
    return values, keywords


def _recall_against_context(values: set, keywords: list[str], context_text: str) -> float:
    """关键信息点被上下文覆盖的比例（取值按归一化匹配，关键词按子串包含）"""
    total = len(values) + len(keywords)
    if total == 0:
        return 0.0
    ctx_values = _extract_values(context_text)
    hits = sum(1 for v in values if _value_present(v, ctx_values))
    hits += sum(1 for kw in keywords if kw in context_text)
    return hits / total


def _norm_text(s: str) -> str:
    return re.sub(r"\s+", "", s or "").lower()


def doc_source_text(doc: dict) -> str:
    """从检索结果 dict 提取来源文本（``title`` + ``section_path``，兼容 ``chunk_meta``）"""
    meta = doc.get("chunk_meta") or {}
    title = doc.get("title") or doc.get("item_title") or ""
    section = doc.get("section_path") or meta.get("section_path") or ""
    return f"{title} {section}"


def _source_candidates(expected_source: Any) -> list[str]:
    """把标注的期望来源归一化为候选子串列表（支持 str / list / {title, section_path}）"""
    if not expected_source:
        return []
    items = expected_source if isinstance(expected_source, list) else [expected_source]
    cands: list[str] = []
    for it in items:
        if isinstance(it, dict):
            for k in ("title", "section_path", "section", "chapter"):
                v = it.get(k)
                if v:
                    cands.append(str(v))
        else:
            s = str(it)
            if s:
                cands.append(s)
    return cands


def _source_hit(expected_source: Any, docs: list[dict]) -> bool | None:
    """命中来源是否指向期望文档标题/章节路径；无标注返回 None（不参与平均）"""
    cands = [_norm_text(c) for c in _source_candidates(expected_source)]
    cands = [c for c in cands if c]
    if not cands:
        return None
    blob = _norm_text(" ".join(doc_source_text(d) for d in docs or []))
    return any(c in blob for c in cands)


class EvaluationPipeline:
    """RAG 效果评估（CPU 层启发式指标；可选 LLM 判卷见 scripts/eval_accuracy.py）"""

    async def evaluate(
        self,
        test_cases: list[dict[str, Any]],
        retriever,
        generator,
    ) -> dict[str, Any]:
        """运行评估

        Args:
            test_cases: 测试用例列表，每项含
                {"query": str, "expected_answer": str (可选),
                 "expected_values": list (可选), "expected_source": (可选)}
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

            expected_answer = case.get("expected_answer", "") or ""
            results.append({
                "query": case["query"],
                "expected": expected_answer,
                "expected_answer": expected_answer,
                "expected_values": case.get("expected_values"),
                "expected_source": case.get("expected_source") or case.get("expected_sources"),
                "forbidden_values": case.get("forbidden_values"),
                "actual": response,
                "retrieved_docs": len(docs),
                "context": docs,
            })

        # 计算指标
        metrics = await self._calculate_metrics(results, generator)
        return {"metrics": metrics, "details": results}

    async def _calculate_metrics(
        self,
        results: list[dict],
        generator,
    ) -> dict[str, Any]:
        """计算 RAGAS 风格评估指标"""
        total = len(results)
        if total == 0:
            return {
                "context_precision": 0, "context_recall": 0,
                "faithfulness": 0, "answer_relevance": 0,
                "numeric_match_rate": None, "source_accuracy": None,
                "avg_retrieved_docs": 0, "total_cases": 0,
            }

        precision_scores = []
        relevance_scores = []
        faithfulness_scores = []
        recall_scores = []
        numeric_scores: list[float] = []
        source_scores: list[float] = []

        for r in results:
            query = r["query"]
            docs = r.get("context", [])

            # 1. Context Precision：检索到的文档是否包含查询相关的内容
            # 简化：文档中有查询关键词匹配的比例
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

            # 4. Context Recall（A1）：标注答案的关键信息点被上下文的覆盖比例；
            #    无标注时退化为原有行为（有结果即 1）
            expected_answer = r.get("expected_answer") or r.get("expected") or ""
            values, keywords = _key_points(expected_answer, r.get("expected_values"))
            if values or keywords:
                ctx_text = "\n".join((d.get("content") or "") for d in docs)
                recall_scores.append(_recall_against_context(values, keywords, ctx_text))
            else:
                recall_scores.append(1.0 if r.get("retrieved_docs", 0) > 0 else 0.0)

            # 5. Numeric Match Rate（A2）：答案覆盖标注期望数值/型号的比例
            expected_set = _parse_expected_values(r.get("expected_values"))
            if not expected_set and expected_answer:
                expected_set = _extract_values(expected_answer)
            if expected_set:
                ans_values = _extract_values(r.get("actual", "") or "")
                covered = sum(1 for v in expected_set if _value_present(v, ans_values))
                numeric_scores.append(covered / len(expected_set))

            # 6. Source Accuracy（A2）：命中来源是否指向期望文档标题/章节路径
            sh = _source_hit(r.get("expected_source"), docs)
            if sh is not None:
                source_scores.append(1.0 if sh else 0.0)

        avg_docs = sum(r["retrieved_docs"] for r in results) / total

        return {
            "context_precision": round(sum(precision_scores) / total, 4),
            "context_recall": round(sum(recall_scores) / total, 4),
            "faithfulness": round(sum(faithfulness_scores) / total, 4),
            "answer_relevance": round(sum(relevance_scores) / total, 4),
            # 无可比对标注时为 None（不参与平均，避免以 0 冒充"全错"）
            "numeric_match_rate": round(sum(numeric_scores) / len(numeric_scores), 4) if numeric_scores else None,
            "source_accuracy": round(sum(source_scores) / len(source_scores), 4) if source_scores else None,
            "avg_retrieved_docs": round(avg_docs, 2),
            "total_cases": total,
        }

    def _evaluate_faithfulness(self, answer: str, context: list[dict]) -> float:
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
        qa_pairs: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """从 QA 对构建测试集

        Args:
            qa_pairs: QA 对列表，每项含 {"question": str, "answer": str}；
                可选携带 expected_values / expected_source / forbidden_values 标注

        Returns:
            测试用例列表
        """
        test_cases = []
        for qa in qa_pairs:
            case = {
                "query": qa["question"],
                "expected_answer": qa["answer"],
            }
            for key in ("expected_values", "expected_source", "forbidden_values"):
                if qa.get(key):
                    case[key] = qa[key]
            test_cases.append(case)
        return test_cases

    def quick_evaluate(
        self,
        answer: str,
        query: str,
        context: list[dict[str, Any]],
    ) -> dict[str, float]:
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
