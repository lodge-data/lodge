// Writes the files AI assistants read on docs.lodgelabs.ai, after every build:
//
//   /llms.txt        the llmstxt.org index: a title, a summary, then one link
//                    per page in sidebar order, each to the page's Markdown.
//   /llms-full.txt   every page's Markdown in one file.
//   /<page>.md       each page as Markdown, next to its HTML route
//                    (/capabilities/ontology -> /capabilities/ontology.md).
//
// Pages come from the docs plugin's own loaded content, so the files list
// exactly the pages the site publishes, at the URLs it publishes them. MDX
// components become plain Markdown (a screenshot becomes its caption, a video a
// link), and relative links to other pages become absolute .md links.

import {mkdir, readFile, writeFile} from 'node:fs/promises';
import path from 'node:path';

import type {LoadContext, Plugin} from '@docusaurus/types';

export type DocPage = {
  id: string;
  title: string;
  description: string;
  source: string;
  permalink: string;
};

export type SidebarItem = {
  type: string;
  id?: string;
  label?: string;
  items?: SidebarItem[];
  link?: {type: string; id?: string};
};

export type Section = {title: string; pages: DocPage[]};

const SUMMARY =
  'How to use Lodge: connect data sources, model the business in the Data Map, build and publish apps and ' +
  'automations, run changes on branches with approvals, connect AI assistants through the MCP server, and use ' +
  'the REST API. Every page below is also available as Markdown at the same path with .md added.';

export function markdownPath(permalink: string): string {
  const trimmed = permalink.replace(/\/+$/, '');
  return `${trimmed || '/index'}.md`;
}

function attribute(attrs: string, name: string): string {
  const match = new RegExp(`${name}=(?:"([^"]*)"|'([^']*)'|\\{["']([^"']*)["']\\})`).exec(attrs);
  return match ? (match[1] ?? match[2] ?? match[3] ?? '') : '';
}

function component(name: string, attrs: string): string {
  const title = attribute(attrs, 'title');
  const caption = attribute(attrs, 'caption') || attribute(attrs, 'alt');
  if (name === 'VideoEmbed') {
    const id = attribute(attrs, 'src');
    return id ? `[Video: ${title || caption || 'walkthrough'}](https://www.youtube.com/watch?v=${id})` : '';
  }
  const text = caption || title;
  return text ? `*Screenshot: ${text}*` : '';
}

// Rewrites one stretch of Markdown that sits outside code fences.
function rewriteProse(text: string, sourceFile: string, linkFor: (file: string) => string | null): string {
  return text
    .replace(/^import\s+\w+\s+from\s+['"]@site\/[^'"]+['"];?\s*$/gm, '')
    .replace(/<([A-Z][A-Za-z]+)\b([\s\S]*?)\/>/g, (_all, name: string, attrs: string) => component(name, attrs))
    .replace(/\]\((?!https?:|mailto:|#|\/)([^)\s#]+\.mdx?)(#[^)\s]*)?\)/g, (all, target: string, hash = '') => {
      const resolved = linkFor(path.resolve(path.dirname(sourceFile), target));
      return resolved ? `](${resolved}${hash})` : all;
    });
}

export function toMarkdown(
  raw: string,
  page: DocPage,
  sourceFile: string,
  linkFor: (file: string) => string | null,
): string {
  const body = raw.replace(/^---\n[\s\S]*?\n---\n/, '');
  // Odd-numbered parts are fenced code blocks, kept byte for byte.
  const parts = body.split(/(^```[\s\S]*?^```[^\n]*$)/m);
  const text = parts
    .map((part, index) => (index % 2 ? part : rewriteProse(part, sourceFile, linkFor)))
    .join('')
    .replace(/\n{3,}/g, '\n\n')
    .trim();
  const heading = /^#\s/.test(text) ? '' : `# ${page.title}\n\n`;
  return `${heading}${text}\n`;
}

export function sections(docs: DocPage[], sidebar: SidebarItem[]): Section[] {
  const byId = new Map(docs.map((doc) => [doc.id, doc]));
  const placed = new Set<string>();
  const take = (id: string | undefined, into: DocPage[]) => {
    const doc = id ? byId.get(id) : undefined;
    if (doc && !placed.has(doc.id)) {
      placed.add(doc.id);
      into.push(doc);
    }
  };
  const walk = (items: SidebarItem[], into: DocPage[]) => {
    for (const item of items) {
      if (item.type === 'doc' || item.type === 'ref') take(item.id, into);
      if (item.type === 'category') {
        take(item.link?.id, into);
        walk(item.items ?? [], into);
      }
    }
  };
  const result: Section[] = [];
  const overview: Section = {title: 'Overview', pages: []};
  result.push(overview);
  for (const item of sidebar) {
    if (item.type === 'category') {
      const section: Section = {title: item.label ?? 'Pages', pages: []};
      walk([item], section.pages);
      result.push(section);
    } else {
      walk([item], overview.pages);
    }
  }
  const rest = docs.filter((doc) => !placed.has(doc.id)).sort((a, b) => a.permalink.localeCompare(b.permalink));
  result.push({title: 'More pages', pages: rest});
  return result.filter((section) => section.pages.length);
}

export function llmsTxt(siteUrl: string, groups: Section[]): string {
  const lines = groups.map((group) => {
    const links = group.pages.map((doc) => {
      const note = doc.description && doc.description !== doc.title ? `: ${doc.description}` : '';
      return `- [${doc.title}](${siteUrl}${markdownPath(doc.permalink)})${note}`;
    });
    return `## ${group.title}\n\n${links.join('\n')}`;
  });
  return `# Lodge documentation\n\n> ${SUMMARY}\n\n${lines.join('\n\n')}\n`;
}

type LoadedDocs = {loadedVersions: {docs: DocPage[]; sidebars: Record<string, SidebarItem[]>}[]};

export default function llmsTxtPlugin(context: LoadContext): Plugin {
  let docs: DocPage[] = [];
  let sidebar: SidebarItem[] = [];
  const siteUrl = context.siteConfig.url.replace(/\/+$/, '');
  const sourceFile = (doc: DocPage) => path.resolve(context.siteDir, doc.source.replace(/^@site\//, ''));
  return {
    name: 'lodge-llms-txt',
    async allContentLoaded({allContent}) {
      const loaded = allContent['docusaurus-plugin-content-docs']?.default as LoadedDocs | undefined;
      const version = loaded?.loadedVersions[0];
      if (!version) throw new Error('lodge-llms-txt: the docs plugin loaded no versions.');
      docs = version.docs;
      sidebar = version.sidebars.mainSidebar ?? [];
    },
    async postBuild({outDir}) {
      const bySource = new Map(docs.map((doc) => [sourceFile(doc), doc]));
      const linkFor = (file: string) => {
        const doc = bySource.get(file);
        return doc ? `${siteUrl}${markdownPath(doc.permalink)}` : null;
      };
      const groups = sections(docs, sidebar);
      const full: string[] = [];
      for (const group of groups) {
        for (const doc of group.pages) {
          const markdown = toMarkdown(await readFile(sourceFile(doc), 'utf8'), doc, sourceFile(doc), linkFor);
          const target = path.join(outDir, markdownPath(doc.permalink));
          await mkdir(path.dirname(target), {recursive: true});
          await writeFile(target, markdown);
          full.push(`<!-- ${siteUrl}${doc.permalink} -->\n${markdown}`);
        }
      }
      await writeFile(path.join(outDir, 'llms.txt'), llmsTxt(siteUrl, groups));
      await writeFile(path.join(outDir, 'llms-full.txt'), full.join('\n---\n\n'));
    },
  };
}
