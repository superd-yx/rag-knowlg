# 已知失败清单（Known Failures）- 单一事实源

> v12 A-2：不再"甩 A/B 基线"放行。凡此处 `status != resolved` 的失败项，门禁脚本
> `gate_known_failures.py` 视为红线；须逐项 root-cause 并置 `resolved`（pytest 全量通过）后方可放行。
> 每行格式：`<test_path> | <根因> | <影响> | <owner> | <修复路径> | <status>`
>
> status 取值：`pending`（待处置）/ `wip`（修复中）/ `resolved`（已处置，pytest 通过）。

# 已处置（resolved）

test_rag_permission_source_filter.py::test_build_milvus_filter_user_with_kb_memberships | 旧断言未携带 kb_policies，与严格治理语义冲突 | 权限过滤表达式不匹配 | aicoder | 修正断言匹配 strict 语义（v12 A-2.x） | resolved
test_rag_permission_source_filter.py::test_build_milvus_filter_user_set_memberships | 旧断言未携带 kb_policies | 同上 | aicoder | 修正断言 | resolved
test_rag_permission_source_filter.py::test_build_es_filter_user_with_kb_memberships | 旧断言未携带 kb_policies + kb_access 结构过时 | 同上 | aicoder | 修正断言 | resolved
test_rag_permission_source_filter.py::test_post_filter_by_permission_backstop_drops_unauthorized_secret | 旧断言未携带 kb_policies | 同上 | aicoder | 修正断言 | resolved
test_rag_permission_source_filter.py::test_retrieve_passes_source_filters_to_backends | 旧断言未携带 kb_policies | 同上 | aicoder | 修正断言 | resolved

# 待处置（红线，门禁阻塞）

<!-- 暂无——存量失败须逐项 root-cause 后移入上方 resolved 且 pytest 通过方可清除 -->