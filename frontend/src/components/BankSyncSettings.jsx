import { useState, useEffect, useCallback } from 'react';
import { api, ownerUrl } from '../api.js';

const STATUS_LABEL = {
  active:  { de: 'Aktiv',            en: 'Active' },
  error:   { de: 'Fehler',           en: 'Error' },
  expired: { de: 'Abgelaufen',       en: 'Expired' },
};

function fmtDateTime(iso, lang) {
  if (!iso) return lang === 'de' ? 'Noch nie' : 'Never';
  return new Date(iso).toLocaleString(lang === 'de' ? 'de-DE' : 'en-GB', {
    day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit',
  });
}

export default function BankSyncSettings({ currentUser, lang }) {
  const de = lang === 'de';
  const [status, setStatus] = useState(null);
  const [connections, setConnections] = useState([]);
  const [institutions, setInstitutions] = useState([]);
  const [country, setCountry] = useState('AT');
  const [picking, setPicking] = useState(false);
  const [connecting, setConnecting] = useState(false);
  const [runningId, setRunningId] = useState(null);
  const [error, setError] = useState(null);

  const load = useCallback(async () => {
    try {
      const [st, conns] = await Promise.all([
        api.get('/api/banking/sync/status'),
        api.get(ownerUrl('/api/banking/sync/connections', currentUser)),
      ]);
      setStatus(st);
      setConnections(conns);
    } catch { /* non-fatal */ }
  }, [currentUser]);

  useEffect(() => { load(); }, [load]);

  const openPicker = async () => {
    setError(null);
    setPicking(true);
    try {
      const list = await api.get(`/api/banking/sync/institutions?country=${country}`);
      setInstitutions(list);
    } catch (e) {
      setError(e.message);
      setInstitutions([]);
    }
  };

  const connectTo = async (institutionName) => {
    setConnecting(true);
    setError(null);
    try {
      const { url } = await api.post('/api/banking/sync/connect', {
        owner: currentUser, institution_name: institutionName, country,
      });
      window.location.href = url; // full navigation — bank's own login page
    } catch (e) {
      setError(e.message);
      setConnecting(false);
    }
  };

  const runSync = async (connectionId) => {
    setRunningId(connectionId);
    try {
      await api.post(`/api/banking/sync/${connectionId}/run`, {});
      setTimeout(load, 3000);
    } catch (e) {
      setError(e.message);
    } finally {
      setTimeout(() => setRunningId(null), 3000);
    }
  };

  const removeConnection = async (connectionId) => {
    if (!confirm(de ? 'Verbindung wirklich entfernen?' : 'Really remove this connection?')) return;
    await api.del(`/api/banking/sync/${connectionId}`);
    load();
  };

  if (!status) return null;

  const nothingConfigured = !status.enablebanking_configured && !status.fints_configured;

  return (
    <div>
      {nothingConfigured && (
        <div style={{ padding: '10px 14px', fontSize: 12, color: 'var(--ink-faint)' }}>
          {de
            ? 'Noch nicht konfiguriert. Siehe CLAUDE.md für die Einrichtung (Enable Banking Zugangsdaten / FinTS-Registrierung).'
            : 'Not configured yet. See CLAUDE.md for setup (Enable Banking credentials / FinTS registration).'}
        </div>
      )}

      {connections.length > 0 && (
        <div style={{ borderBottom: '1px solid var(--line)' }}>
          {connections.map(c => (
            <div key={c.id} style={{ padding: '10px 14px', borderBottom: '1px solid var(--line)' }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                <div>
                  <div style={{ fontSize: 13, fontWeight: 500 }}>{c.institution_id}</div>
                  <div style={{ fontSize: 11, color: 'var(--ink-faint)', fontFamily: 'var(--font-mono)', marginTop: 2 }}>
                    {de ? 'Letzter Sync' : 'Last sync'}: {fmtDateTime(c.last_synced_at, lang)}
                  </div>
                </div>
                <span style={{
                  fontSize: 10.5, padding: '2px 7px', borderRadius: 6,
                  color: c.status === 'active' ? 'var(--pos)' : 'var(--neg)',
                  background: c.status === 'active' ? 'var(--pos-soft, rgba(34,197,94,0.12))' : 'var(--neg-soft, rgba(239,68,68,0.12))',
                }}>
                  {STATUS_LABEL[c.status]?.[lang] || c.status}
                </span>
              </div>
              {c.last_error && (
                <div style={{ fontSize: 11, color: 'var(--neg)', marginTop: 4 }}>{c.last_error}</div>
              )}
              <div style={{ display: 'flex', gap: 8, marginTop: 8 }}>
                <button
                  onClick={() => runSync(c.id)}
                  disabled={runningId === c.id}
                  style={{
                    padding: '5px 10px', borderRadius: 8, border: '1px solid var(--line)',
                    background: 'var(--bg-sunken)', color: 'var(--ink-muted)',
                    fontSize: 11.5, cursor: runningId === c.id ? 'default' : 'pointer', font: 'inherit',
                  }}
                >
                  {runningId === c.id ? (de ? 'Läuft…' : 'Running…') : (de ? 'Jetzt syncen' : 'Sync now')}
                </button>
                <button
                  onClick={() => removeConnection(c.id)}
                  style={{
                    padding: '5px 10px', borderRadius: 8, border: '1px solid var(--line)',
                    background: 'var(--bg-sunken)', color: 'var(--neg)',
                    fontSize: 11.5, cursor: 'pointer', font: 'inherit',
                  }}
                >
                  {de ? 'Entfernen' : 'Remove'}
                </button>
              </div>
            </div>
          ))}
        </div>
      )}

      {status.enablebanking_configured && (
        <div style={{ padding: '10px 14px' }}>
          {!picking ? (
            <button
              onClick={openPicker}
              style={{
                width: '100%', padding: '9px', borderRadius: 10, border: 'none',
                background: 'var(--accent)', color: '#fff', fontSize: 13, fontWeight: 500,
                cursor: 'pointer', font: 'inherit',
              }}
            >
              {de ? '+ Konto automatisch verbinden' : '+ Connect an account automatically'}
            </button>
          ) : (
            <div>
              <div style={{ display: 'flex', gap: 8, marginBottom: 8 }}>
                <select
                  value={country}
                  onChange={e => { setCountry(e.target.value); setInstitutions([]); }}
                  style={{ flex: 1, padding: '6px 8px', borderRadius: 8, border: '1px solid var(--line)', background: 'var(--bg-sunken)', color: 'var(--ink)', fontSize: 12 }}
                >
                  <option value="AT">Österreich</option>
                  <option value="DE">Deutschland</option>
                </select>
                <button
                  onClick={openPicker}
                  style={{ padding: '6px 10px', borderRadius: 8, border: '1px solid var(--line)', background: 'var(--bg-sunken)', fontSize: 12, cursor: 'pointer', font: 'inherit' }}
                >
                  {de ? 'Laden' : 'Load'}
                </button>
              </div>
              {error && <div style={{ fontSize: 11, color: 'var(--neg)', marginBottom: 8 }}>{error}</div>}
              <div style={{ maxHeight: 180, overflowY: 'auto' }}>
                {institutions.map(inst => (
                  <button
                    key={inst.name}
                    onClick={() => connectTo(inst.name)}
                    disabled={connecting}
                    style={{
                      display: 'block', width: '100%', textAlign: 'left', padding: '8px 10px',
                      borderRadius: 8, border: '1px solid var(--line)', background: 'var(--bg-sunken)',
                      color: 'var(--ink)', fontSize: 12.5, marginBottom: 4, cursor: connecting ? 'default' : 'pointer', font: 'inherit',
                    }}
                  >
                    {inst.name}
                  </button>
                ))}
              </div>
              <button
                onClick={() => { setPicking(false); setInstitutions([]); setError(null); }}
                style={{ marginTop: 6, background: 'none', border: 'none', color: 'var(--ink-faint)', fontSize: 11.5, cursor: 'pointer', font: 'inherit' }}
              >
                {de ? 'Abbrechen' : 'Cancel'}
              </button>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
