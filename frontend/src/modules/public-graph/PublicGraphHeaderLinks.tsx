import { defineSourceText } from "@/lib/i18n";
import { IconExternalLink } from "@tabler/icons-react";

const COMMUNITY_URL =
  "https://join.slack.com/t/lodge-6639/shared_invite/zt-44vlyswzr-Ekc_~~lwhpSOgikx7zdZcg";

interface PublicGraphHeaderLinksProps {
  promotion?: { label: string; url: string } | null;
  onPromotionClick: () => void;
  onCommunityClick: () => void;
}

export function PublicGraphHeaderLinks({
  promotion,
  onPromotionClick,
  onCommunityClick,
}: PublicGraphHeaderLinksProps) {
  return (
    <>
      {promotion && (
        <HeaderLink
          href={promotion.url}
          label={promotion.label}
          onClick={onPromotionClick}
        />
      )}
      <HeaderLink
        href={COMMUNITY_URL}
        label={defineSourceText("Community")}
        onClick={onCommunityClick}
      />
    </>
  );
}

function HeaderLink({
  href,
  label,
  onClick,
}: {
  href: string;
  label: string;
  onClick: () => void;
}) {
  return (
    <a
      href={href}
      target="_blank"
      rel="noopener noreferrer"
      onClick={onClick}
      className="mr-1 flex h-7 items-center gap-1 border border-white/15 bg-zinc-900 px-2 text-caption text-zinc-200 hover:border-cyan-400/50 hover:text-white"
    >
      {label}
      <IconExternalLink size={12} />
    </a>
  );
}
