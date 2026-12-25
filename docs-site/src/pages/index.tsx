import type {ReactNode} from 'react';
import Link from '@docusaurus/Link';
import Layout from '@theme/Layout';
import styles from './index.module.css';

const capabilities = [
  ['Connect your data', '/getting-started/connect-your-data', 'Bring in files and connect the systems your team uses.'],
  ['Data Map', '/capabilities/ontology', 'See the things your work depends on and how they connect.'],
  ['AI and agents', '/capabilities/ai-and-agents', 'Ask questions, explore your data, and build with an AI helper.'],
  ['Apps', '/capabilities/applications', 'Give your team a place to see what matters and take action.'],
  ['Pipelines', '/capabilities/automation', 'Keep repeatable work and data updates moving.'],
  ['Security and governance', '/capabilities/governance', 'Manage access and follow the history behind your work.'],
];

export default function Home(): ReactNode {
  return (
    <Layout title="Lodge documentation" description="Learn what Lodge does and start using it for your work.">
      <main className={styles.home}>
        <section className={styles.hero}>
          <p className={styles.eyebrow}>Lodge documentation</p>
          <h1>Bring your data and work together.</h1>
          <p className={styles.lede}>
            Lodge connects the information your team relies on, helps you see how it fits together, and gives you
            apps and AI tools to make decisions and take action with evidence.
          </p>
          <div className={styles.actions}>
            <Link className={styles.primary} to="/getting-started/what-is-lodge">What is Lodge?</Link>
            <Link className={styles.secondary} href="https://lodgelabs.ai/use-cases">Explore use cases</Link>
          </div>
        </section>
        <section className={styles.start} aria-labelledby="start-title">
          <div>
            <p className={styles.eyebrow}>Get started</p>
            <h2 id="start-title">Choose your path.</h2>
            <p>Bring your own work to Lodge, or see an example before you begin.</p>
          </div>
          <ol>
            <li><Link to="/getting-started/set-up-lodge">Set up Lodge for your work</Link></li>
            <li><Link to="/getting-started/logistics-control">Explore Logistics Control</Link></li>
          </ol>
        </section>
        <section className={styles.capabilitySection} aria-labelledby="capability-title">
          <p className={styles.eyebrow}>Keep exploring</p>
          <h2 id="capability-title">Find what you need</h2>
          <div className={styles.cards}>
            {capabilities.map(([title, href, body]) => (
              <Link key={href} to={href} className={styles.card}>
                <h3>{title}</h3><p>{body}</p><span>Read more →</span>
              </Link>
            ))}
          </div>
        </section>
      </main>
    </Layout>
  );
}
