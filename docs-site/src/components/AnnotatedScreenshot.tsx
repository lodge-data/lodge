import type {CSSProperties} from 'react';

import styles from './AnnotatedScreenshot.module.css';

export interface ScreenshotCallout {
  label: string;
  x: number;
  y: number;
  width: number;
  height: number;
}

interface AnnotatedScreenshotProps {
  src: string;
  alt: string;
  caption: string;
  callouts: ScreenshotCallout[];
  width?: number;
}

function percent(value: number): string {
  return `${value}%`;
}

export default function AnnotatedScreenshot({
  src,
  alt,
  caption,
  callouts,
  width,
}: AnnotatedScreenshotProps) {
  return (
    <figure className={styles.figure} style={{maxWidth: width}}>
      <a className={styles.viewport} href={src} target="_blank" rel="noreferrer" aria-label={`Open full-size screenshot: ${alt}`}>
        <img className={styles.image} src={src} alt={alt} loading="lazy" />
        {callouts.map((callout, index) => {
          const style = {
            '--callout-x': percent(callout.x),
            '--callout-y': percent(callout.y),
            '--callout-width': percent(callout.width),
            '--callout-height': percent(callout.height),
          } as CSSProperties;
          return (
            <span
              aria-hidden="true"
              className={styles.callout}
              key={`${callout.label}-${index}`}
              style={style}>
              <span className={styles.number}>{index + 1}</span>
            </span>
          );
        })}
      </a>
      <figcaption className={styles.caption}>
        <span className={styles.key}>
          {callouts.map((callout, index) => (
            <span className={styles.keyItem} key={`${callout.label}-${index}`}>
              <strong>{index + 1}</strong>
              {callout.label}
            </span>
          ))}
        </span>
        <span className={styles.description}>{caption}</span>
      </figcaption>
    </figure>
  );
}
