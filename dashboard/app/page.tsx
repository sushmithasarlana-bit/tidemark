import Link from "next/link";
import Logo from "@/components/Logo";
import ThemeToggle from "@/components/ThemeToggle";
import { IconLock } from "@/components/Icons";

export const dynamic = "force-dynamic";

export default function Home() {
  return (
    <main className="landing">
      <section className="landing-l">
        <div style={{ display: "flex", alignItems: "center", gap: 12, color: "var(--ink)" }}><Logo size={44} /><span className="eyebrow">Tidemark Fund · 12 client accounts</span></div>
        <div>
          <h1>Tidemark</h1>
          <div className="tag" style={{ marginTop: 12 }}>News-to-trade engine, paper account</div>
        </div>
        <p>Tidemark reads company news and filings, decides whether a specific event justifies a trade, and places it on a paper account: real prices, no real money.</p>
        <div className="faint small" style={{ display: "flex", alignItems: "center", gap: 10 }}><ThemeToggle /><span>Press <span className="kbd">⌘</span> <span className="kbd">K</span> to jump anywhere</span></div>
      </section>
      <section className="landing-r" aria-label="Choose a view">
        <Link href="/console" className="role">
          <span className="who">Operator</span>
          <h2>Console</h2>
          <p>The full-detail desk: every trade&rsquo;s evidence, the rules in force, sources, costs and operations.</p>
          <span className="go">Open the console →</span>
        </Link>
        <Link href="/summary" className="role">
          <span className="who">Principal</span>
          <h2>Summary</h2>
          <p>One screen, plain numbers: where the portfolio stands and how many trades are done.</p>
          <span className="go">Open the summary →</span>
        </Link>
        <div className="role-note"><IconLock /><span>Each client has a private statement link of the form <span className="mono">/client/&lt;token&gt;</span>, sent by the fund. There is no public list of clients.</span></div>
      </section>
    </main>
  );
}
