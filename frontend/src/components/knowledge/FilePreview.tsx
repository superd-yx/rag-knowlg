'use client';
import React, { useState, useEffect, useRef } from 'react';
import { Spin, Alert, Image, Button, Space, Typography } from 'antd';
import { Document, Page, pdfjs } from 'react-pdf';
import { authApi } from '@/services/api';

// Task 5.6: 配置 pdfjs worker（react-pdf v9 用 cdnjs）
pdfjs.GlobalWorkerOptions.workerSrc = `//cdnjs.cloudflare.com/ajax/libs/pdf.js/${pdfjs.version}/pdf.worker.min.mjs`;

const { Paragraph } = Typography;

export interface FilePreviewProps {
  fileUrl: string;       // 如 "/api/v1/knowledge/items/{id}/file"
  fileType: string | null;
  fileName: string;
  content?: string | null;  // 不支持格式时降级显示
}

export default function FilePreview({ fileUrl, fileType, fileName, content }: FilePreviewProps) {
  // Task 5.3: 内部状态
  const [fileToken, setFileToken] = useState<string>('');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string>('');

  // PDF 状态
  const [numPages, setNumPages] = useState(0);
  const [pageNumber, setPageNumber] = useState(1);
  const [scale, setScale] = useState(1.0);

  // docx 渲染容器 + 渲染状态
  const containerRef = useRef<HTMLDivElement>(null);
  const [docxRendering, setDocxRendering] = useState(true);
  // docx 渲染/加载失败的局部错误（独立于全局 error，避免触发提前返回，便于在 docx 分支降级展示 content）
  const [docxError, setDocxError] = useState<string>('');

  // xlsx 渲染后的 HTML 表格
  const [sheetHtml, setSheetHtml] = useState<string>('');

  // txt/csv 文本内容
  const [textContent, setTextContent] = useState<string>('');

  // Task 5.1: 挂载时获取短期 token
  useEffect(() => {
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
  }, []);

  // Task 5.4: 构造完整 URL
  const fullUrl = fileToken ? `${fileUrl}?token=${encodeURIComponent(fileToken)}` : '';

  const onDocumentLoadSuccess = ({ numPages }: { numPages: number }) => setNumPages(numPages);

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
          // 清空容器并渲染
          containerRef.current.innerHTML = '';
          // docx-preview v0.3.x API: renderAsync(blob, container, options)
          // 注意：用 as any 绕过 TS 类型定义不完整的问题
          const opts = {
            className: 'docx-content',
            inWrapper: true,
            ignoreWidth: false,
            ignoreHeight: false,
            breakPages: true,
          } as any;
          renderAsync(blob, containerRef.current, opts).then(() => {
            setDocxRendering(false);
          }).catch((err) => {
            console.error('docx 渲染失败:', err);
            setDocxError(`Word 文档渲染失败: ${err?.message || err}`);
            setDocxRendering(false);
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
  if (loading) {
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

  // Task 5.5: 分支渲染（按 file_type）
  if (ft === 'png' || ft === 'jpg' || ft === 'jpeg' || ft === 'gif' || ft === 'webp') {
    return <Image src={fullUrl} alt={fileName} preview={{}} />;
  }

  if (ft === 'pdf') {
    return (
      <div>
        <Space style={{ marginBottom: 12 }}>
          <Button onClick={() => setPageNumber((p) => Math.max(1, p - 1))} disabled={pageNumber <= 1}>
            上一页
          </Button>
          <span>{pageNumber} / {numPages}</span>
          <Button
            onClick={() => setPageNumber((p) => Math.min(numPages, p + 1))}
            disabled={pageNumber >= numPages}
          >
            下一页
          </Button>
          <Button onClick={() => setScale((s) => Math.max(0.5, s - 0.2))}>-</Button>
          <span>{Math.round(scale * 100)}%</span>
          <Button onClick={() => setScale((s) => Math.min(3, s + 0.2))}>+</Button>
        </Space>
        <div style={{ maxHeight: 600, overflow: 'auto' }}>
          <Document file={fullUrl} onLoadSuccess={onDocumentLoadSuccess}>
            <Page pageNumber={pageNumber} scale={scale} />
          </Document>
        </div>
      </div>
    );
  }

  if (ft === 'docx') {
    return (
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
  }

  if (ft === 'xlsx') {
    return (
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
  }

  if (ft === 'ppt' || ft === 'pptx') {
    return (
      <div style={{ maxHeight: 600, overflow: 'auto' }}>
        <Alert
          type="info"
          message="PPT 文件预览暂不支持在线渲染，以下为解析后文本"
          style={{ marginBottom: 12 }}
        />
        <Paragraph style={{ whiteSpace: 'pre-wrap' }}>{content}</Paragraph>
      </div>
    );
  }

  if (ft === 'txt' || ft === 'csv' || ft === 'json') {
    return (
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
  }

  // doc / xls / 其他：降级显示解析后文本
  return (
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
