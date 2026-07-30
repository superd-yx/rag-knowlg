-- 给"文档摘要"技能回填示例 prompt_config
UPDATE skills SET prompt_config = '{"role":"企业知识库助手","task":"总结文档核心要点，保留关键流程、重要参数和核心规范","output_format":"paragraph","constraints":["保留原文术语和数值参数","必须是完整段落，不要使用列表、编号、小标题","不要编造未在文档中出现的内容","不要添加额外说明或前缀"]}'::json
WHERE skill_name LIKE '%summ%' OR display_name LIKE '%摘要%';

UPDATE skill_templates SET prompt_config = '{"role":"企业知识库助手","task":"总结文档核心要点，保留关键流程、重要参数和核心规范","output_format":"paragraph","constraints":["保留原文术语和数值参数","必须是完整段落，不要使用列表、编号、小标题","不要编造未在文档中出现的内容","不要添加额外说明或前缀"]}'::json
WHERE name LIKE '%summ%' OR display_name LIKE '%摘要%';

SELECT skill_name, display_name, prompt_config FROM skills WHERE skill_name LIKE '%summ%' OR display_name LIKE '%摘要%';
