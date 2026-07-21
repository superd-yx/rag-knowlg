// SSE 客户端工具（支持 Authorization 头）
// EventSource 不支持自定义头，必须用 fetch + getReader 解析（复用 chat/page.tsx 模式）

export interface SSEEvent {
  event: string; // event: 行的值（默认 'message'）
  data: string; // data: 行的值（多行拼接）
}

/**
 * 创建 SSE 异步迭代器
 * @param url 完整 URL
 * @param token JWT
 * @param signal 取消信号
 */
export async function* createSSEStream(
  url: string,
  token: string,
  signal?: AbortSignal,
): AsyncGenerator<SSEEvent> {
  const response = await fetch(url, {
    method: 'GET',
    headers: {
      Authorization: `Bearer ${token}`,
      Accept: 'text/event-stream',
    },
    signal,
  });
  if (!response.ok) throw new Error(`SSE 连接失败: ${response.status}`);
  const reader = response.body?.getReader();
  if (!reader) throw new Error('Response body is not readable');
  const decoder = new TextDecoder();
  let buffer = '';
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    // SSE 事件以 \n\n 分隔
    const events = buffer.split('\n\n');
    buffer = events.pop() || '';
    for (const rawEvent of events) {
      const lines = rawEvent.split('\n');
      let event = 'message';
      let data = '';
      for (const line of lines) {
        if (line.startsWith('event: ')) event = line.slice(7);
        else if (line.startsWith('data: ')) data += line.slice(6);
      }
      yield { event, data };
    }
  }
}

/**
 * 创建带自动重连的 SSE 订阅
 * @param url 完整 URL
 * @param token JWT
 * @param onEvent 事件回调
 * @param onStatus 状态回调（connected/disconnected/error）
 * @returns 取消订阅函数
 */
export function subscribeSSE(
  url: string,
  token: string,
  onEvent: (e: SSEEvent) => void,
  onStatus?: (status: 'connected' | 'disconnected' | 'error', err?: Error) => void,
): () => void {
  const controller = new AbortController();
  let retryCount = 0;
  let closed = false;
  let reconnectTimer: ReturnType<typeof setTimeout> | null = null;

  const connect = async () => {
    if (closed) return;
    try {
      onStatus?.('connected');
      for await (const e of createSSEStream(url, token, controller.signal)) {
        if (closed) break;
        onEvent(e);
      }
      if (!closed) {
        onStatus?.('disconnected');
        // 自动重连（指数退避，最多 5 次）
        if (retryCount < 5) {
          retryCount++;
          const delay = Math.min(1000 * 2 ** retryCount, 30000);
          reconnectTimer = setTimeout(connect, delay);
        }
      }
    } catch (err: any) {
      if (closed) return;
      // AbortError 不算错误
      if (err?.name === 'AbortError') return;
      onStatus?.('error', err);
      if (retryCount < 5) {
        retryCount++;
        const delay = Math.min(1000 * 2 ** retryCount, 30000);
        reconnectTimer = setTimeout(connect, delay);
      }
    }
  };

  connect();

  return () => {
    closed = true;
    controller.abort();
    if (reconnectTimer) clearTimeout(reconnectTimer);
  };
}
