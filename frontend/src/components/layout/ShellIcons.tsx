export interface ShellIconProps {
  className?: string;
  size?: number;
  "aria-hidden"?: boolean;
}

function shellIconProps({ className, size = 24 }: ShellIconProps) {
  return {
    "aria-hidden": true,
    className,
    fill: "none",
    focusable: false,
    height: size,
    stroke: "currentColor",
    strokeLinecap: "round" as const,
    strokeLinejoin: "round" as const,
    strokeWidth: 2,
    viewBox: "0 0 24 24",
    width: size,
    xmlns: "http://www.w3.org/2000/svg",
  };
}

/** The Lodge mark, drawn inline in ``currentColor``.
 *
 * Same four strokes as ``/branding/lodge-icon.svg``, scaled from that
 * file's 512 box into this icon set's 24 box (x 0.046875). Inline
 * rather than an ``<img>`` of the branding asset because this renders
 * at 16px inside a text-coloured control: it has to inherit the
 * foreground colour in both themes, and the shipped SVGs hardcode
 * their ink (there is a separate file per theme).
 *
 * Stroke is lighter than the set's default 2 — at 16px the mark's four
 * stacked chevrons close up and read as a blob otherwise. */
export function ShellLodgeMarkIcon(props: ShellIconProps) {
  return (
    <svg {...shellIconProps(props)} strokeWidth={1.6}>
      <path d="M7.03 12.94 L7.03 19.5 L16.97 19.5 L16.97 12.94" />
      <path d="M4.88 14.72 L12 8.81 L19.13 14.72" />
      <path d="M7.78 9.84 L12 6.38 L16.22 9.84" />
      <path d="M9.56 6 L12 4.03 L14.44 6" />
    </svg>
  );
}

export function ShellBellIcon(props: ShellIconProps) {
  // Mirrors @tabler/icons-react's IconBell, which the notification panel
  // itself renders. The shell keeps its own copy so the tabler bundle stays
  // off the critical path, but the two must draw the same bell: this slot is
  // a placeholder for the lazy-loaded panel, and a different outline made the
  // icon visibly change shape the first time it was hovered.
  return (
    <svg {...shellIconProps(props)}>
      <path d="M10 5a2 2 0 1 1 4 0a7 7 0 0 1 4 6v3a4 4 0 0 0 2 3h-16a4 4 0 0 0 2 -3v-3a7 7 0 0 1 4 -6" />
      <path d="M9 17v1a3 3 0 0 0 6 0v-1" />
    </svg>
  );
}

export function ShellAlertTriangleIcon(props: ShellIconProps) {
  return (
    <svg {...shellIconProps(props)}>
      <path d="m12 3 10 18H2L12 3z" />
      <path d="M12 9v4" />
      <path d="M12 17h.01" />
    </svg>
  );
}

export function ShellArchiveIcon(props: ShellIconProps) {
  return (
    <svg {...shellIconProps(props)}>
      <path d="M5 4h14v4H5z" />
      <path d="M7 8v12h10V8" />
      <path d="M10 12h4" />
    </svg>
  );
}

export function ShellArchiveOffIcon(props: ShellIconProps) {
  return (
    <svg {...shellIconProps(props)}>
      <path d="M5 4h14v4H5z" />
      <path d="M7 8v12h10v-5" />
      <path d="M10 12h3" />
      <path d="m3 3 18 18" />
    </svg>
  );
}

export function ShellBoltIcon(props: ShellIconProps) {
  return (
    <svg {...shellIconProps(props)}>
      <path d="M13 2 4 14h7l-1 8 9-12h-7z" />
    </svg>
  );
}

export function ShellClockIcon(props: ShellIconProps) {
  return (
    <svg {...shellIconProps(props)}>
      <circle cx="12" cy="12" r="9" />
      <path d="M12 7v5l3 2" />
    </svg>
  );
}

