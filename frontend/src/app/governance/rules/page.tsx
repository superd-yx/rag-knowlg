'use client';
import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { Button, Form, Input, InputNumber, Modal, Select, Space, Switch, Tabs, Tooltip, message } from 'antd';
import { PlusOutlined, ReloadOutlined, EditOutlined, SaveOutlined, QuestionCircleOutlined } from '@ant-design/icons';
import { governanceApi } from '@/services/api';
import type {
  GovernanceRule,
  GovernanceRuleType,
  GovernanceThresholdValues,
  GovernanceThresholdMeta,
  QualityDashboard,
} from '@/types';
import { GOVERNANCE_RULE_TYPE_LABELS } from '@/types';
import { fmtTime } from '@/lib/time';

/**
 * 质量与规则页（治理工作台）：
 * 1) 治理阈值配置：GET/PUT /governance/thresholds（readonly 时只读并提示「需治理角色」）
 * 2) 治理规则：GET/PUT /governance/rules（同名规则配置变化时版本 +1）
 * 3) 质量分看板：GET /governance/quality（分档边界取自阈值配置，不硬编码）
 */

// ========== 治理阈值字段定义（中文标签；取值范围优先取后端 meta） ==========
interface ThresholdFieldDef {
  key: keyof GovernanceThresholdValues;
  label: string;
  desc: string;
  type: 'float' | 'int';
  min: number;
  max: number;
  step: number;
  /** 生效范围说明（受影响页面 / 口径） */
  scope: string[];
}

const THRESHOLD_FIELDS: ThresholdFieldDef[] = [
  {
    key: 'low_confidence_threshold', label: '低置信阈值', desc: '低于该置信度的加工产出项进入人工确认队列',
    type: 'float', min: 0.05, max: 0.99, step: 0.01,
    scope: ['加工确认（低置信队列）', '成效度量：低置信拦截率 / 加工自动化率'],
  },
  {
    key: 'graph_confirm_threshold', label: '图谱确认阈值', desc: '低于该置信度的图谱关系进入图谱确认队列',
    type: 'float', min: 0.05, max: 0.99, step: 0.01,
    scope: ['知识图谱健康度（低置信关系）', '图谱确认队列'],
  },
  {
    key: 'quality_high_threshold', label: '质量分档边界·高', desc: '质量分 ≥ 此边界计入「高」档',
    type: 'float', min: 0.5, max: 1, step: 0.01,
    scope: ['质量分看板分档', '文档治理：质量分档'],
  },
  {
    key: 'quality_medium_threshold', label: '质量分档边界·中', desc: '质量分 ≥ 此边界且 < 高边界计入「中」档，需满足 高 > 中',
    type: 'float', min: 0.05, max: 0.9, step: 0.01,
    scope: ['质量分看板分档', '文档治理：质量分档'],
  },
  {
    key: 'doc_quality_pass_threshold', label: '文档质量合格阈值', desc: '文档质量总分 ≥ 此阈值判定为合格',
    type: 'float', min: 0.05, max: 1, step: 0.01,
    scope: ['文档治理：合格 / 不合格筛选', '成效度量：文档质量合格率'],
  },
  {
    key: 'review_remind_days', label: '复核提醒天数', desc: '到期前多少天开始提醒复核',
    type: 'int', min: 1, max: 365, step: 1,
    scope: ['文档治理：复核状态（临近到期 / 逾期）', '成效度量：复核及时率'],
  },
  {
    key: 'manual_review_minutes_per_item', label: '节省工时基线（分钟/条）', desc: '人工确认单条项的平均耗时基线，用于折算节省工时',
    type: 'int', min: 1, max: 1440, step: 1,
    scope: ['成效度量：人工确认节省工时（基线取值）'],
  },
];

