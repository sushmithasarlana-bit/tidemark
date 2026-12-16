import Link from "next/link";
import EmptyState from "@/components/EmptyState";

export default function NotFound() {
  return (
    <main className="sheet" style={{ minHeight: "70vh", alignContent: "center" }}>
      <div className="card">
        <EmptyState kind="wave" title="We could not find that page">If you were sent a private client link, check that it was copied in full.</EmptyState>
        <div style={{ display: "flex", justifyContent: "center" }}><Link className="btn" href="/">Back to the start</Link></div>
      </div>
    </main>
  );
}
