"""
问答对自动生成器 — 基于文档内容结构分析生成高质量问答对
"""
import re
from typing import List, Dict, Any


class QAGenerator:
    """基于文档片段内容结构自动生成问答对"""

    def async_generate_qa_pairs(self, chunk: str, metadata: dict = None) -> List[Dict[str, Any]]:
        """同步入口，生成问答对"""
        return self._generate(chunk, metadata or {})

    async def generate_qa_pairs(self, chunk: str, metadata: dict = None) -> List[Dict[str, Any]]:
        """异步入口，生成问答对"""
        return self._generate(chunk, metadata or {})

    def _generate(self, chunk: str, metadata: dict) -> List[Dict[str, Any]]:
        if not chunk or len(chunk.strip()) < 10:
            return []

        title = metadata.get("title", "")
        qa_pairs: List[Dict[str, Any]] = []

        # 1. 提取数值/参数型问答
        qa_pairs.extend(self._extract_parameter_qa(chunk, title))

        # 2. 提取定义型问答
        qa_pairs.extend(self._extract_definition_qa(chunk, title))

        # 3. 提取步骤/流程型问答
        qa_pairs.extend(self._extract_procedural_qa(chunk, title))

        # 4. 提取列表/要点型问答
        qa_pairs.extend(self._extract_list_qa(chunk, title))

        # 5. 提取原因/目的型问答
        qa_pairs.extend(self._extract_causal_qa(chunk, title))

        # 去重，限制每chunk最多5个
        seen = set()
        unique = []
        for qa in qa_pairs:
            key = qa["question"][:30]
            if key not in seen:
                seen.add(key)
                unique.append(qa)
                if len(unique) >= 5:
                    break

        # 评分
        for qa in unique:
            qa["quality_score"] = self._score(qa, chunk)

        return unique

    def _split_sentences(self, text: str) -> list:
        """将文本拆分为句子"""
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        parts = re.split(r'(?<=[。；！？\n])', text)
        return [p.strip() for p in parts if p.strip() and len(p.strip()) > 5]

    def _extract_parameter_qa(self, chunk: str, title: str) -> List[Dict]:
        """提取数值/参数型问答"""
        results = []
        # 匹配"xxx为/是/不超过/不低于 数值+单位"的模式
        patterns = [
            r'([^\n，。；]{2,30})\s*(?:为|是|不超过|不低于|不超过|应保持|控制在?)\s*(\d+\.?\d*\s*[^\n，。；]*)',
            r'(\d+\.?\d*\s*[a-zA-Z%℃°]+)\s*(?:[是为]|范围|值)',
        ]

        sentences = self._split_sentences(chunk)
        for sent in sentences:
            # 查找含数值的句子
            nums = re.findall(r'\d+\.?\d*\s*(?:mm|cm|m|kg|g|℃|°C|MPa|kPa|V|A|W|kW|Hz|r/min|rpm|%|±|度|倍|次|小时|分钟|秒|天|周|月|年|mm)', sent)
            if nums and len(sent) > 15:
                # 提取参数名
                param_context = title or "该文档"
                if "：" in sent or ":" in sent:
                    param_name = sent.split("：")[0].split(":")[0].strip()[:20]
                else:
                    param_name = sent[:20].strip()

                question = f"{param_context}中提到的{param_name}相关参数要求是什么？"
                answer = sent
                results.append({
                    "question": question,
                    "answer": answer,
                    "qa_type": "factual",
                })
                break  # 每个chunk只取1个参数型

        return results

    def _extract_definition_qa(self, chunk: str, title: str) -> List[Dict]:
        """提取定义型问答"""
        results = []
        sentences = self._split_sentences(chunk)

        for sent in sentences:
            # 匹配"xxx是/是指/定义为/叫做/称为"模式
            match = re.search(r'(.{2,30})\s*(?:是指|是|定义为|叫做|称为|指的是)', sent)
            if match:
                term = match.group(1).strip()
                if len(term) >= 2 and len(term) <= 20:
                    question = f"什么是{term}？"
                    answer = sent
                    results.append({
                        "question": question,
                        "answer": answer,
                        "qa_type": "factual",
                    })
                    break

        return results

    def _extract_procedural_qa(self, chunk: str, title: str) -> List[Dict]:
        """提取步骤/流程型问答"""
        results = []

        # 检测步骤关键词
        step_keywords = ["步骤", "流程", "操作", "方法", "首先", "然后", "最后", "第一步", "第二步", "第三步", "1.", "2.", "3.", "①", "②", "③"]
        has_steps = any(kw in chunk for kw in step_keywords)

        if has_steps:
            # 提取步骤段落
            lines = chunk.split("\n")
            step_lines = [l.strip() for l in lines if l.strip() and any(kw in l for kw in step_keywords)]

            if step_lines:
                context = title or "该操作"
                question = f"{context}的具体操作步骤是什么？"
                answer = "\n".join(step_lines[:5])
                results.append({
                    "question": question,
                    "answer": answer,
                    "qa_type": "procedural",
                })

        return results

    def _extract_list_qa(self, chunk: str, title: str) -> List[Dict]:
        """提取列表/要点型问答"""
        results = []
        lines = [l.strip() for l in chunk.split("\n") if l.strip()]

        # 检测列表项（以 -、•、*、数字. 开头）
        list_items = []
        for line in lines:
            if re.match(r'^[-•*]\s+', line) or re.match(r'^\d+[.、]\s+', line):
                list_items.append(re.sub(r'^[-•*\d.、\s]+', '', line))

        if len(list_items) >= 3:
            context = title or "该文档"
            # 尝试从上文找列表主题
            first_line = lines[0] if lines else ""
            question = f"{context}中的主要{self._guess_topic(first_line, list_items[0])}有哪些？"
            answer = "\n".join(f"• {item}" for item in list_items[:6])
            results.append({
                "question": question,
                "answer": answer,
                "qa_type": "factual",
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

    def _extract_causal_qa(self, chunk: str, title: str) -> List[Dict]:
        """提取原因/目的型问答"""
        results = []
        sentences = self._split_sentences(chunk)

        for sent in sentences:
            # 匹配"为了/目的是/原因是/因为/所以"模式
            if any(kw in sent for kw in ["为了", "目的是", "原因是", "因为", "由于"]) and len(sent) > 15:
                # 提取目的/原因上下文
                match = re.search(r'(?:为了|目的是|原因是|因为|由于)\s*(.{5,60})', sent)
                if match:
                    reason = match.group(1).strip()
                    question = f"为什么需要{reason[:30]}？"
                    answer = sent
                    results.append({
                        "question": question,
                        "answer": answer,
                        "qa_type": "reasoning",
                    })
                    break

        return results

    def _score(self, qa: Dict, original_chunk: str) -> float:
        """质量评分"""
        score = 0.6  # 基础分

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

        # 类型奖励
        if qa.get("qa_type") == "procedural":
            score += 0.05
        elif qa.get("qa_type") == "reasoning":
            score += 0.03

        return min(score, 1.0)


qa_generator = QAGenerator()
