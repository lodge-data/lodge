import type {Config} from '@docusaurus/types';
import type * as Preset from '@docusaurus/preset-classic';
import {themes as prismThemes} from 'prism-react-renderer';

import llmsTxtPlugin from './plugins/llms-txt';

const isGitHubActions = process.env.GITHUB_ACTIONS === 'true';
// baseUrl is resolved up here so headTags entries can prepend it
// when rendering absolute paths to static assets — Docusaurus does
// NOT auto-prepend baseUrl to raw href values inside headTags
// (unlike themeConfig.navbar.logo.src and the top-level `favicon`).
const baseUrl =
  process.env.DOCUSAURUS_BASE_URL ?? (isGitHubActions ? '/lodge/' : '/');

const config: Config = {
  title: 'Lodge Documentation',
  tagline: 'Connect data, build governed workflows, and operate with evidence',
  favicon: 'img/favicon.ico',

  // Same display and label fonts as the landing site.
  stylesheets: [
    {
      href: 'https://fonts.googleapis.com/css2?family=Archivo:wdth,wght@62..125,400..900&family=Azeret+Mono:wght@400;500;600;700&display=swap',
      rel: 'stylesheet',
    },
  ],
  headTags: [
    {tagName: 'link', attributes: {rel: 'preconnect', href: 'https://fonts.googleapis.com'}},
    {tagName: 'link', attributes: {rel: 'preconnect', href: 'https://fonts.gstatic.com', crossorigin: 'anonymous'}},
    // Full favicon set; the `favicon` config above sets the .ico,
    // these add the SVG (light/dark) and PNG sizes. Paths use
    // `${baseUrl}img/...` because Docusaurus does not auto-prepend
    // baseUrl to raw href values inside headTags (it does for
    // first-class config keys like `favicon` and themeConfig).
    {tagName: 'link', attributes: {rel: 'icon', type: 'image/svg+xml', href: `${baseUrl}img/favicon.svg`, media: '(prefers-color-scheme: light)'}},
    {tagName: 'link', attributes: {rel: 'icon', type: 'image/svg+xml', href: `${baseUrl}img/favicon-dark.svg`, media: '(prefers-color-scheme: dark)'}},
    {tagName: 'link', attributes: {rel: 'apple-touch-icon', href: `${baseUrl}img/apple-touch-icon.png`}},
  ],

  // The public origin, fixed here rather than read from a build variable so a stale
  // dashboard setting cannot point canonical links and the sitemap at an old host.
  url: 'https://docs.lodgelabs.ai',
  baseUrl,

  // organizationName + projectName are required by the classic preset.
  // The public documentation site deploys through Cloudflare Workers.
  organizationName: 'lodge-data',
  projectName: 'lodge',
  deploymentBranch: 'gh-pages',
  trailingSlash: false,

  onBrokenLinks: 'throw',

  i18n: {
    defaultLocale: 'en',
    locales: ['en'],
  },

  markdown: {
    hooks: {
      onBrokenMarkdownLinks: 'throw',
    },
  },

  // llms.txt, llms-full.txt and a .md copy of every page, written after the build.
  plugins: [llmsTxtPlugin],

  presets: [
    [
      'classic',
      {
        docs: {
          path: '../docs',
          routeBasePath: '/',
          sidebarPath: './sidebars.ts',
          // `include` is an allowlist: anything it matches becomes a live,
          // indexable URL even with no sidebar link, so maintainer runbooks
          // (operating/deploying/operations/**) and the per-connector
          // reference tree stay out of it entirely.
          include: [
            'README.md',
            'getting-started/**/*.md',
            'course/**/*.md',
            'walkthroughs/**/*.md',
            'how-tos/**/*.md',
            'capabilities/**/*.md',
            'recipes/**/*.md',
            'architecture-center/**/*.md',
            'admin-panel/**/*.md',
            'api/**/*.md',
            'auth/**/*.md',
            'connectors/oauth-apps.md',
            'connectors/account-access.md',
            'source-writeback.md',
            'llm-providers/**/*.md',
            'app-workspaces.md',
            'machine-telemetry-intake.md',
            'cost-controls.md',
            'interop-matrix.md',
            'email-delivery.md',
          ],
          editUrl: undefined,
          showLastUpdateAuthor: false,
          showLastUpdateTime: false,
          exclude: [
            'openapi.json',
            // Proposed access architecture and customer scenarios, not released guidance.
            'auth/data-access.md',
            // Row-level security internals (receipts, definer functions); maintainer material.
            'auth/project-read.md',
            // Internal-responder forensic workflow over /api/admin/* DR
            // endpoints; not a customer-facing surface.
            'admin-panel/incident-response.md',
            // Bootstrap curl recipes that pass OIDC client secrets and
            // passwords on the command line; platform-operator material.
            'admin-panel/tenant-provisioning.md',
            'agent-*.md',
            'architecture/**',
            'asset-kinds.md',
            'community/**',
            'development.md',
            'examples/**',
            'feature-flag-rollout.md',
            'frontend-i18n.md',
            'getting-started.md',
            'github-rulesets.md',
            'migration-rehearsal.md',
            'paper/**',
            'private-web-corpus-plan.md',
            'release-checklist.md',
            'research/**',
            'sdks/**',
            'tutorials/**',
            'workspace-capability-contract.md',
          ],
        },
        blog: false,
        theme: {
          customCss: './src/css/custom.css',
        },
      } satisfies Preset.Options,
    ],
  ],

  themeConfig: {
    colorMode: {
      defaultMode: 'dark',
      respectPrefersColorScheme: false,
      disableSwitch: true,
    },
    navbar: {
      // Title is empty; the wordmark in the logo SVG carries the
      // brand. .navbar__title is hidden in custom.css.
      title: '',
      logo: {
        alt: 'Lodge',
        src: 'img/lodge-wordmark.svg',
        srcDark: 'img/lodge-wordmark.svg',
      },
      items: [
        {
          type: 'docSidebar',
          sidebarId: 'mainSidebar',
          position: 'left',
          label: 'Docs',
        },
        {to: '/api-reference', label: 'API Reference', position: 'left'},
        {to: '/getting-started/overview', label: 'Get started', position: 'right'},
        {href: 'https://lodgelabs.ai/signup', label: 'Start free', position: 'right', className: 'docs-start-link'},
      ],
    },
    footer: {
      style: 'dark',
      logo: {
        alt: 'Lodge',
        src: 'img/lodge-wordmark.svg',
        href: '/',
        height: 32,
      },
      links: [
        {
          title: 'Get started',
          items: [
            {label: 'Create a free workspace', to: '/getting-started/create-free-workspace'},
            {label: 'Explore Logistics Control', to: '/getting-started/logistics-control'},
            {label: 'Core concepts', to: '/architecture-center/core-concepts'},
            {label: 'API reference', to: '/api-reference'},
          ],
        },
        {
          title: 'Capabilities',
          items: [
            {label: 'Data integration', to: '/capabilities/data-integration'},
            {label: 'Data Map', to: '/capabilities/ontology'},
            {label: 'AI and agents', to: '/capabilities/ai-and-agents'},
            {label: 'Pipelines', to: '/capabilities/automation'},
          ],
        },
        {
          title: 'Reference',
          items: [
            {label: 'API', to: '/capabilities/api'},
            {label: 'Security', to: '/architecture-center/security-and-isolation'},
            {label: 'Administration', to: '/capabilities/administration'},
          ],
        },
      ],
      copyright: `Copyright © ${new Date().getFullYear()} Lodge Labs, Inc.`,
    },
    prism: {
      theme: prismThemes.dracula,
      darkTheme: prismThemes.dracula,
    },
  } satisfies Preset.ThemeConfig,
};

export default config;
