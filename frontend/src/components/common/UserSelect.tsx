'use client';
import React, { useState, useCallback, useMemo } from 'react';
import { Select } from 'antd';
import { adminApi } from '@/services/api';

// 角色中文映射（与 admin/page.tsx 的 ROLE_LABELS 一致）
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

export interface UserSelectProps {
  value?: string;
  onChange?: (userId: string) => void;
  placeholder?: string;
  excludeIds?: string[];  // 排除的用户 id（如当前审批人自己）
}

interface UserOption {
  label: string;
  value: string;
}

interface SimpleUser {
  id: string;
  username: string;
  employee_no?: string | null;
  display_name?: string | null;
  role: string;
}

export default function UserSelect({
  value,
  onChange,
  placeholder = '搜索用户姓名/工号',
  excludeIds,
}: UserSelectProps) {
  const [options, setOptions] = useState<UserOption[]>([]);
  const [loading, setLoading] = useState(false);

  const handleSearch = useCallback(
    (keyword: string) => {
      if (!keyword) {
        setOptions([]);
        return;
      }
      setLoading(true);
      adminApi
        .getSimpleUsers({ keyword, limit: 20 })
        .then((resp) => {
          const users: SimpleUser[] = resp.data?.data || [];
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
    [excludeIds],
  );

  const debouncedSearch = useMemo(() => debounce(handleSearch, 300), [handleSearch]);

  return (
    <Select
      showSearch
      value={value}
      placeholder={placeholder}
      filterOption={false}
      onSearch={debouncedSearch}
      onChange={onChange}
      notFoundContent={loading ? '搜索中...' : '无匹配用户'}
      options={options}
      allowClear
    />
  );
}
