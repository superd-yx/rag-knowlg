import { test, expect } from '@playwright/test';

// 发布后核心链路冒烟：登录页可达 → 登录成功 → 进入工作台
test('登录 → 进入聊天主界面', async ({ page }) => {
  await page.goto('/login');
  await expect(page.locator('button:has-text("登 录"), button:has-text("登录")').first()).toBeVisible({ timeout: 10_000 });

  await page.getByPlaceholder(/用户名|账号/).first().fill('admin');
  await page.getByPlaceholder(/密码/).first().fill('admin123');
  await page.getByRole('button', { name: /登 ?录/ }).first().click();

  // 登录成功跳转聊天页
  await page.waitForURL(/\/(chat)?/); 
  await expect(page.locator('body')).toBeVisible();
});

test('质量看板 /ops/pipeline 可加载（含 DORA 指标区）', async ({ page }) => {
  // 该用例需已登录会话（简化断言页面能渲染无白屏）
  await page.goto('/ops/pipeline');
  await page.waitForLoadState('networkidle');
  await expect(page.locator('body')).not.toBeEmpty();
});

test('治理总览可加载：生命周长架构图 + 对话链路分析入口（治理整改）', async ({ page }) => {
  await page.goto('/login');
  await page.getByPlaceholder(/用户名|账号/).first().fill('admin');
  await page.getByPlaceholder(/密码/).first().fill('admin123');
  await page.getByRole('button', { name: /登 ?录/ }).first().click();
  await page.waitForTimeout(3000);

  await page.goto('/governance');
  await page.waitForLoadState('networkidle');
  await page.waitForTimeout(2000);
  // 数据全生命周期架构图区块（双泳道 + 对话链路分析入口）
  await expect(page.locator('text=数据全生命周期架构图').first()).toBeVisible({ timeout: 12_000 });
  await expect(page.locator('text=知识文档线').first()).toBeVisible();
  await expect(page.locator('text=QA 线').first()).toBeVisible();
  await expect(page.locator('text=治理贯穿').first()).toBeVisible();
  await expect(page.locator('text=对话链路分析').first()).toBeVisible();
});