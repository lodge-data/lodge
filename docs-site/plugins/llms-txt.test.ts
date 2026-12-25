import assert from 'node:assert/strict';
import {test} from 'node:test';

import {llmsTxt, markdownPath, sections, toMarkdown, type DocPage} from './llms-txt.ts';

const page = (id: string, permalink: string, title = id, description = ''): DocPage => ({
  id,
  title,
  description,
  source: `@site/../docs/${id}.md`,
  permalink,
});

test('markdownPath puts .md next to the HTML route', () => {
  assert.equal(markdownPath('/capabilities/ontology'), '/capabilities/ontology.md');
  assert.equal(markdownPath('/capabilities/ontology/'), '/capabilities/ontology.md');
  assert.equal(markdownPath('/'), '/index.md');
});

test('toMarkdown strips frontmatter and imports and flattens components', () => {
  const raw = [
    '---',
    'title: Governance',
    '---',
    "import Screenshot from '@site/src/components/Screenshot';",
    '',
    'Intro.',
    '',
    '<Screenshot src="/img/a.png" caption="The audit log" />',
    '',
    '<VideoEmbed src="abc123" title="Branch walkthrough" />',
  ].join('\n');
  const out = toMarkdown(raw, page('governance', '/governance', 'Governance'), '/docs/governance.md', () => null);
  assert.equal(
    out,
    '# Governance\n\nIntro.\n\n*Screenshot: The audit log*\n\n[Video: Branch walkthrough](https://www.youtube.com/watch?v=abc123)\n',
  );
});

test('toMarkdown rewrites relative doc links and keeps code fences byte for byte', () => {
  const raw = '# Title\n\nSee [branches](../branches.md#merge).\n\n```ts\nimport x from "@site/x";\n<Thing a="b" />\n```\n';
  const linkFor = (file: string) => (file === '/docs/branches.md' ? 'https://docs.example/branches.md' : null);
  const out = toMarkdown(raw, page('a', '/guide/a'), '/docs/guide/a.md', linkFor);
  assert.match(out, /\[branches\]\(https:\/\/docs\.example\/branches\.md#merge\)/);
  assert.match(out, /```ts\nimport x from "@site\/x";\n<Thing a="b" \/>\n```/);
  assert.ok(!out.startsWith('# a'), 'an existing H1 is kept, not doubled');
});

test('toMarkdown leaves unknown relative links alone', () => {
  const out = toMarkdown('# T\n\n[gone](./gone.md)\n', page('t', '/t'), '/docs/t.md', () => null);
  assert.match(out, /\[gone\]\(\.\/gone\.md\)/);
});

test('sections follow the sidebar and collect unlisted pages last', () => {
  const docs = [page('overview', '/'), page('cat-index', '/cat'), page('one', '/cat/one'), page('stray', '/stray')];
  const sidebar = [
    {type: 'doc', id: 'overview'},
    {type: 'category', label: 'Category', link: {type: 'doc', id: 'cat-index'}, items: [{type: 'doc', id: 'one'}, {type: 'doc', id: 'one'}]},
  ];
  const result = sections(docs, sidebar);
  assert.deepEqual(
    result.map((s) => [s.title, s.pages.map((p) => p.id)]),
    [
      ['Overview', ['overview']],
      ['Category', ['cat-index', 'one']],
      ['More pages', ['stray']],
    ],
  );
});

test('llmsTxt links each page to its Markdown with its description', () => {
  const text = llmsTxt('https://docs.example', [
    {title: 'Overview', pages: [page('a', '/a', 'A', 'About A'), page('b', '/b', 'B', 'B')]},
  ]);
  assert.match(text, /^# Lodge documentation\n\n> /);
  assert.match(text, /- \[A\]\(https:\/\/docs\.example\/a\.md\): About A/);
  assert.match(text, /- \[B\]\(https:\/\/docs\.example\/b\.md\)\n/);
});
