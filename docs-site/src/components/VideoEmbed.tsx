import type {ReactNode} from 'react';
import styles from './VideoEmbed.module.css';

interface VideoEmbedProps {
  /**
   * Full YouTube URL (\`https://www.youtube.com/watch?v=ID\` or
   * \`https://youtu.be/ID\`) or just the 11-character video ID.
   */
  src: string;
  /** Visible title above the video; also used for the iframe title attribute. */
  title: string;
  /** Optional one-paragraph caption rendered below the video. */
  caption?: ReactNode;
  /** Start at this timestamp in seconds (e.g. for chaptered embeds). */
  start?: number;
}

const YOUTUBE_ID_RE =
  /(?:youtu\.be\/|youtube\.com\/(?:watch\?v=|embed\/|shorts\/|live\/))([A-Za-z0-9_-]{11})/;

function resolveVideoId(src: string): string {
  if (/^[A-Za-z0-9_-]{11}$/.test(src)) return src;
  const match = src.match(YOUTUBE_ID_RE);
  if (!match) {
    throw new Error(
      `VideoEmbed: could not parse a YouTube video ID from src=${JSON.stringify(src)}`,
    );
  }
  return match[1];
}

export default function VideoEmbed({
  src,
  title,
  caption,
  start,
}: VideoEmbedProps): ReactNode {
  const videoId = resolveVideoId(src);
  const params = new URLSearchParams({rel: '0', modestbranding: '1'});
  if (start) params.set('start', String(start));
  const embedUrl = `https://www.youtube-nocookie.com/embed/${videoId}?${params}`;

  return (
    <figure className={styles.embed}>
      <div className={styles.frame}>
        <iframe
          src={embedUrl}
          title={title}
          loading="lazy"
          referrerPolicy="strict-origin-when-cross-origin"
          allow="accelerometer; autoplay; encrypted-media; gyroscope; picture-in-picture"
          allowFullScreen
        />
      </div>
      {caption ? <figcaption className={styles.caption}>{caption}</figcaption> : null}
    </figure>
  );
}
