import Link from "next/link";
import { Suspense } from "react";
import Logo from "@/components/Logo";
import LiveRefresh from "@/components/LiveRefresh";
import ThemeToggle from "@/components/ThemeToggle";
import { SideNav, TabBar } from "@/components/ConsoleNav";
import { SideStatus, SideStatusFallback, TopStatus } from "@/components/SideStatus";

export default function ConsoleLayout({ children }: { children: React.ReactNode }) {
  return (
    <div className="shell">
      <LiveRefresh />
      <aside className="side noprint">
        <Link href="/" className="logo-row" style={{ textDecoration: "none" }}>
          <Logo size={34} />
          <span><b>Tidemark</b><small>Operator console</small></span>
        </Link>
        <SideNav />
        <div className="side-foot">
          <Suspense fallback={<SideStatusFallback />}><SideStatus /></Suspense>
          <div className="foot-actions">
            <span>Paper account · <span className="kbd">⌘K</span></span>
            <ThemeToggle />
          </div>
        </div>
      </aside>
      <div>
        <header className="topstrip noprint">
          <Link href="/" className="brandmark"><Logo size={26} />Tidemark</Link>
          <span style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <Suspense fallback={null}><TopStatus /></Suspense>
            <ThemeToggle />
          </span>
        </header>
        <main className="main">{children}</main>
      </div>
      <TabBar />
    </div>
  );
}
