// Test de charge k6 : des utilisateurs virtuels lisent la liste des commandes en continu (sans pause).
// Lancé par scripts/test_charge.ps1, dans le réseau Docker, sur l'entrée interne de Traefik (sans limite de débit).
import http from 'k6/http';
import { check } from 'k6';

const BASE = __ENV.BASE || 'http://gateway:8081/api/v1';
const LOGIN = __ENV.LOGIN_URL || 'http://gateway:80/api/v1/auth/login';

export const options = {
  scenarios: { charge: { executor: 'constant-vus', vus: Number(__ENV.VUS || 30), duration: __ENV.DURATION || '40s' } },
  summaryTrendStats: ['avg', 'med', 'p(95)', 'p(99)', 'max'],
};

export function setup() {
  const r = http.post(LOGIN, JSON.stringify({ email: 'admin@market.test', password: __ENV.DEMO_PASSWORD }),
    { headers: { 'Content-Type': 'application/json' } });
  if (r.status !== 200) throw new Error('connexion impossible : ' + r.status);
  return { token: r.json('access_token') };
}

export default function (d) {
  const r = http.get(`${BASE}/orders?limit=20`, { headers: { Authorization: `Bearer ${d.token}` } });
  check(r, { 'statut 200': (x) => x.status === 200 });
}

export function handleSummary(data) {
  const m = data.metrics;
  const out = {
    label: __ENV.LABEL || 'test',
    requetes_par_s: +m.http_reqs.values.rate.toFixed(1),
    p50_ms: +m.http_req_duration.values.med.toFixed(1),
    p95_ms: +m.http_req_duration.values['p(95)'].toFixed(1),
    erreurs_pct: +(100 * m.http_req_failed.values.rate).toFixed(2),
    requetes: m.http_reqs.values.count,
  };
  return { stdout: 'RESULTAT ' + JSON.stringify(out) + '\n' };
}
