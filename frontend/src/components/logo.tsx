/** Mark: three staggered span bars — a trace waterfall reduced to its essence. */
export function Logo({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 24 24" className={className} aria-hidden fill="none">
      <rect width="24" height="24" rx="6" fill="var(--accent)" />
      <rect x="5" y="6.5" width="11" height="2.6" rx="1.3" fill="var(--accent-fg)" />
      <rect x="8" y="10.7" width="7" height="2.6" rx="1.3" fill="var(--accent-fg)" opacity="0.8" />
      <rect x="11" y="14.9" width="8" height="2.6" rx="1.3" fill="var(--accent-fg)" opacity="0.6" />
    </svg>
  );
}
