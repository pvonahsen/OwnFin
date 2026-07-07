import { useState, useEffect } from 'react';
import Card from './Card.jsx';
import SvgLineChart from './charts/SvgLineChart.jsx';
import { eur } from '../utils.js';
import { api } from '../api.js';

export default function CashflowChart({ currentUser, lang, includeIndividual }) {
  const de = lang === 'de';
  const [rows, setRows] = useState(null);

  useEffect(() => {
    let cancelled = false;
    api.get(`/api/banking/cashflow?owner=${currentUser}&months=12&include_individual=${includeIndividual}`)
      .then(data => { if (!cancelled) setRows(Array.isArray(data) ? data : []); })
      .catch(() => { if (!cancelled) setRows([]); });
    return () => { cancelled = true; };
  }, [currentUser, includeIndividual]);

  if (!rows || rows.length === 0) return null;

  const labels = rows.map(r => {
    const [y, m] = r.month.split('-');
    return new Date(Number(y), Number(m) - 1, 1).toLocaleDateString(de ? 'de-DE' : 'en-GB', { month: 'short', year: '2-digit' });
  });

  return (
    <Card title={de ? 'Cashflow (12 Monate)' : 'Cashflow (12 months)'} className="tile rise">
      <SvgLineChart
        series={[
          { label: de ? 'Einkommen' : 'Income', data: rows.map(r => r.income), color: 'var(--pos)' },
          { label: de ? 'Ausgaben' : 'Expenses', data: rows.map(r => Math.abs(r.expenses)), color: 'var(--neg)' },
        ]}
        labels={labels}
        height={180}
      />
    </Card>
  );
}
