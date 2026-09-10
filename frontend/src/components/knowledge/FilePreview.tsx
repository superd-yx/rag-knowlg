'use client';
import React, { useState, useEffect, useRef } from 'react';
import { Spin, Alert, Image, Button, Space, Typography, message } from 'antd';
import { Document, Page, pdfjs } from 'react-pdf';
import { authApi, API_BASE, knowledgeApi } from '@/services/api';
import { useAuthStore } from '@/stores';
import { DocumentAccessStatus, CLASSIFICATION_LABELS } from '@/types';

// Task 5.6: 配置 pdfjs worker（react-pdf v9 用 cdnjs）
pdfjs.GlobalWorkerOptions.workerSrc = `//cdnjs.cloudflare.com/ajax/libs/pdf.js/${pdfjs.version}/pdf.worker.min.mjs`;

const { Paragraph, Text } = Typography;

// M4: DLP 水印开关——与后端 settings.WATERMARK_ENABLED 对齐（后端关闭时前端不再叠加）
export const DLP_WATERMARK_ENABLED = true;

// M4: 生成动态水印文本：`{user 显示名} {YYYY-MM-DD HH:mm} 密级:{classification}`
export function buildWatermarkText(
  userName: string,
  classification: string,
  now: Date = new Date(),
): string {
  const pad = (n: number) => String(n).padStart(2, '0');
  const ts = `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())} ${pad(now.getHours())}:${pad(now.getMinutes())}`;
  return `${userName} ${ts} 密级:${classification}`;
}

export interface FilePreviewProps {
  fileUrl: string;       // 如 "/api/v1/knowledge/items/{id}/file"
  fileType: string | null;
  fileName: string;
  content?: string | null;  // 不支持格式时降级显示
  itemId?: string;          // 模块 A：知识条目 ID，用于访问审批
  classification?: string;  // M4: 条目密级（confidential/secret 时叠加水印；缺省回退访问状态接口返回值）
}

