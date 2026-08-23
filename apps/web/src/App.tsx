import { getWebHealth } from './health';
import './styles.css';

const health = getWebHealth();

export function App() {
  return (
    <main className="health-shell" aria-labelledby="page-title">
      <div className="health-card">
        <p className="eyebrow">Foundation Gate · Web shell</p>
        <h1 id="page-title">TOEFLex web is ready.</h1>
        <p className="lede">
          The browser client is running. Product workflows will be introduced in later slices.
        </p>

        <section className="status-panel" aria-labelledby="health-heading">
          <div>
            <h2 id="health-heading">Health status</h2>
            <p id="status-description">The static health shell loaded successfully.</p>
          </div>
          <span className="status-badge" role="status" aria-describedby="status-description">
            Operational
          </span>
        </section>

        <dl className="metadata">
          <div>
            <dt>Service</dt>
            <dd>
              <code>{health.service}</code>
            </dd>
          </div>
          <div>
            <dt>Version</dt>
            <dd>
              <code>{health.version}</code>
            </dd>
          </div>
        </dl>
      </div>
    </main>
  );
}