export function ShellArrowLeftIcon(props: ShellIconProps) {
  return (
    <svg {...shellIconProps(props)}>
      <path d="M19 12H5" />
      <path d="m12 19-7-7 7-7" />
    </svg>
  );
}

export function ShellArrowDownIcon(props: ShellIconProps) {
  return (
    <svg {...shellIconProps(props)}>
      <path d="M12 5v14" />
      <path d="m19 12-7 7-7-7" />
    </svg>
  );
}

export function ShellArrowUpIcon(props: ShellIconProps) {
  return (
    <svg {...shellIconProps(props)}>
      <path d="M12 19V5" />
      <path d="m5 12 7-7 7 7" />
    </svg>
  );
}

export function ShellBookmarkPlusIcon(props: ShellIconProps) {
  return (
    <svg {...shellIconProps(props)}>
      <path d="M6 4h12v17l-6-3-6 3z" />
      <path d="M12 8v6" />
      <path d="M9 11h6" />
    </svg>
  );
}

export function ShellCategoryIcon(props: ShellIconProps) {
  return (
    <svg {...shellIconProps(props)}>
      <path d="M4 4h6v6H4z" />
      <path d="M14 4h6v6h-6z" />
      <path d="M4 14h6v6H4z" />
      <path d="M14 14h6v6h-6z" />
    </svg>
  );
}

export function ShellCheckboxIcon(props: ShellIconProps) {
  return (
    <svg {...shellIconProps(props)}>
      <path d="M4 4h16v16H4z" />
      <path d="m8 12 3 3 5-6" />
    </svg>
  );
}

export function ShellChevronDownIcon(props: ShellIconProps) {
  return (
    <svg {...shellIconProps(props)}>
      <path d="m6 9 6 6 6-6" />
    </svg>
  );
}

export function ShellCloudOffIcon(props: ShellIconProps) {
  return (
    <svg {...shellIconProps(props)}>
      <path d="M9.6 5.5a6.4 6.4 0 0 1 6.2.8 5.5 5.5 0 0 1 1.7 4.7h1a3.5 3.5 0 0 1 2.5 6" />
      <path d="M18 18H6.7A4.6 4.6 0 0 1 2 13.5 4.6 4.6 0 0 1 6.7 9a6.1 6.1 0 0 1 .7-1.6" />
      <path d="m3 3 18 18" />
    </svg>
  );
}

export function ShellDotsVerticalIcon(props: ShellIconProps) {
  return (
    <svg {...shellIconProps(props)}>
      <path d="M12 5h.01" />
      <path d="M12 12h.01" />
      <path d="M12 19h.01" />
    </svg>
  );
}

export function ShellFolderIcon(props: ShellIconProps) {
  return (
    <svg {...shellIconProps(props)}>
      <path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z" />
    </svg>
  );
}

export function ShellFileTextIcon(props: ShellIconProps) {
  return (
    <svg {...shellIconProps(props)}>
      <path d="M14 3v4a2 2 0 0 0 2 2h4" />
      <path d="M5 3h9l6 6v12H5z" />
      <path d="M9 13h6" />
      <path d="M9 17h6" />
    </svg>
  );
}

export function ShellExternalLinkIcon(props: ShellIconProps) {
  return (
    <svg {...shellIconProps(props)}>
      <path d="M14 4h6v6" />
      <path d="m10 14 10-10" />
      <path d="M20 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1h5" />
    </svg>
  );
}

export function ShellFileIcon(props: ShellIconProps) {
  return (
    <svg {...shellIconProps(props)}>
      <path d="M14 3v5a2 2 0 0 0 2 2h5" />
      <path d="M6 3h8l7 7v11H6z" />
    </svg>
  );
}

export function ShellFileSpreadsheetIcon(props: ShellIconProps) {
  return (
    <svg {...shellIconProps(props)}>
      <path d="M14 3v5a2 2 0 0 0 2 2h5" />
      <path d="M6 3h8l7 7v11H6z" />
      <path d="M9 13h9" />
      <path d="M9 17h9" />
      <path d="M12 13v8" />
    </svg>
  );
}

