"use client";
import EmptyState from "@/components/EmptyState";

export default function Error({ reset }: { error: Error; reset: () => void }) {
  return (
    <main className="sheet" style={{ minHeight: "70vh", alignContent: "center" }}>
      <div className="card">
        <EmptyState kind="boat" title="Something slipped its mooring">This page could not be drawn. Nothing was changed on the account. Try again in a moment.</EmptyState>
        <div style={{ display: "flex", justifyContent: "center" }}><button className="btn primary" onClick={reset}>Try again</button></div>
      </div>
    </main>
  );
}
