const swcWrapper = require('next/dist/build/swc');
const fs = require('fs');

const files = [
  'src/app/ops/monitor-panel/page.tsx',
  'src/app/agent-market/page.tsx',
  'src/app/skill-market/page.tsx',
];

(async () => {
  for (const f of files) {
    try {
      const content = fs.readFileSync(f, 'utf-8');
      const result = await swcWrapper.transformSync(content, {
        filename: f,
        jsc: {
          parser: { syntax: 'typescript', tsx: true },
          transform: { react: { runtime: 'automatic' } },
        },
        module: { type: 'es6' },
      });
      console.log(f + ': OK');
    } catch (e) {
      console.error(f + ': ERROR');
      console.error(e.message);
    }
  }

  // Also try with Next.js default options
  console.log('\n--- With Next.js default transform options ---');
  for (const f of files) {
    try {
      const content = fs.readFileSync(f, 'utf-8');
      const result = await swcWrapper.transformSync(content, {
        filename: f,
        sourceMaps: true,
        inlineSourcesContent: false,
        isModule: true,
        swcrc: true,
      });
      console.log(f + ': OK');
    } catch (e) {
      console.error(f + ': ERROR');
      console.error(e.message);
    }
  }
})();