export function ShellLayersIntersectIcon(props: ShellIconProps) {
  return (
    <svg {...shellIconProps(props)}>
      <path d="M8 4h10a2 2 0 0 1 2 2v10" />
      <path d="M4 8h10a2 2 0 0 1 2 2v10" />
      <path d="M8 8v8h8" />
    </svg>
  );
}

export function ShellLayoutGridIcon(props: ShellIconProps) {
  return (
    <svg {...shellIconProps(props)}>
      <path d="M4 4h7v7H4z" />
      <path d="M13 4h7v7h-7z" />
      <path d="M4 13h7v7H4z" />
      <path d="M13 13h7v7h-7z" />
    </svg>
  );
}


export function ShellListIcon(props: ShellIconProps) {
  return (
    <svg {...shellIconProps(props)}>
      <path d="M8 6h13" />
      <path d="M8 12h13" />
      <path d="M8 18h13" />
      <path d="M3 6h.01" />
      <path d="M3 12h.01" />
      <path d="M3 18h.01" />
    </svg>
  );
}

export function ShellMessageIcon(props: ShellIconProps) {
  return (
    <svg {...shellIconProps(props)}>
      <path d="M4 5h16v11H8l-4 4z" />
    </svg>
  );
}

export function ShellNetworkIcon(props: ShellIconProps) {
  return (
    <svg {...shellIconProps(props)}>
      <circle cx="6" cy="7" r="3" />
      <circle cx="18" cy="7" r="3" />
      <circle cx="12" cy="18" r="3" />
      <path d="m8.2 9.4 2.4 5.2" />
      <path d="m15.8 9.4-2.4 5.2" />
      <path d="M9 7h6" />
    </svg>
  );
}

export function ShellPanelLeftCollapseIcon(props: ShellIconProps) {
  return (
    <svg {...shellIconProps(props)}>
      <path d="M4 4h16v16H4z" />
      <path d="M9 4v16" />
      <path d="m16 9-3 3 3 3" />
    </svg>
  );
}

export function ShellPanelLeftExpandIcon(props: ShellIconProps) {
  return (
    <svg {...shellIconProps(props)}>
      <path d="M4 4h16v16H4z" />
      <path d="M9 4v16" />
      <path d="m13 9 3 3-3 3" />
    </svg>
  );
}

export function ShellPaperclipIcon(props: ShellIconProps) {
  return (
    <svg {...shellIconProps(props)}>
      <path d="m21 8.5-9.5 9.5a5 5 0 0 1-7.1-7.1l9.6-9.6a3.5 3.5 0 0 1 5 5l-9.7 9.7a2 2 0 0 1-2.8-2.8L15 4.7" />
    </svg>
  );
}

export function ShellPhotoIcon(props: ShellIconProps) {
  return (
    <svg {...shellIconProps(props)}>
      <path d="M4 5h16v14H4z" />
      <circle cx="9" cy="10" r="2" />
      <path d="m4 16 4-4 4 4 3-3 5 5" />
    </svg>
  );
}

export function ShellPlayerStopIcon(props: ShellIconProps) {
  return (
    <svg {...shellIconProps(props)}>
      <path d="M7 7h10v10H7z" />
    </svg>
  );
}

export function ShellPlayerPauseIcon(props: ShellIconProps) {
  return (
    <svg {...shellIconProps(props)}>
      <path d="M8 6v12" />
      <path d="M16 6v12" />
    </svg>
  );
}

export function ShellPlayerPlayIcon(props: ShellIconProps) {
  return (
    <svg {...shellIconProps(props)}>
      <path d="M8 5v14l11-7z" />
    </svg>
  );
}

