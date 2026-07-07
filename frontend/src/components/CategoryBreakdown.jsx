import { useState, useEffect } from 'react';
import Card from './Card.jsx';
import SvgDonut from './charts/SvgDonut.jsx';
import { eur } from '../utils.js';
import { api } from '../api.js';

export default function CategoryBreakdown({ currentUser, lang, month, categories, includeIndividual }) {
  const de = lang === 'de';
  const [rows, setRows] = useState(null);

  useEffect(() => {
    if (!month) return;
    let cancelled = false;
    api.get(`/api/banking/breakdown?owner=${currentUser}&month=${month}&include_individual=${includeIndividual}`)
      .then(data => { if (!cancelled) setRows(Array.isArray(data) ? data : []); })
      .catch(() => { if (!cancelled) setRows([]); });
    return () => { cancelled = true; };
  }, [currentUser, month, includeIndividual]);

  if (!rows || rows.length === 0) return null;

  const colorFor = cat => categories?.find(c => c.name === cat)?.color || 'var(--ink-faint)';
  const total = rows.reduce((s, r) => s + r.expenses, 0);
  const slices = rows.filter(r => r.expenses > 0).map(r => ({ value: r.expenses, color: colorFor(r.category) }));

  return (
    <Card title={de ? 'Ausgaben nach Kategorie' : 'Spending by category'} className="tile rise">
      <div style={{ display: 'flex', gap: 20, alignItems: 'center', flexWrap: 'wrap' }}>
        <SvgDonut slices={slices} size={140} thickness={18} label={de ? 'Gesamt' : 'Total'} value={eur(total)} />
        <div style={{ flex: 1, minWidth: 160 }}>
          {rows.filter(r => r.expenses > 0).slice(0, 8).map(r => (
            <div key={r.category} style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 12, padding: '3px 0' }}>
              <span style={{ width: 8, height: 8, borderRadius: 2, background: colorFor(r.category), flexShrink: 0 }} />
              <span style={{ flex: 1, color: 'var(--ink-muted)' }}>{r.category}</span>
              <span className="mono">{eur(r.expenses)}</span>
            </div>
          ))}
        </div>
      </div>
    </Card>
  );
}
