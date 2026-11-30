type Props = {
  title: string;
  subtitle: string;
  emptyTitle: string;
  emptyText: string;
  taxNote?: boolean;
};

/** M0 placeholder page: header + empty state. Real screens arrive in later milestones. */
export function Placeholder({ title, subtitle, emptyTitle, emptyText, taxNote }: Props) {
  return (
    <>
      <header className="page-header">
        <h1>{title}</h1>
        <p>{subtitle}</p>
      </header>
      <section className="card empty" aria-label={emptyTitle}>
        <h2>{emptyTitle}</h2>
        <p>{emptyText}</p>
      </section>
      {taxNote && <p className="footer-note">FinDoc is a checking tool, not tax advice.</p>}
    </>
  );
}
