/** @type {import('next').NextConfig} */
const nextConfig = {
  output: 'standalone',
  transpilePackages: ['antd', '@ant-design/icons', '@ant-design/charts'],
  env: {
    NEXT_PUBLIC_API_URL: process.env.NEXT_PUBLIC_API_URL || '',
  },
  // 将动态 import 的文件预览依赖包纳入 standalone 输出
  // （docx-preview / xlsx / react-pdf 均为运行时动态 import，Next.js 默认 tracing 不识别）
  experimental: {
    outputFileTracingIncludes: {
      '/': [
        './node_modules/docx-preview/**/*',
        './node_modules/jszip/**/*',
        './node_modules/xlsx/**/*',
        './node_modules/react-pdf/**/*',
      ],
    },
  },
};

module.exports = nextConfig;
