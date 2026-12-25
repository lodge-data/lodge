import type {ReactNode} from 'react';
import Link from '@docusaurus/Link';
import styles from './Card.module.css';

interface CardGridProps {
  children: ReactNode;
}

export function CardGrid({children}: CardGridProps): ReactNode {
  return <div className={styles.grid}>{children}</div>;
}

interface CardProps {
  /** Internal route or external URL the card links to. */
  to: string;
  /** Eyebrow above the title (e.g. "EXAMPLE", "TUTORIAL", a category). */
  eyebrow?: string;
  /** Card heading. */
  title: string;
  /** One-paragraph description. */
  children: ReactNode;
  /** Optional duration / read-time hint shown next to the eyebrow. */
  meta?: string;
}

/**
 * A single content card — used for examples and tutorials galleries
 * but generic enough to host any link-with-description.
 */
export default function Card({
  to,
  eyebrow,
  title,
  children,
  meta,
}: CardProps): ReactNode {
  return (
    <Link to={to} className={styles.card}>
      {(eyebrow || meta) && (
        <p className={styles.eyebrowRow}>
          {eyebrow ? <span className={styles.eyebrow}>{eyebrow}</span> : null}
          {meta ? <span className={styles.meta}>{meta}</span> : null}
        </p>
      )}
      <h3 className={styles.title}>{title}</h3>
      <div className={styles.body}>{children}</div>
      <span className={styles.arrow} aria-hidden="true">
        →
      </span>
    </Link>
  );
}
