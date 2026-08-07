'use client';
import React, { useState, useEffect, useCallback, useRef } from 'react';
import { Input, Modal, List, Tag, Empty, Tabs, Typography } from 'antd';
import {
  SearchOutlined, AppstoreOutlined, RobotOutlined, BookOutlined, UserOutlined,
} from '@ant-design/icons';
import { useRouter } from 'next/navigation';
import api from '@/services/api';

const { Text } = Typography;

interface SearchResult {
  type: 'skill' | 'agent' | 'knowledge' | 'user';
  id: string;
  name?: string;
  title?: string;
  username?: string;
  display_name?: string;
  description?: string;
  category?: string;
  task_type?: string;
  file_type?: string;
  status?: string;
  email?: string;
  role?: string;
}

const TYPE_CONFIG: Record<string, { icon: React.ReactNode; label: string; color: string }> = {
  skill: { icon: <AppstoreOutlined />, label: '技能', color: 'blue' },
  agent: { icon: <RobotOutlined />, label: 'Agent', color: 'purple' },
  knowledge: { icon: <BookOutlined />, label: '知识', color: 'green' },
  user: { icon: <UserOutlined />, label: '用户', color: 'orange' },
};

export default function GlobalSearch() {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState('');
  const [loading, setLoading] = useState(false);
  const [results, setResults] = useState<Record<string, SearchResult[]>>({});
  const [activeTab, setActiveTab] = useState('all');
  const inputRef = useRef<any>(null);
  const router = useRouter();

  const handleSearch = useCallback(async (q: string) => {
    if (!q.trim()) {
      setResults({});
      return;
    }
    setLoading(true);
    try {
      const resp = await api.get('/search/global', { params: { q: q.trim(), limit: 5 } });
      setResults(resp.data.data.results || {});
    } catch {
      setResults({});
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    const handler = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key === 'k') {
        e.preventDefault();
        setOpen(true);
      }
    };
    window.addEventListener('keydown', handler);
    return () => window.removeEventListener('keydown', handler);
  }, []);

  useEffect(() => {
    if (open) {
      const timer = setTimeout(() => inputRef.current?.focus(), 100);
      return () => clearTimeout(timer);
    }
  }, [open]);

  const handleClose = () => {
    setOpen(false);
    setQuery('');
    setResults({});
    setActiveTab('all');
  };

  const handleSelect = (item: SearchResult) => {
    handleClose();
    switch (item.type) {
      case 'skill':
        router.push(`/skill-market?id=${item.id}`);
        break;
      case 'agent':
        router.push(`/agent-market?id=${item.id}`);
        break;
      case 'knowledge':
        router.push(`/knowledge?id=${item.id}`);
        break;
      case 'user':
        router.push(`/admin?id=${item.id}`);
        break;
    }
  };

  const allResults: SearchResult[] = [];
  if (results.skills) allResults.push(...results.skills);
  if (results.agents) allResults.push(...results.agents);
  if (results.knowledge) allResults.push(...results.knowledge);
  if (results.users) allResults.push(...results.users);

  const totalCount = allResults.length;

  const renderItem = (item: SearchResult) => {
    const cfg = TYPE_CONFIG[item.type] || TYPE_CONFIG.skill;
    const title = item.name || item.title || item.username || '未知';
    const desc = item.description || item.email || '';
    const sub = item.category || item.task_type || item.file_type || item.role || '';

    return (
      <List.Item
        onClick={() => handleSelect(item)}
        style={{ cursor: 'pointer', padding: '8px 12px', borderRadius: 6 }}
        onMouseEnter={(e) => (e.currentTarget.style.background = '#f5f5f5')}
        onMouseLeave={(e) => (e.currentTarget.style.background = 'transparent')}
      >
        <List.Item.Meta
          avatar={<Tag color={cfg.color}>{cfg.label}</Tag>}
          title={<Text strong>{title}</Text>}
          description={
            <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
              {desc && <Text type="secondary" ellipsis style={{ maxWidth: 300 }}>{desc}</Text>}
              {sub && <Tag style={{ margin: 0 }}>{sub}</Tag>}
            </div>
          }
        />
      </List.Item>
    );
  };

  const getTabItems = () => {
    const tabs = [
      {
        key: 'all',
        label: `全部 (${totalCount})`,
        children: allResults.length > 0 ? (
          <List
            size="small"
            dataSource={allResults}
            renderItem={renderItem}
            style={{ maxHeight: 400, overflow: 'auto' }}
          />
        ) : (
          <Empty description={query ? '未找到相关结果' : '输入关键词开始搜索'} image={Empty.PRESENTED_IMAGE_SIMPLE} />
        ),
      },
    ];

    ['skills', 'agents', 'knowledge', 'users'].forEach((key) => {
      const items = results[key] || [];
      if (items.length > 0 || query) {
        tabs.push({
          key,
          label: `${TYPE_CONFIG[key.slice(0, -1)]?.label || key} (${items.length})`,
          children: items.length > 0 ? (
            <List
              size="small"
              dataSource={items}
              renderItem={renderItem}
              style={{ maxHeight: 400, overflow: 'auto' }}
            />
          ) : (
            <Empty description="无结果" image={Empty.PRESENTED_IMAGE_SIMPLE} />
          ),
        });
      }
    });

    return tabs;
  };

  return (
    <>
      <Input
        placeholder="搜索 (Ctrl+K)"
        prefix={<SearchOutlined style={{ color: '#bfbfbf' }} />}
        style={{ width: 240 }}
        onClick={() => setOpen(true)}
        readOnly
      />
      <Modal
        open={open}
        onCancel={handleClose}
        footer={null}
        width={600}
        styles={{ body: { padding: '12px 0 0' } }}
        destroyOnClose
      >
        <div style={{ padding: '0 24px 12px' }}>
          <Input
            ref={inputRef}
            placeholder="搜索技能、Agent、知识条目、用户..."
            prefix={<SearchOutlined />}
            value={query}
            onChange={(e) => {
              setQuery(e.target.value);
              handleSearch(e.target.value);
            }}
            size="large"
            allowClear
            bordered={false}
            style={{ fontSize: 16 }}
          />
        </div>
        {query && (
          <Tabs
            activeKey={activeTab}
            onChange={setActiveTab}
            items={getTabItems()}
            style={{ padding: '0 12px' }}
            size="small"
          />
        )}
      </Modal>
    </>
  );
}