// ========== 规则配置样例与字段说明（Task3/5：供「规则配置说明」弹窗与 qa_quality 表单） ==========
interface RuleFieldDef { key: string; label: string; desc: string; type: 'float' | 'int' | 'bool' | 'string' | 'list'; }
interface RuleSampleDef {
  type: GovernanceRuleType;
  sample: string;
  fields: RuleFieldDef[];
}
const RULE_CONFIG_EXAMPLES: Record<GovernanceRuleType, RuleSampleDef> = {
  clean: {
    type: 'clean', sample: '{\n  "rules": [\n    { "mode": "regex", "pattern": "\\\\s+", "replacement": " " },\n    { "mode": "replace", "pattern": "℃", "replacement": "°C" },\n    { "mode": "remove", "pattern": "\\u6ce8\\u91ca\\uff1a.*" }\n  ]\n}',
    fields: [{ key: 'rules', label: '清洗规则列表', desc: '每条含 mode(正则/替换/删除)、pattern 与 replacement。', type: 'list' }],
  },
  dedup: {
    type: 'dedup', sample: '{\n  "enabled": { "exact": true, "semantic": false },\n  "semantic_threshold": 0.92\n}',
    fields: [
      { key: 'enabled', label: '去重开关', desc: 'exact=完全重复去重；semantic=语义近似去重。', type: 'bool' },
      { key: 'semantic_threshold', label: '语义去重阈值', desc: '相似度 ≥ 此值视为重复（0~1）。', type: 'float' },
    ],
  },
  term: {
    type: 'term', sample: '{\n  "term_rules": [\n    { "mode": "replace", "pattern": "\\u7535\\u8111", "replacement": "\\u8ba1\\u7b97\\u673a", "note": "\\u4e13\\u4e1a\\u672f\\u8bed" }\n  ]\n}',
    fields: [{ key: 'term_rules', label: '术语统一规则', desc: '每条含 pattern / replacement（统一为替换词）与可选说明 note。', type: 'list' }],
  },
  validate: {
    type: 'validate', sample: '{\n  "pass_threshold": 0.7,\n  "min_length": 20,\n  "forbidden": [ "\\u5f85\\u8865\\u5145" ]\n}',
    fields: [
      { key: 'pass_threshold', label: '通过阈值', desc: '质量分 ≥ 此值判定合格（0~1）。', type: 'float' },
      { key: 'forbidden', label: '禁用词', desc: '命中任一即判不合规。', type: 'list' },
    ],
  },
  doc_lifecycle: {
    type: 'doc_lifecycle', sample: '{\n  "category": "\\u6cd5\\u5f8b\\u6cd5\\u89c4",\n  "max_review_interval_days": 180,\n  "max_valid_days": 3650,\n  "require_review_interval": true\n}',
    fields: [
      { key: 'category', label: '适用分类', desc: '规则命中的文档分类（可为空=全部）。', type: 'string' },
      { key: 'max_review_interval_days', label: '复核周期上限（天）', desc: '复核周期超过即标记违规；null=不限制。', type: 'int' },
      { key: 'max_valid_days', label: '有效期限上限（天）', desc: '生效→失效跨度上限；null=不限制。', type: 'int' },
      { key: 'require_review_interval', label: '必须配置复核周期', desc: '未配置复核周期也算违规。', type: 'bool' },
    ],
  },
  doc_quality: {
    type: 'doc_quality', sample: '{\n  "weights": {\n    "completeness": 0.25, "standardness": 0.2, "timeliness": 0.2,\n    "consistency": 0.15, "retrievability": 0.2\n  },\n  "require_classification": true,\n  "require_effective_at": true,\n  "min_content_chars": 100\n}',
    fields: [
      { key: 'weights', label: '五维权重', desc: '完整性/规范性/时效性/一致性/可检索性的加权系数，需归一。', type: 'string' },
      { key: 'require_classification', label: '密级必填', desc: '未标注密级扣规范性分。', type: 'bool' },
      { key: 'min_content_chars', label: '正文字数下限', desc: '低于判定完整性不足。', type: 'int' },
      { key: 'min_chunk_chars', label: '单切片字数下限', desc: '过短切片扣可检索性分。', type: 'int' },
    ],
  },
  qa_quality: {
    type: 'qa_quality', sample: '{\n  "low_confidence_threshold": 0.6,\n  "accept_threshold": 0.7,\n  "answer_min_len": 5,\n  "question_max_len": 200,\n  "dedup_key": "question",\n  "must_contain_chunk": true,\n  "category": ["factual", "reasoning", "procedural"]\n}',
    fields: [
      { key: 'low_confidence_threshold', label: '低置信阈值', desc: '基础置信度低于此视为低置信（扣分）。', type: 'float' },
      { key: 'accept_threshold', label: '接受阈值（必需）', desc: '质量分 ≥ 此阈值视为达标，达标才随审批发布；否则进入待确认。', type: 'float' },
      { key: 'answer_min_len', label: '答案最小长度', desc: '答案过短扣分。', type: 'int' },
      { key: 'question_max_len', label: '问题最大长度', desc: '问题过长扣分。', type: 'int' },
      { key: 'dedup_key', label: '去重归一键', desc: '按该字段（如 question）判重，批内同值多条判重复并进待确认。', type: 'string' },
      { key: 'must_contain_chunk', label: '答案须含来源片段', desc: '答案须包含来源切片片段，否则判不合格（有据可循）。', type: 'bool' },
      { key: 'category', label: '分类命中过滤', desc: 'qa_type 不在允许集合内则判不合格；空=全部允许。', type: 'list' },
    ],
  },
};

