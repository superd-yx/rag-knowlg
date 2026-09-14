'use client';
import React, { useState, useCallback, useMemo, useEffect, useRef } from 'react';
import { Select } from 'antd';
import { knowledgeApi } from '@/services/api';

// 角色中文映射（内联一份简单映射，避免依赖 UserSelect 的内部常量）
const ROLE_LABELS: Record<string, string> = {
  super_admin: '超级管理员',
  admin: '管理员',
  knowledge_manager: '知识管理员',
  approver: '审批人',
  editor: '编辑者',
  viewer: '只读用户',
  api_user: 'API用户',
};

// 简单 debounce 实现（项目无 lodash）
function debounce<T extends (...args: any[]) => void>(fn: T, delay: number): T {
  let timer: ReturnType<typeof setTimeout>;
  return ((...args: any[]) => {
    clearTimeout(timer);
    timer = setTimeout(() => fn(...args), delay);
  }) as T;
}

export interface UserMultiSelectProps {
  value?: string[];
  onChange?: (ids: string[]) => void;
  kbId?: string;  // 作用域知识库，变化时重新检索
  placeholder?: string;
  excludeIds?: string[];
  // 编辑态回填：把责任岗已有成员作为初始已选项，保证显示成员姓名而不是裸 UUID
  initialOptions?: { label: string; value: string }[];
  disabled?: boolean;
}

interface UserOption {
  label: string;
  value: string;
}

interface AvailableUser {
  id: string;
  username: string;
  display_name?: string | null;
  employee_no?: string | null;
  role: string;
}

export default function UserMultiSelect({
  value,
  onChange,
  kbId,
  placeholder = '搜索用户姓名/工号',
  excludeIds,
  initialOptions,
  disabled,
}: UserMultiSelectProps) {
  const [options, setOptions] = useState<UserOption[]>([]);
  const [loading, setLoading] = useState(false);
  // 当前关键词（用于 kbId 变化时按同一关键词重新检索）
  const keywordRef = useRef('');

  const fetchUsers = useCallback(
    (keyword: string) => {
      setLoading(true);
      knowledgeApi
        .listGroupAvailableUsers({ kb_id: kbId, keyword: keyword || undefined, limit: 20 })
        .then((resp) => {
          // 接口直接返回数组
          const users: AvailableUser[] = resp.data?.data || [];
          const nextOptions = users
            .map((u) => ({
              label: `${u.display_name || u.username}（${u.employee_no || u.username}）- ${
                ROLE_LABELS[u.role] || u.role
              }`,
              value: u.id,
            }))
            .filter((opt) => !excludeIds?.includes(opt.value));
          setOptions(nextOptions);
        })
        .catch(() => {
          setOptions([]);
        })
        .finally(() => {
          setLoading(false);
        });
    },
    [kbId, excludeIds],
  );

  const handleSearch = useCallback(
    (keyword: string) => {
      keywordRef.current = keyword;
      fetchUsers(keyword);
    },
    [fetchUsers],
  );

  const debouncedSearch = useMemo(() => debounce(handleSearch, 300), [handleSearch]);

  // kbId 变化时：清空已加载选项并重新按当前关键词检索一次
  useEffect(() => {
    setOptions([]);
    fetchUsers(keywordRef.current);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [kbId]);

  // 合并 initialOptions（编辑回填）与检索结果并去重，避免回填显示 UUID
  const mergedOptions = useMemo(() => {
    const map = new Map<string, UserOption>();
    (initialOptions || []).forEach((opt) => map.set(opt.value, opt));
    options.forEach((opt) => {
      if (!map.has(opt.value)) map.set(opt.value, opt);
    });
    return Array.from(map.values());
  }, [initialOptions, options]);

  return (
    <Select
      mode="multiple"
      showSearch
      value={value}
      placeholder={placeholder}
      filterOption={false}
      onSearch={debouncedSearch}
      onChange={onChange}
      notFoundContent={loading ? '搜索中...' : '无匹配用户'}
      options={mergedOptions}
      disabled={disabled}
      allowClear
      style={{ width: '100%' }}
    />
  );
}
