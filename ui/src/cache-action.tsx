import {defineSlot, usePluginAccount, usePluginToast} from '@tabularis/plugin-api';
import {useState} from 'react';

const driver = 'amazon-redshift';
const label = 'Clear schema cache';

function ClearCacheButton({connectionId}: {connectionId: string}) {
  const {connections, prepare} = usePluginAccount(driver);
  const {showInfo, showError} = usePluginToast();
  const [busy, setBusy] = useState(false);

  if (!connections.some(connection => connection.id === connectionId)) return null;

  async function clearCache() {
    setBusy(true);
    try {
      // The connection-scoped bridge may open a tunnel before calling the driver.
      // Account preparation reaches our extension without resolving the connection.
      await prepare('redshift_clear_schema_cache', {connection_id: connectionId});
      await showInfo('Redshift schema cache cleared. Refresh the explorer to reload metadata.');
    } catch {
      await showError('Could not clear the local Redshift schema cache.');
    } finally {
      setBusy(false);
    }
  }

  return <>
    <style>{`
      .rs-clear-cache { display:grid; place-items:center; box-sizing:border-box; width:30px; height:30px;
        margin:2px; padding:0; border:0; border-radius:6px; background:transparent;
        color:var(--text-secondary); cursor:pointer; }
      .rs-clear-cache:hover { background:var(--surface-secondary); color:var(--text-primary); }
      .rs-clear-cache:focus-visible { outline:2px solid var(--border-focus); }
      .rs-clear-cache:disabled { opacity:.5; cursor:default; }
    `}</style>
    <button type="button" className="rs-clear-cache" title={label} aria-label={label} disabled={busy}
      onClick={() => void clearCache()}>
      <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor"
        strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        <path d="M3 6h18M5 6l1 14h12l1-14M9 6V3h6v3M10 10v6m4-6v6" />
      </svg>
    </button>
  </>;
}

const slot = defineSlot('sidebar.footer.actions', ({context}) => {
  if (context.driver !== driver || !context.connectionId) return null;
  return <ClearCacheButton key={context.connectionId} connectionId={context.connectionId} />;
});

export default slot.component;
