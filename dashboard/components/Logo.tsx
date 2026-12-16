/** Tidemark monogram: a "T" standing above a wavy tide line. */
export default function Logo({ size = 30, title = "Tidemark" }: { size?: number; title?: string }) {
  return (
    <svg width={size} height={size} viewBox="0 0 32 32" fill="none" role="img" aria-label={title} xmlns="http://www.w3.org/2000/svg">
      <path d="M7 6h18M16 6.4v14" stroke="currentColor" strokeWidth="2.8" strokeLinecap="round" />
      <path d="M3.5 26c2.6-3.2 5.2-3.2 7.8 0s5.2 3.2 7.8 0 5.2-3.2 7.4 0" stroke="var(--teal)" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}
