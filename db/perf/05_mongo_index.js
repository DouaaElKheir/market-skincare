// =====================================================================
// Mesures AVANT / APRÈS des index MongoDB (collection market.catalog). Non destructif : aucun index supprimé.
//   « avant » = la même requête forcée en parcours complet de la collection : hint({ $natural: 1 })
//               (pour la recherche par mots-clés : une expression régulière, ce qu'on ferait sans index texte)
//   « après » = le fonctionnement normal, avec l'index.
// Chaque requête est expliquée 7 fois (explain("executionStats")) ; on garde la médiane du temps.
// Lancer : powershell -ExecutionPolicy Bypass -File scripts\mesurer_optimisations.ps1   (fait aussi PostgreSQL et le lac)
// =====================================================================
const c = db.getSiblingDB("market").catalog;

function stages(plan) {
  const out = [];
  (function walk(p) {
    if (!p) return;
    if (p.stage) out.push(p.stage);
    walk(p.inputStage); walk(p.queryPlan);
    (p.inputStages || []).forEach(walk);
  })(plan);
  return [...new Set(out)].filter(s => !["PROJECTION_SIMPLE", "PROJECTION_DEFAULT", "PROJECTION_COVERED", "LIMIT", "SORT", "FETCH"].includes(s)).join(" + ");
}

function mesure(run, n = 7) {
  const t = []; let last;
  for (let i = 0; i < n; i++) { last = run().explain("executionStats"); t.push(last.executionStats.executionTimeMillis); }
  t.sort((a, b) => a - b);
  const s = last.executionStats;
  return { ms: t[Math.floor(n / 2)], docs: s.totalDocsExamined, cles: s.totalKeysExamined, n: s.nReturned,
           plan: stages(last.queryPlanner.winningPlan) };
}

const top = c.aggregate([{ $group: { _id: "$category", n: { $sum: 1 } } }, { $sort: { n: -1 } }, { $limit: 1 }]).toArray()[0];
const pid = c.findOne({}, { product_id: 1 }).product_id;
const cas = [
  ["Index unique uniq_product_id (fiche produit)",
   () => c.find({ product_id: pid }).hint({ $natural: 1 }),
   () => c.find({ product_id: pid })],
  [`Index idx_category (produits de « ${top._id} »)`,
   () => c.find({ category: top._id }).hint({ $natural: 1 }),
   () => c.find({ category: top._id })],
  ["Index texte txt_name_description (recherche « vitamin c »)",
   () => c.find({ $or: [{ name: /vitamin c/i }, { description: /vitamin c/i }] }),
   () => c.find({ $text: { $search: "\"vitamin c\"" } })],
];

print(`\n=== Optimisations MongoDB : avant / après (médiane de 7 explain, ${c.countDocuments()} produits) ===`);
print("# | optimisation | avant (ms) | après (ms) | documents lus avant → après | résultats | plan");
cas.forEach(([nom, avant, apres], i) => {
  const a = mesure(avant), b = mesure(apres);
  print(`${i + 1} | ${nom} | ${a.ms} | ${b.ms} | ${a.docs} → ${b.docs} | ${a.n} / ${b.n} | ${a.plan} → ${b.plan}`);
});
print("(un temps de 0 ms veut dire « moins d'une milliseconde » : MongoDB arrondit ; le nombre de documents lus est l'indicateur fiable)");
