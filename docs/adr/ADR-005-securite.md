# ADR-005 — Authentification, rôles et sécurité

**Statut :** accepté — décembre 2026 · **Volet :** 3 (Plateforme & API)

## Contexte
Les données de Market sont sensibles (clients, paiements) et les utilisateurs n'ont pas tous les mêmes droits (administrateur, gestionnaire catalogue, analyste, logisticien). Le sujet demande une authentification, une autorisation par rôle (401 / 403), une défense en profondeur et aucun secret dans le dépôt.

## Options étudiées
| Sujet | Options | Retenu |
|---|---|---|
| Authentification | Sessions côté serveur · **JWT** · OAuth2 externe (Keycloak) | **JWT** signé (HS256) émis par notre service auth : sans état, vérifiable par chaque service. Keycloak serait le choix en production, trop lourd ici. |
| Mots de passe | SHA-256 · **bcrypt** · Argon2 | **bcrypt** : lent volontairement (résiste à la force brute), salé automatiquement. |
| Autorisation | Contrôle dans la gateway seule · **dans chaque service** | **Dans chaque service** (`require_role`) **et** vérification du jeton à la gateway : défense en profondeur. |
| Appels entre services | Pas de contrôle · **jeton de service** · mTLS | **Jeton de service** de 60 s (rôle service_account). mTLS plus solide mais complexe à mettre en place localement. |

## Décision
- Jeton d'accès **15 min**, jeton de rafraîchissement **7 jours** (champ `type` pour ne pas confondre les deux).
- Pas de jeton, jeton expiré ou invalide → **401** ; bon jeton mais mauvais rôle → **403** (journalisé). Matrice des rôles dans chaque service.
- Gateway : ForwardAuth vers `/v1/auth/verify`, limitation de débit (429).
- Secrets (mots de passe des bases, clé JWT, clé de pseudonymisation, comptes MinIO) dans **.env**, exclu par `.gitignore` ; `.env.example` sert de modèle.
- Un compte de base de données par service, avec uniquement ses tables ; comptes en lecture seule pour le lac.

## Conséquences
- ✅ Un service compromis ne voit que ses données ; un jeton volé expire en 15 min.
- ✅ Démo vérifiable : 401, 401, 403, 200, 201, puis 429 en rafale (scripts/demo_securite.sh).
- ⚠️ HS256 = une seule clé partagée par tous les services → en production : RS256 (clé privée chez auth seulement) ou un fournisseur d'identité.
- ⚠️ Un jeton ne peut pas être révoqué avant expiration → liste de révocation ou durée plus courte si besoin.
- ⚠️ Pas de HTTPS en local → obligatoire en production (terminaison TLS à la gateway).
