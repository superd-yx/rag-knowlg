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

  // docx 渲染容器
  const containerRef = useRef<HTMLDivElement>(null);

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

  // Task 5.5 docx: 动态 import docx-preview，渲染为 HTML（避免 SSR 问题）
  useEffect(() => {
    if (fileType === 'docx' && fullUrl && containerRef.current) {
      fetch(fullUrl)
        .then((r) => r.blob())
        .then((blob) => {
          import('docx-preview').then(({ renderAsync }) => {
            if (containerRef.current) {
              renderAsync(blob, containerRef.current);
            }
          });
        })
        .catch(() => setError('Word 文件加载失败'));
    }
  }, [fileType, fullUrl]);

  // Task 5.5 xlsx: 动态 import xlsx，渲染为 HTML 表格（避免 SSR 问题）
  useEffect(() => {
    if (fileType === 'xlsx' && fullUrl) {
      fetch(fullUrl)
        .then((r) => r.arrayBuffer())
        .then((buf) => {
          import('xlsx').then((XLSX) => {
            const wb = XLSX.read(buf, { type: 'array' });
            const firstSheet = wb.SheetNames[0];
            const html = XLSX.utils.sheet_to_html(wb.Sheets[firstSheet]);
            setSheetHtml(html);
          });
        })
        .catch(() => setError('Excel 文件加载失败'));
    }
  }, [fileType, fullUrl]);

  // Task 5.5 txt/csv: fetch 文本内容
  useEffect(() => {
    if ((fileType === 'txt' || fileType === 'csv') && fullUrl) {
      fetch(fullUrl)
        .then((r) => r.text())
        .then((text) => setTextContent(text))
        .catch(() => setError('文本文件加载失败'));
    }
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
  if (ft === 'png' || ft === 'jpg' || ft === 'jpeg') {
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
        <Document file={fullUrl} onLoadSuccess={onDocumentLoadSuccess}>
          <Page pageNumber={pageNumber} scale={scale} />
        </Document>
      </div>
    );
  }

  if (ft === 'docx') {
    return <div ref={containerRef} style={{ overflow: 'auto', maxHeight: 600 }} />;
  }

  if (ft === 'xlsx') {
    return (
      <div
        style={{ overflow: 'auto', maxHeight: 600 }}
        dangerouslySetInnerHTML={{ __html: sheetHtml }}
      />
    );
  }

  if (ft === 'ppt' || ft === 'pptx') {
    return (
      <div>
        <Alert
          type="info"
          message="PPT 文件预览暂不支持在线渲染，以下为解析后文本"
          style={{ marginBottom: 12 }}
        />
        <Paragraph>{content}</Paragraph>
      </div>
    );
  }

  if (ft === 'txt' || ft === 'csv') {
    return (
      <pre
        style={{
          whiteSpace: 'pre-wrap',
          wordBreak: 'break-word',
          fontFamily: 'monospace',
          maxHeight: 600,
          overflow: 'auto',
        }}
      >
        {textContent}
      </pre>
    );
  }

  // doc / xls / 其他：降级显示解析后文本
  return (
    <div>
      <Alert
        type="info"
        message="原文件预览暂不支持此格式，以下为解析后文本"
        style={{ marginBottom: 12 }}
      />
      <Paragraph>{content}</Paragraph>
    </div>
  );
}
