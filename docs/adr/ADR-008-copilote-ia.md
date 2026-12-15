# ADR-008 — Copilote IA du back-office (bonus)

**Statut :** accepté — décembre 2026 · **Volet :** bonus

## Contexte
L'équipe back-office (admin, analyste, logistique) doit aujourd'hui ouvrir 5 onglets pour répondre à « qu'est-ce qui ne va pas aujourd'hui ? ». Un assistant en langage naturel, branché sur les données et les API qui existent déjà, apporte un vrai gain sans ajouter de nouvelle interface.

## Options étudiées
| Sujet | Options | Retenu |
|---|---|---|
| Modèle | LLM local (Ollama) · **API gratuite (Gemini)** · API payante | **Gemini (palier gratuit)** : aucune machine puissante nécessaire. Mistral comme second choix. |
| Intégration | SDK du fournisseur · **API « compatible OpenAI »** | **API compatible OpenAI** : changer de fournisseur = 3 variables d'environnement (`LLM_BASE_URL`, `LLM_MODEL`, clé), zéro ligne de code. |
| Accès aux données | Le modèle lit la base · **outils (function calling) en lecture seule** | **Outils** : 7 fonctions qui appellent les API existantes. Le modèle ne voit jamais la base. |
| Droits | Jeton « super-admin » du Copilote · **jeton de l'utilisateur** | **Jeton de l'utilisateur** : le RBAC existant s'applique tel quel (un `logistics` n'obtient pas l'état des services). |

## Décision
- Un service `copilot` (FastAPI, contract-first `contracts/openapi/copilot.yaml`), derrière la gateway, avec les mêmes métriques, traces et journaux que les autres.
- **Lecture seule** : aucun outil n'écrit. Le modèle ne reçoit que les outils permis par le rôle de l'utilisateur, et chaque outil revérifie le rôle.
- **Confidentialité** : seuls des chiffres agrégés et des noms de produits partent vers le modèle. Jamais d'email ni de nom de client (le palier gratuit peut servir à entraîner les modèles).
- **Résilience** : timeout, un retry sur 429/5xx, circuit breaker (3 échecs → coupé 60 s), limite de 10 questions/minute/utilisateur. Si le modèle est indisponible, **mode de secours** : les outils sont choisis par mots-clés et les chiffres mis en forme sans IA. Le Copilote répond toujours.
- **Secret** : la clé vit uniquement dans `.env` (ignoré par Git), jamais dans le code, `.env.example` ou les journaux.
- **Tests** : modèle factice, aucun appel réseau (CI gratuite et déterministe).

## Conséquences
- ✅ Une question = plusieurs sources croisées (alertes, stock, prévision de rupture, santé) en une réponse.
- ✅ Démontrable à l'oral : le Copilote affiche les outils qu'il a lus ; on peut couper le modèle et voir le mode de secours.
- ⚠️ Le palier gratuit a des quotas bas et variables : d'où le mode de secours et la limite par utilisateur.
- ⚠️ Le modèle peut mal formuler : il est contraint de s'appuyer sur les sorties d'outils, mais une relecture humaine reste nécessaire avant d'agir.
