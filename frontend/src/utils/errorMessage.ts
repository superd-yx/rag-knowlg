import { message } from 'antd';

/**
 * 安全的错误消息显示
 *
 * FastAPI 422 响应的 detail 是数组 [{type, loc, msg, input, ctx}, ...]，
 * 直接传给 message.error() 会触发 React error #31（Objects are not valid as a React child）。
 * 此函数确保只传字符串给 message.error()。
 */
export function showErrorMessage(err: any, fallback: string = '操作失败'): void {
  const detail = err?.response?.data?.detail;
  if (typeof detail === 'string') {
    message.error(detail);
  } else if (Array.isArray(detail) && detail.length > 0) {
    // FastAPI 422 验证错误，取第一条的 msg
    const first = detail[0];
    if (first?.msg) {
      message.error(first.msg);
    } else {
      message.error(fallback);
    }
  } else if (err?.errorFields) {
    // Ant Design 表单校验错误
    const firstError = err.errorFields[0]?.errors?.[0];
    message.error(firstError || fallback);
  } else if (err?.message) {
    message.error(err.message);
  } else {
    message.error(fallback);
  }
}
