/** A place held in the navigation for something not built yet. */
export function Soon({ title, what }: { title: string; what: string }) {
  return (
    <section className="card wide">
      <div className="bar">
        <h2>{title}</h2>
        <span className="badge plain">soon</span>
      </div>
      <p className="empty">&gt; {what}</p>
      <p className="empty">&gt; this chamber is still under construction.</p>
    </section>
  );
}