const RuleConfigHelpModal: React.FC<{ open: boolean; onClose: () => void }> = ({ open, onClose }) => (
  <Modal open={open} onCancel={onClose} footer={null} width={760} title="规则配置说明（JSON 样例与字段含义）">
    <Tabs
      tabPosition="left"
      items={Object.keys(RULE_CONFIG_EXAMPLES).map((k) => {
        const def = RULE_CONFIG_EXAMPLES[k as GovernanceRuleType];
        return {
          key: k,
          label: GOVERNANCE_RULE_TYPE_LABELS[k as GovernanceRuleType],
          children: (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-3)' }}>
              <pre style={{ margin: 0, background: 'var(--bg-subtle)', border: '1px solid var(--border-default)', borderRadius: 'var(--radius-md)', padding: 'var(--space-3)', fontSize: 'var(--text-xs)', whiteSpace: 'pre-wrap', fontFamily: 'var(--font-mono, monospace)' }}>
                {def.sample}
              </pre>
              <table className="data-table">
                <thead>
                  <tr><th>字段</th><th>含义</th></tr>
                </thead>
                <tbody>
                  {def.fields.map((f) => (
                    <tr key={f.key}>
                      <td className="font-mono">{f.key}</td>
                      <td className="text-sm text-secondary">{f.desc}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ),
        };
      })}
    />
  </Modal>
);

const RuleConfigModal: React.FC<{
  open: boolean;
  rule: GovernanceRule | null;
  onClose: () => void;
  onSaved: () => void;
}> = ({ open, rule, onClose, onSaved }) => {
  const [form] = Form.useForm();
  const [submitting, setSubmitting] = useState(false);
  const [watchType, setWatchType] = useState<string>('clean');

  useEffect(() => {
    if (!open) return;
    const t = rule?.rule_type || 'clean';
    setWatchType(t);
    form.setFieldsValue({
      name: rule?.name || '',
      rule_type: t,
      enabled: rule ? rule.enabled : true,
      config_json: JSON.stringify(rule?.config ?? {}, null, 2),
      // qa_quality 结构化字段初值（仅当类型为 qa_quality 时生效）
      qa_low_confidence: rule?.config?.low_confidence_threshold ?? 0.6,
      qa_accept: rule?.config?.accept_threshold ?? 0.7,
      qa_answer_min_len: rule?.config?.answer_min_len ?? 5,
      qa_question_max_len: rule?.config?.question_max_len ?? 200,
      qa_dedup_key: rule?.config?.dedup_key ?? 'question',
      qa_must_contain_chunk: rule?.config?.must_contain_chunk ?? true,
      qa_category: Array.isArray(rule?.config?.category) ? (rule.config!.category as Array<unknown>).map(String) : [],
    });
  }, [open, rule, form]);

  const handleOk = async () => {
    let values: any;
    try {
      values = await form.validateFields();
    } catch {
      return;
    }
    let config: Record<string, unknown> = {};
    const raw = String(values.config_json ?? '').trim();
    if (raw) {
      try {
        const parsed = JSON.parse(raw);
        if (parsed === null || typeof parsed !== 'object' || Array.isArray(parsed)) {
          message.error('配置 JSON 必须是一个对象（{...}），请检查后重试');
          return;
        }
        config = parsed as Record<string, unknown>;
      } catch (e: any) {
        message.error(`配置 JSON 非法，已阻止提交：${e?.message || '解析失败'}`);
        return;
      }
    }
    // qa_quality：以结构化表单字段为准（覆盖 raw JSON 中的同名键）
    if (values.rule_type === 'qa_quality') {
      config = {
        ...config,
        low_confidence_threshold: values.qa_low_confidence,
        accept_threshold: values.qa_accept,
        answer_min_len: values.qa_answer_min_len,
        question_max_len: values.qa_question_max_len,
        dedup_key: values.qa_dedup_key || 'question',
        must_contain_chunk: values.qa_must_contain_chunk,
        category: (values.qa_category || []) as string[],
      };
    }
    setSubmitting(true);
    try {
      const res = await governanceApi.upsertRule({
        name: values.name,
        rule_type: values.rule_type,
        config,
        enabled: values.enabled,
      });
      const saved = res.data?.data;
      message.success(
        `规则已保存：${saved?.name || values.name} · v${saved?.version ?? '-'}` +
        (rule && saved?.version === rule.version ? '（配置未变化，版本保持不变）' : ''),
      );
      onSaved();
      onClose();
    } catch (err: any) {
      message.error(err.response?.data?.detail || '规则保存失败');
    } finally {
      setSubmitting(false);
    }
  };

  const isQa = watchType === 'qa_quality';
  return (
    <Modal
      title={rule ? `编辑治理规则：${rule.name}` : '新增治理规则'}
      open={open}
      onOk={handleOk}
      confirmLoading={submitting}
      onCancel={onClose}
      okText="保存"
      width={680}
    >
      <Form form={form} layout="vertical" onValuesChange={(ch) => {
        if (ch && typeof ch.rule_type === 'string') setWatchType(ch.rule_type);
      }}>
        <Form.Item label="规则名称" name="name" rules={[{ required: true, message: '请输入规则名称' }]}>
          <Input placeholder="如：正文清洗规则 / 术语统一表" maxLength={100} />
        </Form.Item>
        <Form.Item label="规则类型" name="rule_type" rules={[{ required: true, message: '请选择规则类型' }]}>
          <Select
            options={(Object.keys(GOVERNANCE_RULE_TYPE_LABELS) as GovernanceRuleType[]).map((k) => ({
              label: GOVERNANCE_RULE_TYPE_LABELS[k],
              value: k,
            }))}
          />
        </Form.Item>
        {isQa && (
          <>
            <Form.Item label="QA质量评估参数（qa_quality）">
              <div className="config-grid" style={{ gridTemplateColumns: '1fr 1fr' }}>
                <div className="config-field">
                  <span className="config-label">低置信阈值</span>
                  <Form.Item name="qa_low_confidence" style={{ marginBottom: 0 }}>
                    <InputNumber min={0} max={1} step={0.05} style={{ width: '100%' }} />
                  </Form.Item>
                </div>
                <div className="config-field">
                  <span className="config-label">接受阈值（必需）</span>
                  <Form.Item name="qa_accept" style={{ marginBottom: 0 }}>
                    <InputNumber min={0} max={1} step={0.05} style={{ width: '100%' }} />
                  </Form.Item>
                </div>
                <div className="config-field">
                  <span className="config-label">答案最小长度</span>
                  <Form.Item name="qa_answer_min_len" style={{ marginBottom: 0 }}>
                    <InputNumber min={0} style={{ width: '100%' }} />
                  </Form.Item>
                </div>
                <div className="config-field">
                  <span className="config-label">问题最大长度</span>
                  <Form.Item name="qa_question_max_len" style={{ marginBottom: 0 }}>
                    <InputNumber min={0} style={{ width: '100%' }} />
                  </Form.Item>
                </div>
                <div className="config-field">
                  <span className="config-label">去重归一键</span>
                  <Form.Item name="qa_dedup_key" style={{ marginBottom: 0 }}>
                    <Select options={[{ label: 'question', value: 'question' }, { label: 'answer', value: 'answer' }]} />
                  </Form.Item>
                </div>
                <div className="config-field">
                  <span className="config-label">答案须含来源片段</span>
                  <Form.Item name="qa_must_contain_chunk" valuePropName="checked" style={{ marginBottom: 0 }}>
                    <Switch />
                  </Form.Item>
                </div>
                <div className="config-field" style={{ gridColumn: '1 / -1' }}>
                  <span className="config-label">分类命中过滤（qa_type，空=全部）</span>
                  <Form.Item name="qa_category" style={{ marginBottom: 0 }}>
                    <Select mode="multiple" allowClear placeholder="如 factual / reasoning / procedural / manual / auto / graph_confirm"
                      options={['factual', 'reasoning', 'procedural', 'manual', 'auto', 'graph_confirm'].map((v) => ({ label: v, value: v }))} />
                  </Form.Item>
                </div>
              </div>
            </Form.Item>
          </>
        )}
        <Form.Item
          label="配置 JSON"
          name="config_json"
          rules={[{ validator: (_r, v) => {
            const s = String(v ?? '').trim();
            if (!s) return Promise.resolve();
            try {
              JSON.parse(s);
              return Promise.resolve();
            } catch (e: any) {
              return Promise.reject(new Error(`JSON 非法：${e?.message || '解析失败'}`));
            }
          } }]}
        >
          <Input.TextArea rows={7} spellCheck={false} placeholder={isQa ? '{\n  "low_confidence_threshold": 0.6,\n  "accept_threshold": 0.7\n}' : '{\n  "rules": []\n}'} />
        </Form.Item>
        <Form.Item label="启用" name="enabled" valuePropName="checked">
          <Switch />
        </Form.Item>
        <div className="info-panel">
          同名 + 同类型规则再次保存时，若配置内容发生变化，版本号将自动 <b>+1</b>；配置未变化则仅刷新启用状态，版本保持不变。
          {isQa && <div className="page-subtitle" style={{ marginTop: 'var(--space-2)' }}>缺键说明：接受阈值（accept_threshold）为必需键，缺失后端将拒绝保存。</div>}
        </div>
      </Form>
    </Modal>
  );
};

export default function GovernanceRulesPage() {
  const [tab, setTab] = useState('thresholds');

  // ===== 阈值 =====
  const [thresholdLoading, setThresholdLoading] = useState(false);
  const [thresholdMeta, setThresholdMeta] = useState<GovernanceThresholdMeta | null>(null);
  const [thresholdSaving, setThresholdSaving] = useState(false);
  const [savedThresholds, setSavedThresholds] = useState<GovernanceThresholdValues | null>(null);
  const [savedFields, setSavedFields] = useState<string[]>([]);
  const [thresholdForm] = Form.useForm();

  // ===== 规则 =====
  const [rules, setRules] = useState<GovernanceRule[]>([]);
  const [rulesLoading, setRulesLoading] = useState(false);
  const [ruleTypeFilter, setRuleTypeFilter] = useState<GovernanceRuleType | undefined>(undefined);
  const [ruleModalOpen, setRuleModalOpen] = useState(false);
  const [editingRule, setEditingRule] = useState<GovernanceRule | null>(null);
  const [helpOpen, setHelpOpen] = useState(false);

  // ===== 质量分看板 =====
  const [quality, setQuality] = useState<QualityDashboard | null>(null);
  const [qualityLoading, setQualityLoading] = useState(false);

  const loadThresholds = useCallback(async () => {
    setThresholdLoading(true);
    try {
      const res = await governanceApi.getThresholds();
      const data: GovernanceThresholdMeta = res.data?.data || null;
      setThresholdMeta(data);
      if (data?.values) thresholdForm.setFieldsValue(data.values);
    } catch (err: any) {
      message.error(err.response?.data?.detail || '治理阈值加载失败');
      setThresholdMeta(null);
    } finally {
      setThresholdLoading(false);
    }
  }, [thresholdForm]);

  const loadRules = useCallback(async (ruleType?: GovernanceRuleType) => {
    setRulesLoading(true);
    try {
      const res = await governanceApi.listRules(ruleType ? { rule_type: ruleType } : undefined);
      setRules(res.data?.data || []);
    } catch (err: any) {
      message.error(err.response?.data?.detail || '治理规则加载失败');
      setRules([]);
    } finally {
      setRulesLoading(false);
    }
  }, []);

  const loadQuality = useCallback(async () => {
    setQualityLoading(true);
    try {
      const res = await governanceApi.getQuality();
      setQuality(res.data?.data || null);
    } catch (err: any) {
      message.error(err.response?.data?.detail || '质量分看板加载失败');
      setQuality(null);
    } finally {
      setQualityLoading(false);
    }
  }, []);

  useEffect(() => { loadThresholds(); }, [loadThresholds]);
  useEffect(() => { loadRules(); loadQuality(); }, [loadRules, loadQuality]);

  const readonly = !!thresholdMeta?.readonly;

  const handleSaveThresholds = async () => {
    let values: GovernanceThresholdValues;
    try {
      values = await thresholdForm.validateFields();
    } catch {
      return;
    }
    setThresholdSaving(true);
    try {
      const res = await governanceApi.updateThresholds(values);
      const data = res.data?.data;
      const merged: GovernanceThresholdValues = data?.values || values;
      setSavedThresholds(merged);
      setSavedFields(data?.updated || []);
      thresholdForm.setFieldsValue(merged);
      setThresholdMeta((m) => (m ? { ...m, values: merged } : m));
      message.success('治理阈值已更新');
    } catch (err: any) {
      message.error(err.response?.data?.detail || '治理阈值更新失败');
    } finally {
      setThresholdSaving(false);
    }
  };

  const handleResetDefaults = () => {
    if (!thresholdMeta?.defaults) return;
    thresholdForm.setFieldsValue(thresholdMeta.defaults);
    message.info('已填入系统默认值，需点击「保存阈值」后生效');
  };

  const fieldMeta = (f: ThresholdFieldDef) => {
    const m = thresholdMeta?.meta?.[f.key];
    return {
      type: m?.type || f.type,
      min: m?.min ?? f.min,
      max: m?.max ?? f.max,
    };
  };

  const activeThresholds: GovernanceThresholdValues | undefined = useMemo(
    () => savedThresholds || thresholdMeta?.values,
    [savedThresholds, thresholdMeta],
  );

  // ===== 渲染：阈值配置 =====
  const renderThresholds = () => (
    <div className="config-stack">
      {readonly && (
        <div className="info-panel" style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-2)' }}>
          <span className="tag-pill warning">需治理角色</span>
          <span>当前账号无治理角色，阈值配置为只读，如需修改请联系管理员或租户治理角色。</span>
        </div>
      )}
      <div className="config-card">
        <div className="config-card-title">
          治理阈值配置
          <span className="page-subtitle" style={{ fontWeight: 'var(--font-normal)' }}>
            生效租户：{thresholdMeta?.tenant_id || '全局（所有租户）'}
          </span>
        </div>
        {thresholdLoading ? (
          <div className="loading-state"><div className="loading-spinner" /><div className="loading-text">加载阈值…</div></div>
        ) : (
          <Form form={thresholdForm} layout="vertical" disabled={readonly}>
            <div className="config-grid">
              {THRESHOLD_FIELDS.map((f) => {
                const m = fieldMeta(f);
                return (
                  <div key={f.key} className="config-field">
                    <div className="config-label">
                      {f.label}
                      <span className="config-label-hint">范围 {m.min} ~ {m.max}</span>
                    </div>
                    <Form.Item
                      name={f.key}
                      rules={[{ required: true, message: `请输入${f.label}` }]}
                      style={{ marginBottom: 'var(--space-1)' }}
                    >
                      <InputNumber
                        min={m.min}
                        max={m.max}
                        step={f.step}
                        precision={m.type === 'int' ? 0 : 2}
                        style={{ width: '100%' }}
                      />
                    </Form.Item>
                    <div className="config-card-desc">{f.desc}</div>
                  </div>
                );
              })}
            </div>
            <div className="pagination-bar" style={{ marginTop: 'var(--space-4)' }}>
              <span className="pagination-info">质量分档需满足 高边界 &gt; 中边界，否则后端拒绝保存</span>
              <Space>
                <Button onClick={handleResetDefaults} disabled={readonly}>填入默认值</Button>
                <Button
                  type="primary"
                  icon={<SaveOutlined />}
                  onClick={handleSaveThresholds}
                  loading={thresholdSaving}
                  disabled={readonly}
                >
                  保存阈值
                </Button>
              </Space>
            </div>
          </Form>
        )}
      </div>

      {savedThresholds && (
        <div className="config-card">
          <div className="config-card-title">已保存取值与生效范围</div>
          <table className="data-table">
            <thead>
              <tr>
                <th>阈值项</th>
                <th>当前取值</th>
                <th>默认值</th>
                <th>生效范围（受影响页面 / 口径）</th>
              </tr>
            </thead>
            <tbody>
              {THRESHOLD_FIELDS.map((f) => (
                <tr key={f.key}>
                  <td className="font-medium">
                    {f.label}
                    {savedFields.includes(f.key) && <span className="tag-pill success" style={{ marginLeft: 'var(--space-2)' }}>本次更新</span>}
                  </td>
                  <td className="font-mono">{String(savedThresholds[f.key])}</td>
                  <td className="font-mono text-tertiary">{thresholdMeta?.defaults ? String(thresholdMeta.defaults[f.key]) : '-'}</td>
                  <td className="text-sm text-tertiary">{f.scope.join(' · ')}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );

  // ===== 渲染：治理规则 =====
  const renderRules = () => (
    <div className="config-stack">
      <div className="card-toolbar">
        <div className="filter-chips">
          <button
            type="button"
            className={`filter-chip ${ruleTypeFilter === undefined ? 'active' : ''}`}
            onClick={() => { setRuleTypeFilter(undefined); loadRules(undefined); }}
          >
            全部规则
          </button>
          {(Object.keys(GOVERNANCE_RULE_TYPE_LABELS) as GovernanceRuleType[]).map((k) => (
            <button
              type="button"
              key={k}
              className={`filter-chip ${ruleTypeFilter === k ? 'active' : ''}`}
              onClick={() => { setRuleTypeFilter(k); loadRules(k); }}
            >
              {GOVERNANCE_RULE_TYPE_LABELS[k]}
            </button>
          ))}
        </div>
        <Space>
          <Button icon={<ReloadOutlined />} onClick={() => loadRules(ruleTypeFilter)} loading={rulesLoading}>刷新</Button>
          <Button icon={<QuestionCircleOutlined />} onClick={() => setHelpOpen(true)}>配置说明</Button>
          <Button type="primary" icon={<PlusOutlined />} onClick={() => { setEditingRule(null); setRuleModalOpen(true); }}>
            新增规则
          </Button>
        </Space>
      </div>

      <div className="section-card">
        <div className="section-card-header">
          <div className="section-card-title">治理规则列表</div>
          <span className="page-subtitle">共 {rules.length} 条</span>
        </div>
        <div className="section-card-body">
          {rulesLoading ? (
            <div className="loading-state"><div className="loading-spinner" /><div className="loading-text">加载规则…</div></div>
          ) : rules.length === 0 ? (
            <div className="empty-state-v2">
              <div className="empty-title">暂无治理规则</div>
              <div className="empty-desc">可新增清洗 / 去重 / 术语统一 / 校验 / 文档生命周期 / 文档质量 / QA质量规则。</div>
            </div>
          ) : (
            <table className="data-table">
              <thead>
                <tr>
                  <th>名称</th>
                  <th>类型</th>
                  <th>版本</th>
                  <th>启用状态</th>
                  <th>更新时间</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                {rules.map((r) => (
                  <tr key={r.id}>
                    <td className="font-medium">{r.name}</td>
                    <td><span className="tag-pill primary">{GOVERNANCE_RULE_TYPE_LABELS[r.rule_type] || r.rule_type}</span></td>
                    <td className="font-mono">v{r.version}</td>
                    <td>
                      <span className={`pill-status ${r.enabled ? 'success' : 'muted'}`}>{r.enabled ? '已启用' : '已停用'}</span>
                    </td>
                    <td className="text-sm text-tertiary">{fmtTime(r.updated_at, 'YYYY-MM-DD HH:mm')}</td>
                    <td>
                      <button
                        type="button"
                        className="btn-text"
                        onClick={() => { setEditingRule(r); setRuleModalOpen(true); }}
                      >
                        <EditOutlined /> 编辑
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      </div>
    </div>
  );

  // ===== 渲染：质量分看板 =====
  const renderQuality = () => {
    const highEdge = activeThresholds?.quality_high_threshold;
    const mediumEdge = activeThresholds?.quality_medium_threshold;
    const totalBucket = quality
      ? (quality.buckets.high_ge_0_9 + quality.buckets.medium_0_6_0_9 + quality.buckets.low_lt_0_6 + quality.buckets.none)
      : 0;
    const bucketRows = quality
      ? [
          { key: 'high', label: `高 ≥ ${highEdge ?? '-'}`, count: quality.buckets.high_ge_0_9, color: 'var(--status-success)' },
          { key: 'medium', label: `中 ${mediumEdge ?? '-'} ~ ${highEdge ?? '-'}`, count: quality.buckets.medium_0_6_0_9, color: 'var(--status-warning)' },
          { key: 'low', label: `低 < ${mediumEdge ?? '-'}`, count: quality.buckets.low_lt_0_6, color: 'var(--status-error)' },
          { key: 'none', label: '无质量分', count: quality.buckets.none, color: 'var(--text-tertiary)' },
        ]
      : [];
    return (
      <div className="config-stack">
        <div className="config-card">
          <div className="config-card-title">
            质量分看板
            <span className="page-subtitle" style={{ fontWeight: 'var(--font-normal)' }}>
              分档边界取自治理阈值（高 ≥ {highEdge ?? '-'} / 中 ≥ {mediumEdge ?? '-'}），非硬编码
            </span>
            <Button size="small" icon={<ReloadOutlined />} onClick={loadQuality} loading={qualityLoading} style={{ marginLeft: 'auto' }}>
              刷新
            </Button>
          </div>
          {qualityLoading && !quality ? (
            <div className="loading-state"><div className="loading-spinner" /><div className="loading-text">加载质量分…</div></div>
          ) : !quality ? (
            <div className="empty-state-v2">
              <div className="empty-title">暂无质量分数据</div>
              <div className="empty-desc">完成加工批次并生成血缘记录后，此处按质量分档聚合展示。</div>
            </div>
          ) : (
            <>
              <div className="metric-grid" style={{ marginBottom: 'var(--space-4)' }}>
                <div className="stat-card">
                  <div className="stat-card-label">总运行数</div>
                  <div className="stat-card-value">{quality.total_runs}</div>
                </div>
                <div className="stat-card">
                  <div className="stat-card-label">平均质量分</div>
                  <div className="stat-card-value">
                    {quality.avg_quality_score != null ? (quality.avg_quality_score * 100).toFixed(1) : '—'}
                    {quality.avg_quality_score != null && <span className="stat-card-unit">%</span>}
                  </div>
                </div>
              </div>

              <div className="bar-chart">
                {bucketRows.map((b) => {
                  const pct = totalBucket ? Math.round((b.count / totalBucket) * 100) : 0;
                  return (
                    <div className="bar-chart-row" key={b.key}>
                      <span className="bar-chart-label">{b.label}</span>
                      <div className="bar-chart-track">
                        <div className="bar-chart-fill" style={{ width: `${pct}%`, background: b.color }} />
                      </div>
                      <span className="bar-chart-value">
                        <span className="count">{b.count}</span>
                        <span className="pct">{pct}%</span>
                      </span>
                    </div>
                  );
                })}
              </div>
            </>
          )}
        </div>

        {quality && (
          <div className="section-card">
            <div className="section-card-header"><div className="section-card-title">按来源类型分布</div></div>
            <div className="section-card-body">
              {quality.by_source_type.length === 0 ? (
                <div className="empty-state-v2"><div className="empty-desc">暂无来源分布数据</div></div>
              ) : (
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>来源类型</th>
                      <th>记录数</th>
                      <th>平均质量分</th>
                    </tr>
                  </thead>
                  <tbody>
                    {quality.by_source_type.map((s) => (
                      <tr key={s.source_type}>
                        <td className="font-medium">{s.source_type || '-'}</td>
                        <td className="font-mono">{s.count}</td>
                        <td className="font-mono">
                          {s.avg_quality_score != null ? `${(s.avg_quality_score * 100).toFixed(1)}%` : '-'}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>
          </div>
        )}
      </div>
    );
  };

  return (
    <div>
      <div className="settings-page-header">
        <div>
          <h1 className="page-title">质量与规则</h1>
          <div className="page-subtitle">治理阈值配置 · 治理规则版本化 · 质量分看板（口径与阈值同源，边界不硬编码）</div>
        </div>
        <div className="page-actions">
          <Tooltip title="重新读取阈值 / 规则 / 质量分">
            <Button icon={<ReloadOutlined />} onClick={() => { loadThresholds(); loadRules(ruleTypeFilter); loadQuality(); }}>
              刷新
            </Button>
          </Tooltip>
        </div>
      </div>

      <Tabs
        activeKey={tab}
        onChange={setTab}
        items={[
          { key: 'thresholds', label: '治理阈值配置', children: renderThresholds() },
          { key: 'rules', label: '治理规则', children: renderRules() },
          { key: 'quality', label: '质量分看板', children: renderQuality() },
        ]}
      />

      <RuleConfigModal
        open={ruleModalOpen}
        rule={editingRule}
        onClose={() => { setRuleModalOpen(false); setEditingRule(null); }}
        onSaved={() => loadRules(ruleTypeFilter)}
      />
      <RuleConfigHelpModal open={helpOpen} onClose={() => setHelpOpen(false)} />
    </div>
  );
}
