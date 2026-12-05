import { Links } from '@/components/Links';
import { QrMark } from '@/components/QrMark';

export default function Page() {
  return (
    <>
      <Links />
      <QrMark />
      <section className="card wide">
        <div className="bar">
          <h2>Files</h2>
          <span className="badge plain">soon</span>
        </div>
        <p className="empty">&gt; images, documents and links to shared folders will live here.</p>
      </section>
    </>
  );
}