export default function FilePreview({ fileUrl, fileType, fileName, content, itemId, classification }: FilePreviewProps) {
  // M4: 当前登录用户（水印显示名来源）
  const currentUser = useAuthStore((s) => s.user);
  // Task 5.3: 内部状态
  const [fileToken, setFileToken] = useState<string>('');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string>('');

  // 模块 A：访问审批状态
  const [accessStatus, setAccessStatus] = useState<DocumentAccessStatus | null>(null);
  const [accessChecking, setAccessChecking] = useState(false);
  const [requestingAccess, setRequestingAccess] = useState(false);

  // PDF 状态
  const [numPages, setNumPages] = useState(0);
  const [pageNumber, setPageNumber] = useState(1);
  const [scale, setScale] = useState(1.0);

  // docx 渲染容器 + 渲染状态
  const containerRef = useRef<HTMLDivElement>(null);
  const [docxRendering, setDocxRendering] = useState(true);
  // docx 渲染/加载失败的局部错误（独立于全局 error，避免触发提前返回，便于在 docx 分支降级展示 content）
  const [docxError, setDocxError] = useState<string>('');
  // PDF 加载失败的局部错误（独立于全局 error，便于在 PDF 分支降级展示 content）
  const [pdfError, setPdfError] = useState<string>('');

  // xlsx 渲染后的 HTML 表格
  const [sheetHtml, setSheetHtml] = useState<string>('');

  // txt/csv 文本内容
  const [textContent, setTextContent] = useState<string>('');

  // 模块 A：加载访问状态
  const loadAccessStatus = async () => {
    if (!itemId) return;
    setAccessChecking(true);
    try {
      const resp = await knowledgeApi.getDocumentAccessStatus(itemId);
      setAccessStatus(resp.data.data);
    } catch {
      // 静默失败：不阻塞预览
      setAccessStatus(null);
    } finally {
      setAccessChecking(false);
    }
  };

  // Task 5.1: 挂载时获取短期 token + 访问状态
  // 注意：若 fileUrl 已自带 token（审批预览场景），则跳过获取 token，直接可用
  const fileUrlHasToken = fileUrl && fileUrl.includes('?');
  useEffect(() => {
    // fileUrl 已含 query string（如 ?token=xxx）时无需再申请 token
    if (fileUrlHasToken) {
      setLoading(false);
      loadAccessStatus();
      return;
    }
    const loadToken = async () => {
      try {
        const resp = await authApi.getFileToken();
        setFileToken(resp.data.data.token);
      } catch (e) {
        setError('获取文件访问 token 失败');
      } finally {
        setLoading(false);
      }
    };
    loadToken();
    loadAccessStatus();
  }, [itemId, fileUrlHasToken]);

  // 模块 A：发起访问审批
  const handleRequestAccess = async (accessType: 'preview' | 'download') => {
    if (!itemId) return;
    setRequestingAccess(true);
    try {
      const resp = await knowledgeApi.requestDocumentAccess(itemId, accessType);
      const data = resp.data.data;
      if (data.has_token) {
        message.success('已获得访问令牌');
        loadAccessStatus();
      } else if (data.request_id) {
        message.success(`访问审批已发起，审批 ID：${data.request_id}`);
        loadAccessStatus();
      }
    } catch (err: any) {
      message.error(err.response?.data?.detail || '发起访问审批失败');
    } finally {
      setRequestingAccess(false);
    }
  };

  // Task 5.4: 构造完整 URL（拼接 API_BASE，避免相对路径在前端 host 上 404）
  // - 若 fileUrl 已含 query string（审批场景自带 token），直接拼接 API_BASE
  // - 否则追加 ?token=xxx
  const fullUrl = (() => {
    if (!fileUrl) return '';
    // fileUrl 已含 token（审批预览场景）：直接拼接 API_BASE
    if (fileUrlHasToken) {
      return `${API_BASE}${fileUrl}`;
    }
    // 常规知识库预览场景：拼接自己申请的 fileToken
    if (fileToken) {
      const sep = fileUrl.includes('?') ? '&' : '?';
      return `${API_BASE}${fileUrl}${sep}token=${encodeURIComponent(fileToken)}`;
    }
    return '';
  })();

  // 模块 A：若访问状态显示 preview 不允许且需要审批，渲染申请访问 UI
  if (accessStatus && !accessStatus.preview.allowed) {
    const cls = accessStatus.classification as keyof typeof CLASSIFICATION_LABELS;
    const clsLabel = CLASSIFICATION_LABELS[cls] || accessStatus.classification;
    const reqStatus = accessStatus.preview.request_status;
    return (
      <div style={{ padding: 24, textAlign: 'center' }}>
        <Alert
          type="warning"
          message={`该文档为「${clsLabel}」级别，需发起访问审批后方可预览`}
          showIcon
          style={{ marginBottom: 16 }}
        />
        {reqStatus === 'pending' && (
          <Alert
            type="info"
            message={`访问审批进行中（审批 ID：${accessStatus.preview.request_id || '-'}），请等待审批人处理`}
            style={{ marginBottom: 16 }}
          />
        )}
        <Space>
          <Button
            type="primary"
            loading={requestingAccess}
            disabled={reqStatus === 'pending'}
            onClick={() => handleRequestAccess('preview')}
          >
            {reqStatus === 'pending' ? '审批中' : '申请预览权限'}
          </Button>
          <Button
            loading={requestingAccess}
            disabled={reqStatus === 'pending'}
            onClick={() => handleRequestAccess('download')}
          >
            申请下载权限
          </Button>
          <Button onClick={loadAccessStatus} loading={accessChecking}>刷新状态</Button>
        </Space>
      </div>
    );
  }

  const onDocumentLoadSuccess = ({ numPages }: { numPages: number }) => setNumPages(numPages);

  // PDF: 文件切换时重置局部错误与分页状态
  useEffect(() => {
    setPdfError('');
    setNumPages(0);
    setPageNumber(1);
  }, [fileType, fullUrl]);

  // Task 5.5 docx: 动态 import docx-preview，渲染为 HTML
  // 注意：docx-preview 的 renderAsync 会把 Word 文档内容（段落、标题、表格等）渲染为 HTML
  useEffect(() => {
    if (!fullUrl || (fileType || '').toLowerCase() !== 'docx') {
      setDocxRendering(false);
      setDocxError('');
      return;
    }
    setDocxRendering(true);
    setDocxError('');
    let cancelled = false;
    fetch(fullUrl)
      .then((r) => {
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        return r.blob();
      })
      .then((blob) => {
        if (cancelled) return;
        // 验证 blob：docx 本质是 ZIP，应为非空
        if (blob.size === 0) throw new Error('文件为空');
        import('docx-preview').then(({ renderAsync }) => {
          if (cancelled || !containerRef.current) return;
          // 闭包捕获当前 container 元素引用，避免 React 重新渲染后 containerRef.current 指向新元素
          const containerEl = containerRef.current;
          // 清空容器并渲染
          containerEl.innerHTML = '';
          // docx-preview v0.3.x API: renderAsync(document, bodyContainer, styleContainer?, options?)
          // 第三个参数是 styleContainer (HTMLElement)，传 null 表示使用 bodyContainer
          // 第四个参数才是 options
          const opts = {
            className: 'docx-content',
            inWrapper: true,
            ignoreWidth: false,
            ignoreHeight: false,
            breakPages: true,
          } as any;
          renderAsync(blob, containerEl, containerEl, opts).then(() => {
            setDocxRendering(false);
          }).catch((err) => {
            // docx-preview 的异步任务（如嵌入字体加载、编号图片加载）可能失败并 reject，
            // 但同步渲染部分（段落、标题、表格）通常已成功完成。
            // 仅当容器中无任何渲染内容时才视为真正失败。
            const hasContent = containerEl && containerEl.children.length > 0;
            console.warn('docx renderAsync rejected (hasContent=' + hasContent + '):', err?.message || err, err?.stack || '');
            if (hasContent) {
              setDocxRendering(false);
            } else {
              setDocxError(`Word 文档渲染失败: ${err?.message || err}`);
              setDocxRendering(false);
            }
          });
        }).catch((err) => {
          console.error('docx-preview 模块加载失败:', err);
          setDocxError('docx-preview 模块加载失败');
          setDocxRendering(false);
        });
      })
      .catch((err) => {
        console.error('docx 文件加载失败:', err);
        setDocxError(`Word 文件加载失败: ${err?.message || err}`);
        setDocxRendering(false);
      });
    return () => { cancelled = true; };
  }, [fileType, fullUrl]);

  // Task 5.5 xlsx: 动态 import xlsx，渲染为 HTML 表格
  useEffect(() => {
    if (!fullUrl || (fileType || '').toLowerCase() !== 'xlsx') return;
    fetch(fullUrl)
      .then((r) => r.arrayBuffer())
      .then((buf) => {
        import('xlsx').then((XLSX) => {
          const wb = XLSX.read(buf, { type: 'array' });
          // 渲染所有 sheet
          const sheetsHtml = wb.SheetNames.map((name: string) => {
            const html = XLSX.utils.sheet_to_html(wb.Sheets[name], { id: name });
            return `<h4 style="margin: 12px 0 6px; color: #1677ff;">工作表：${name}</h4>${html}`;
          }).join('');
          setSheetHtml(sheetsHtml);
        });
      })
      .catch(() => setError('Excel 文件加载失败'));
  }, [fileType, fullUrl]);

  // Task 5.5 txt/csv: fetch 文本内容
  useEffect(() => {
    if (!fullUrl) return;
    const ft = (fileType || '').toLowerCase();
    if (ft !== 'txt' && ft !== 'csv' && ft !== 'json') return;
    fetch(fullUrl)
      .then((r) => r.text())
      .then((text) => setTextContent(text))
      .catch(() => setError('文本文件加载失败'));
  }, [fileType, fullUrl]);

  // Task 5.5: loading / error 状态
  // 注意：若 fullUrl 已就绪（审批场景 fileUrl 自带 token），即使 loading=true 也继续渲染，
  // 确保 docx/xlsx 等格式的容器 ref 能挂载，useEffect 才能正确触发渲染
  if (loading && !fullUrl) {
    return <Spin />;
  }
  if (error) {
    return <Alert type="error" message={error} />;
  }
  if (!fullUrl) {
    return <Alert type="warning" message="无法获取文件访问地址" />;
  }

  // 归一化 file_type 用于分支判断
  const ft = (fileType || '').toLowerCase();

  // M4: 动态水印——confidential/secret 且水印开关开启时叠加（显示名 + 时间 + 密级）
  // 开关优先取访问状态接口运行时下发值（settings.WATERMARK_ENABLED），
  // 接口未返回时回退前端常量 DLP_WATERMARK_ENABLED（默认开启，兼容旧后端）
  const effectiveClassification = classification || accessStatus?.classification || '';
  const watermarkEnabled = (accessStatus?.watermark_enabled ?? DLP_WATERMARK_ENABLED)
    && (effectiveClassification === 'confidential' || effectiveClassification === 'secret');
  const watermarkText = watermarkEnabled && currentUser
    ? buildWatermarkText(currentUser.display_name || currentUser.username || '', effectiveClassification)
    : '';
  // 平铺斜向水印层（SVG data URI + background-repeat，覆盖整个预览区）
  const watermarkLayer = watermarkText ? (
    <div
      aria-hidden
      style={{
        position: 'absolute',
        inset: 0,
        zIndex: 10,
        pointerEvents: 'none',
        overflow: 'hidden',
        backgroundImage: `url("data:image/svg+xml;utf8,${encodeURIComponent(
          `<svg xmlns="http://www.w3.org/2000/svg" width="360" height="240"><text x="180" y="120" fill="rgba(0,0,0,0.10)" font-size="16" font-family="sans-serif" text-anchor="middle" transform="rotate(-30 180 120)">${watermarkText}</text></svg>`,
        )}")`,
        backgroundRepeat: 'repeat',
        backgroundSize: '360px 240px',
      }}
    />
  ) : null;

  // Task 5.5: 分支渲染（按 file_type）
  let contentNode: React.ReactNode;
  if (ft === 'png' || ft === 'jpg' || ft === 'jpeg' || ft === 'gif' || ft === 'webp') {
    contentNode = <Image src={fullUrl} alt={fileName} preview={{}} />;
  } else if (ft === 'pdf') {
    contentNode = (
      <div>
        {pdfError && content && (
          <Alert
            type="warning"
            message="PDF 在线渲染失败，以下为解析后文本"
            description={pdfError}
            style={{ marginBottom: 12 }}
          />
        )}
        {pdfError && content ? (
          <Paragraph style={{ whiteSpace: 'pre-wrap' }}>{content}</Paragraph>
        ) : (
          <>
            <Space style={{ marginBottom: 12 }} align="center">
              <Button
                size="small"
                disabled={pageNumber <= 1}
                onClick={() => setPageNumber((p) => Math.max(1, p - 1))}
              >
                上一页
              </Button>
              <Text>
                第 {pageNumber} / {numPages || '?'} 页
              </Text>
              <Button
                size="small"
                disabled={numPages > 0 && pageNumber >= numPages}
                onClick={() => setPageNumber((p) => (numPages > 0 ? Math.min(numPages, p + 1) : p + 1))}
              >
                下一页
              </Button>
              <Button size="small" onClick={() => setScale((s) => Math.max(0.5, +(s - 0.2).toFixed(1)))}>
                缩小
              </Button>
              <Text>{(scale * 100).toFixed(0)}%</Text>
              <Button size="small" onClick={() => setScale((s) => Math.min(3.0, +(s + 0.2).toFixed(1)))}>
                放大
              </Button>
            </Space>
            <div
              style={{
                overflow: 'auto',
                maxHeight: 600,
                background: '#fff',
                padding: 8,
                border: '1px solid #f0f0f0',
                borderRadius: 4,
                display: 'flex',
                justifyContent: 'center',
              }}
            >
              <Document
                file={fullUrl}
                onLoadSuccess={onDocumentLoadSuccess}
                onLoadError={(err) => {
                  console.error('PDF 加载失败:', err);
                  setPdfError(`PDF 加载失败: ${err?.message || err}`);
                }}
                loading={<Spin tip="正在加载 PDF…" />}
              >
                <Page pageNumber={pageNumber} scale={scale} />
              </Document>
            </div>
          </>
        )}
      </div>
    );
  } else if (ft === 'docx') {
    contentNode = (
      <div>
        {docxRendering && (
          <div style={{ textAlign: 'center', padding: 16 }}>
            <Spin tip="正在解析 Word 文档…" />
          </div>
        )}
        {/* docx-preview 渲染失败且存在解析后文本时，降级展示 content */}
        {docxError && content && (
          <Alert
            type="warning"
            message="Word 文档在线渲染失败，以下为解析后文本"
            description={docxError}
            style={{ marginBottom: 12 }}
          />
        )}
        {docxError && content ? (
          <Paragraph style={{ whiteSpace: 'pre-wrap' }}>{content}</Paragraph>
        ) : (
          /* docx-preview 渲染区：滚动浏览，maxHeight 控制最大高度 */
          <div
            ref={containerRef}
            style={{
              overflow: 'auto',
              maxHeight: 600,
              background: '#fff',
              padding: 8,
              border: '1px solid #f0f0f0',
              borderRadius: 4,
            }}
          />
        )}
      </div>
    );
  } else if (ft === 'xlsx') {
    contentNode = (
      <div
        style={{
          overflow: 'auto',
          maxHeight: 600,
          border: '1px solid #f0f0f0',
          borderRadius: 4,
          padding: 8,
        }}
        dangerouslySetInnerHTML={{ __html: sheetHtml }}
      />
    );
  } else if (ft === 'ppt' || ft === 'pptx') {
    // 将解析后的文本按 ## Slide N 分隔为幻灯片卡片
    const slides = (content || '').split(/\n## Slide \d+/).filter((s: string) => s.trim());
    contentNode = (
      <div style={{ maxHeight: 600, overflow: 'auto', padding: '8px 4px' }}>
        {slides.length > 0 ? (
          slides.map((slideText: string, idx: number) => {
            const lines = slideText.trim().split('\n').filter((l: string) => l.trim());
            const titleLine = lines[0] || '';
            const bodyLines = lines.slice(1);
            return (
              <div key={idx} style={{
                marginBottom: 16,
                border: '1px solid #e8e8e8',
                borderRadius: 8,
                overflow: 'hidden',
                background: '#fff',
                boxShadow: '0 1px 4px rgba(0,0,0,0.06)',
              }}>
                <div style={{
                  padding: '8px 16px',
                  background: 'linear-gradient(135deg, #1677ff 0%, #4096ff 100%)',
                  color: '#fff',
                  fontSize: 13,
                  fontWeight: 600,
                  display: 'flex',
                  alignItems: 'center',
                  gap: 8,
                }}>
                  <span style={{
                    display: 'inline-flex', alignItems: 'center', justifyContent: 'center',
                    width: 22, height: 22, borderRadius: '50%',
                    background: 'rgba(255,255,255,0.25)', fontSize: 11, fontWeight: 700,
                  }}>{idx + 1}</span>
                  {titleLine || `幻灯片 ${idx + 1}`}
                </div>
                <div style={{ padding: '12px 16px' }}>
                  {bodyLines.length > 0 ? (
                    bodyLines.map((line: string, li: number) => {
                      const isTableStart = line.includes('[表格]');
                      const isTableEnd = line.includes('[/表格]');
                      if (isTableStart || isTableEnd) {
                        return <div key={li} style={{ margin: '4px 0', color: '#999', fontSize: 12, fontStyle: 'italic' }}>{line}</div>;
                      }
                      return <div key={li} style={{ fontSize: 13, lineHeight: 1.8, color: '#333', whiteSpace: 'pre-wrap' }}>{line}</div>;
                    })
                  ) : (
                    <div style={{ color: '#999', fontSize: 13 }}>(空白幻灯片)</div>
                  )}
                </div>
              </div>
            );
          })
        ) : (
          <Alert type="info" message="PPT 内容为空或解析失败" />
        )}
      </div>
    );
  } else if (ft === 'txt' || ft === 'csv' || ft === 'json') {
    contentNode = (
      <pre
        style={{
          whiteSpace: 'pre-wrap',
          wordBreak: 'break-word',
          fontFamily: ft === 'json' ? 'monospace' : 'inherit',
          maxHeight: 600,
          overflow: 'auto',
          padding: 12,
          background: '#fafafa',
          borderRadius: 4,
          margin: 0,
        }}
      >
        {textContent}
      </pre>
    );
  } else {
    // doc / xls / 其他：降级显示解析后文本
    contentNode = (
      <div style={{ maxHeight: 600, overflow: 'auto' }}>
        <Alert
          type="info"
          message={`原文件预览暂不支持 ${ft || '此'} 格式，以下为解析后文本`}
          style={{ marginBottom: 12 }}
        />
        <Paragraph style={{ whiteSpace: 'pre-wrap' }}>{content}</Paragraph>
      </div>
    );
  }

  // M4: 统一输出——水印层叠加在预览内容之上（confidential/secret），复制/右键 best-effort 拦截
  return (
    <div
      style={{ position: 'relative' }}
      onCopy={watermarkEnabled ? (e) => e.preventDefault() : undefined}
      onContextMenu={watermarkEnabled ? (e) => e.preventDefault() : undefined}
    >
      {watermarkLayer}
      {contentNode}
    </div>
  );
}
