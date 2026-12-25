import BrowserOnly from '@docusaurus/BrowserOnly';
import Layout from '@theme/Layout';
import useBaseUrl from '@docusaurus/useBaseUrl';
import type {ReactNode} from 'react';

function ApiReferenceBrowser(): ReactNode {
  const specUrl = useBaseUrl('/openapi.json');

  return (
    <BrowserOnly
      fallback={
        <main className="apiReferenceShell">
          <p>Loading API reference...</p>
        </main>
      }
    >
      {() => {
        const {RedocStandalone} = require('redoc');
        const styles = getComputedStyle(document.documentElement);
        const token = (name: string) => styles.getPropertyValue(name).trim();
        const background = token('--ds-paper');
        const panel = token('--ds-paper-hi');
        const ink = token('--ds-ink');
        const muted = token('--ds-ink-2');
        return (
          <RedocStandalone
            specUrl={specUrl}
            options={{
              hideDownloadButton: false,
              nativeScrollbars: true,
              expandResponses: '200,201',
              theme: {
                colors: {
                  primary: {main: ink},
                  success: {main: token('--lodge-signal')},
                  error: {main: token('--lodge-danger')},
                  gray: {50: panel, 100: panel},
                  responses: {
                    success: {color: token('--lodge-signal'), backgroundColor: panel, tabTextColor: ink},
                    error: {color: token('--lodge-danger'), backgroundColor: panel, tabTextColor: ink},
                  },
                  text: {primary: ink, secondary: muted},
                  border: {light: token('--ds-hair'), dark: token('--ds-hair-2')},
                },
                typography: {
                  fontFamily: token('--ds-f-sans'),
                  headings: {fontFamily: token('--ds-f-sans'), fontWeight: '400'},
                  code: {fontFamily: token('--ds-f-mono'), color: ink, backgroundColor: panel},
                  links: {color: ink, visited: muted, hover: ink},
                },
                sidebar: {
                  backgroundColor: background,
                  textColor: muted,
                  activeTextColor: ink,
                  groupItems: {activeBackgroundColor: panel, activeTextColor: ink},
                  level1Items: {activeBackgroundColor: panel, activeTextColor: ink},
                },
                rightPanel: {
                  backgroundColor: panel, textColor: ink,
                  servers: {overlay: {backgroundColor: panel, textColor: ink}, url: {backgroundColor: panel}},
                },
                codeBlock: {backgroundColor: panel},
                schema: {nestedBackground: panel, typeNameColor: muted, requireLabelColor: token('--lodge-danger'), arrow: {color: muted}},
                fab: {backgroundColor: ink, color: background},
              },
            }}
          />
        );
      }}
    </BrowserOnly>
  );
}

export default function ApiReference(): ReactNode {
  return (
    <Layout
      title="API Reference"
      description="Generated Lodge REST API reference from the OpenAPI specification."
      noFooter
    >
      <ApiReferenceBrowser />
    </Layout>
  );
}