export function ShellPlusIcon(props: ShellIconProps) {
  return (
    <svg {...shellIconProps(props)}>
      <path d="M12 5v14" />
      <path d="M5 12h14" />
    </svg>
  );
}

export function ShellHomeIcon(props: ShellIconProps) {
  return (
    <svg {...shellIconProps(props)}>
      <path d="m3 11 9-8 9 8" />
      <path d="M5 10v10h14V10" />
      <path d="M10 20v-6h4v6" />
    </svg>
  );
}

export function ShellRefreshIcon(props: ShellIconProps) {
  return (
    <svg {...shellIconProps(props)}>
      <path d="M20 11a8.1 8.1 0 0 0-15.5-2" />
      <path d="M4 5v4h4" />
      <path d="M4 13a8.1 8.1 0 0 0 15.5 2" />
      <path d="M20 19v-4h-4" />
    </svg>
  );
}

/** Mirrors @tabler/icons-react's IconApps, which the Apps page uses. */
export function ShellAppsIcon(props: ShellIconProps) {
  return (
    <svg {...shellIconProps(props)}>
      <path d="M4 5a1 1 0 0 1 1 -1h4a1 1 0 0 1 1 1v4a1 1 0 0 1 -1 1h-4a1 1 0 0 1 -1 -1z" />
      <path d="M4 15a1 1 0 0 1 1 -1h4a1 1 0 0 1 1 1v4a1 1 0 0 1 -1 1h-4a1 1 0 0 1 -1 -1z" />
      <path d="M14 15a1 1 0 0 1 1 -1h4a1 1 0 0 1 1 1v4a1 1 0 0 1 -1 1h-4a1 1 0 0 1 -1 -1z" />
      <path d="M14 7h6" />
      <path d="M17 4v6" />
    </svg>
  );
}

export function ShellSearchIcon(props: ShellIconProps) {
  return (
    <svg {...shellIconProps(props)}>
      <path d="m21 21-4.3-4.3" />
      <circle cx="11" cy="11" r="7" />
    </svg>
  );
}

export function ShellSendIcon(props: ShellIconProps) {
  return (
    <svg {...shellIconProps(props)}>
      <path d="M22 2 11 13" />
      <path d="m22 2-7 20-4-9-9-4z" />
    </svg>
  );
}

export function ShellSparklesIcon(props: ShellIconProps) {
  return (
    <svg {...shellIconProps(props)}>
      <path d="M12 3 10.3 8.3 5 10l5.3 1.7L12 17l1.7-5.3L19 10l-5.3-1.7z" />
      <path d="M5 3v4" />
      <path d="M3 5h4" />
      <path d="M19 17v4" />
      <path d="M17 19h4" />
    </svg>
  );
}

export function ShellSquareIcon(props: ShellIconProps) {
  return (
    <svg {...shellIconProps(props)}>
      <path d="M4 4h16v16H4z" />
    </svg>
  );
}

export function ShellTableIcon(props: ShellIconProps) {
  return (
    <svg {...shellIconProps(props)}>
      <path d="M4 5h16v14H4z" />
      <path d="M4 10h16" />
      <path d="M10 5v14" />
    </svg>
  );
}

export function ShellTrashIcon(props: ShellIconProps) {
  return (
    <svg {...shellIconProps(props)}>
      <path d="M4 7h16" />
      <path d="M10 11v6" />
      <path d="M14 11v6" />
      <path d="M6 7l1 14h10l1-14" />
      <path d="M9 7V4h6v3" />
    </svg>
  );
}

export function ShellUserIcon(props: ShellIconProps) {
  return (
    <svg {...shellIconProps(props)}>
      <circle cx="12" cy="8" r="4" />
      <path d="M4 21a8 8 0 0 1 16 0" />
    </svg>
  );
}

export function ShellXIcon(props: ShellIconProps) {
  return (
    <svg {...shellIconProps(props)}>
      <path d="m6 6 12 12" />
      <path d="m18 6-12 12" />
    </svg>
  );
}
