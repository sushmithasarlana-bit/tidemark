import type { SVGProps } from "react";

const base = { viewBox: "0 0 24 24", fill: "none", stroke: "currentColor", strokeWidth: 1.7, strokeLinecap: "round", strokeLinejoin: "round", "aria-hidden": true } as const;
type P = SVGProps<SVGSVGElement>;

export const IconTrades = (p: P) => (<svg {...base} {...p}><path d="M4 17l5-5 4 4 7-8" /><path d="M15 8h5v5" /></svg>);
export const IconPositions = (p: P) => (<svg {...base} {...p}><rect x="4" y="5" width="16" height="14" rx="2.5" /><path d="M4 10h16M9 10v9" /></svg>);
export const IconRules = (p: P) => (<svg {...base} {...p}><path d="M6 4h9l3 3v13H6z" /><path d="M9 11h6M9 14.5h6M9 8h3" /></svg>);
export const IconSources = (p: P) => (<svg {...base} {...p}><path d="M5 5h14v4H5zM5 11h14v4H5zM5 17h9v2H5z" /></svg>);
export const IconCosts = (p: P) => (<svg {...base} {...p}><circle cx="12" cy="12" r="8" /><path d="M14.5 9.2c-.6-.8-1.5-1.2-2.6-1.2-1.4 0-2.4.7-2.4 1.8 0 2.7 5.2 1.2 5.2 4 0 1.1-1.1 1.9-2.6 1.9-1.2 0-2.2-.5-2.8-1.4M12 6.5V8M12 16v1.5" /></svg>);
export const IconOps = (p: P) => (<svg {...base} {...p}><path d="M3 12h4l2.5-6 4 12L16 12h5" /></svg>);
export const IconReview = (p: P) => (<svg {...base} {...p}><path d="M7 4h8l3 3v13H7z" /><path d="M10 14l2 2 3.5-4" /></svg>);
export const IconSun = (p: P) => (<svg {...base} {...p}><circle cx="12" cy="12" r="4" /><path d="M12 3v2M12 19v2M3 12h2M19 12h2M5.6 5.6 7 7M17 17l1.4 1.4M5.6 18.4 7 17M17 7l1.4-1.4" /></svg>);
export const IconMoon = (p: P) => (<svg {...base} {...p}><path d="M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5z" /></svg>);
export const IconChevron = (p: P) => (<svg {...base} {...p}><path d="m6 9 6 6 6-6" /></svg>);
export const IconCheck = (p: P) => (<svg {...base} strokeWidth={2.4} {...p}><path d="m5 12.5 4.5 4.5L19 7.5" /></svg>);
export const IconCross = (p: P) => (<svg {...base} strokeWidth={2.4} {...p}><path d="M6 6l12 12M18 6 6 18" /></svg>);
export const IconLock = (p: P) => (<svg {...base} {...p}><rect x="5" y="11" width="14" height="9" rx="2.5" /><path d="M8 11V8a4 4 0 0 1 8 0v3" /></svg>);
export const IconPrint = (p: P) => (<svg {...base} {...p}><path d="M7 9V4h10v5M7 17H5a1.5 1.5 0 0 1-1.5-1.5v-5A1.5 1.5 0 0 1 5 9h14a1.5 1.5 0 0 1 1.5 1.5v5A1.5 1.5 0 0 1 19 17h-2" /><rect x="7" y="14" width="10" height="6" rx="1" /></svg>);
