"use client";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { IconCosts, IconOps, IconPositions, IconReview, IconRules, IconSources, IconTrades } from "./Icons";

export const SECTIONS = [
  { href: "/console", label: "Trades", Icon: IconTrades },
  { href: "/console/positions", label: "Positions", Icon: IconPositions },
  { href: "/console/rules", label: "Rules", Icon: IconRules },
  { href: "/console/sources", label: "Sources", Icon: IconSources },
  { href: "/console/costs", label: "Costs", Icon: IconCosts },
  { href: "/console/operations", label: "Operations", Icon: IconOps },
  { href: "/console/review", label: "Review", Icon: IconReview },
] as const;

function useActive() {
  const path = usePathname() || "";
  return (href: string) => (href === "/console" ? path === "/console" : path === href || path.startsWith(href + "/"));
}

export function SideNav() {
  const active = useActive();
  return (
    <nav className="nav" aria-label="Console sections">
      {SECTIONS.map(({ href, label, Icon }) => (
        <Link key={href} href={href} aria-current={active(href) ? "page" : undefined}><Icon />{label}</Link>
      ))}
    </nav>
  );
}

export function TabBar() {
  const active = useActive();
  return (
    <nav className="tabbar noprint" aria-label="Console sections">
      {SECTIONS.map(({ href, label, Icon }) => (
        <Link key={href} href={href} aria-current={active(href) ? "page" : undefined}><Icon /><span>{label}</span></Link>
      ))}
    </nav>
  );
}
