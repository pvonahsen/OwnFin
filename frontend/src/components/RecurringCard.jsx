import { useState, useEffect, useCallback } from 'react';
import Card from './Card.jsx';
import { eur } from '../utils.js';
import { api } from '../api.js';

const PERIOD_LABEL = {
  de: { 7: 'wöchentlich', 30: 'monatlich', 91: 'vierteljährlich', 365: 'jährlich' },
  en: { 7: 'weekly', 30: 'monthly', 91: 'quarterly', 365: 'yearly' },
};

const MONTHLY_FACTOR = { 7: 30 / 7, 30: 1, 91: 1 / 3, 365: 1 / 12 };

function periodLabel(intervalDays, lang) {
  return PERIOD_LABEL[lang === 'de' ? 'de' : 'en'][intervalDays] || `${intervalDays}d`;
}

export default function RecurringCard({ currentUser, lang }) {
  const de = lang === 'de';
  const [suggested, setSuggested] = useState(null);
  const [confirmed, setConfirmed] = useState(null);
  const [detecting, setDetecting] = useState(false);
  const [busyId, setBusyId] = useState(null);

  const load = useCallback(async () => {
    try {
      const [s, c] = await Promise.all([
        api.get(`/api/banking/recurring?owner=${currentUser}&status=suggested`),
        api.get(`/api/banking/recurring?owner=${currentUser}&status=confirmed`),
      ]);
      setSuggested(Array.isArray(s) ? s : []);
      setConfirmed(Array.isArray(c) ? c : []);
    } catch { /* non-fatal */ }
  }, [currentUser]);

  useEffect(() => { load(); }, [load]);

  const runDetect = async () => {
    setDetecting(true);
    try {
      await api.post(`/api/banking/recurring/detect?owner=${currentUser}`, {});
      await load();
    } catch { /* non-fatal */ }
    finally { setDetecting(false); }
  };

  const setStatus = async (id, status) => {
    setBusyId(id);
    try {
      await api.patch(`/api/banking/recurring/${id}`, { status });
      await load();
    } finally { setBusyId(null); }
  };

  if (suggested === null) return null;

  const monthlyTotal = (confirmed || []).reduce(
    (sum, s) => sum + Math.abs(s.expected_amount) * (MONTHLY_FACTOR[s.interval_days] || 0), 0
  );

  return (
    <Card
      title={de ? 'Regelmäßige Ausgaben' : 'Recurring expenses'}
      className="tile rise"
      action={
        <button
          onClick={runDetect}
          disabled={detecting}
          style={{
            padding: '5px 10px', borderRadius: 8, border: '1px solid var(--line)',
            background: 'var(--bg-sunken)', color: 'var(--ink-muted)',
            fontSize: 11.5, cursor: detecting ? 'default' : 'pointer', font: 'inherit',
          }}
        >
          {detecting ? (de ? 'Suche…' : 'Scanning…') : (de ? 'Erkennen' : 'Detect')}
        </button>
      }
    >
      {confirmed && confirmed.length > 0 && (
        <div style={{ fontSize: 12, color: 'var(--ink-faint)', marginBottom: 10 }}>
          {de ? 'Fest verplant' : 'Committed'}: <span className="mono">{eur(monthlyTotal)}</span> {de ? '/ Monat' : '/ month'}
        </div>
      )}

      {suggested.length > 0 && (
        <div style={{ marginBottom: confirmed?.length ? 14 : 0 }}>
          <div style={{ fontSize: 11, color: 'var(--ink-faint)', marginBottom: 6, fontFamily: 'var(--font-mono)' }}>
            {de ? 'VORSCHLÄGE' : 'SUGGESTIONS'}
          </div>
          {suggested.map(s => (
            <div key={s.id} style={{ padding: '8px 0', borderBottom: '1px solid var(--line)' }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline' }}>
                <span style={{ fontSize: 13, fontWeight: 500 }}>{s.label}</span>
                <span className="mono" style={{ fontSize: 13 }}>{eur(Math.abs(s.expected_amount))}</span>
              </div>
              <div style={{ fontSize: 11, color: 'var(--ink-faint)', marginTop: 2 }}>
                {periodLabel(s.interval_days, lang)} · {s.occurrence_count ?? '?'}× · {de ? 'Konfidenz' : 'confidence'} {Math.round(s.confidence * 100)}%
              </div>
              <div style={{ display: 'flex', gap: 8, marginTop: 6 }}>
                <button
                  onClick={() => setStatus(s.id, 'confirmed')}
                  disabled={busyId === s.id}
                  style={{ padding: '4px 10px', borderRadius: 7, border: 'none', background: 'var(--accent)', color: '#fff', fontSize: 11.5, cursor: 'pointer', font: 'inherit' }}
                >
                  {de ? 'Bestätigen' : 'Confirm'}
                </button>
                <button
                  onClick={() => setStatus(s.id, 'dismissed')}
                  disabled={busyId === s.id}
                  style={{ padding: '4px 10px', borderRadius: 7, border: '1px solid var(--line)', background: 'var(--bg-sunken)', color: 'var(--ink-muted)', fontSize: 11.5, cursor: 'pointer', font: 'inherit' }}
                >
                  {de ? 'Verwerfen' : 'Dismiss'}
                </button>
              </div>
            </div>
          ))}
        </div>
      )}

      {confirmed && confirmed.length > 0 && (
        <div>
          <div style={{ fontSize: 11, color: 'var(--ink-faint)', marginBottom: 6, fontFamily: 'var(--font-mono)' }}>
            {de ? 'BESTÄTIGT' : 'CONFIRMED'}
          </div>
          {confirmed.map(s => (
            <div key={s.id} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: '6px 0', fontSize: 12.5 }}>
              <div>
                <span>{s.label}</span>
                <span style={{ color: 'var(--ink-faint)', marginLeft: 6 }}>{periodLabel(s.interval_days, lang)}</span>
              </div>
              <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                <span className="mono">{eur(Math.abs(s.expected_amount))}</span>
                <button
                  onClick={() => setStatus(s.id, 'dismissed')}
                  style={{ background: 'none', border: 'none', color: 'var(--ink-faint)', fontSize: 11, cursor: 'pointer', font: 'inherit' }}
                  title={de ? 'Entfernen' : 'Remove'}
                >
                  ✕
                </button>
              </div>
            </div>
          ))}
        </div>
      )}

      {suggested.length === 0 && (!confirmed || confirmed.length === 0) && (
        <div style={{ fontSize: 12.5, color: 'var(--ink-faint)' }}>
          {de ? 'Noch nichts erkannt — auf "Erkennen" klicken.' : 'Nothing detected yet — click "Detect".'}
        </div>
      )}
    </Card>
  );
}
