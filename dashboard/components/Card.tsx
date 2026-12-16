import EmptyState from "./EmptyState";

export default function Card({ id, title, source, error, children, className = "", action }: { id?: string; title: string; source?: string; error?: string | null; children: React.ReactNode; className?: string; action?: React.ReactNode }) {
  return (
    <section id={id} className={`card ${className}`}>
      <div className="card-head">
        <h2>{title}</h2>
        <span style={{ display: "flex", gap: 12, alignItems: "baseline" }}>
          {action}
          {source && <span className="info" title={source} tabIndex={0} aria-label={`How this is computed: ${source}`}>How is this computed?</span>}
        </span>
      </div>
      {error ? <EmptyState kind="wave" title="This section could not load">The data source did not answer ({error}). Nothing here is guessed; it will refresh on its own.</EmptyState> : children}
    </section>
  );
}
