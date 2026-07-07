import { useState, useEffect } from 'react';
import Card from './Card.jsx';
import { eur } from '../utils.js';
import { api } from '../api.js';

export default function BudgetsPanel({ currentUser, lang, month, includeIndividual }) {
  const de = lang === 'de';
  const [rows, setRows] = useState(null);

  useEffect(() => {
    if (!month) return;
    let cancelled = false;
    api.get(`/api/banking/budgets?owner=${currentUser}&month=${month}&include_individual=${includeIndividual}`)
      .then(data => { if (!cancelled) setRows(Array.isArray(data) ? data : []); })
      .catch(() => { if (!cancelled) setRows([]); });
    return () => { cancelled = true; };
  }, [currentUser, month, includeIndividual]);

  if (!rows || rows.length === 0) return null;

  return (
    <Card title={de ? 'Budgets' : 'Budgets'} className="tile rise">
      {rows.map(r => {
        const pct = r.budget > 0 ? Math.min(100, (r.spent / r.budget) * 100) : 0;
        const over = r.budget > 0 && r.spent > r.budget;
        return (
          <div key={r.category} style={{ marginBottom: 10 }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 12.5, marginBottom: 3 }}>
              <span style={{ color: 'var(--ink-muted)' }}>{r.category}</span>
              <span className="mono" style={{ color: over ? 'var(--neg)' : 'var(--ink)' }}>
                {eur(r.spent)} <span className="faint">/ {eur(r.budget)}</span>
              </span>
            </div>
            <div style={{ height: 5, borderRadius: 3, background: 'var(--bg-sunken)', overflow: 'hidden' }}>
              <div style={{ width: `${pct}%`, height: '100%', background: over ? 'var(--neg)' : 'var(--accent)' }} />
            </div>
          </div>
        );
      })}
    </Card>
  );
}
