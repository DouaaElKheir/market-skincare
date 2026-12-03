-- Un rôle SQL (login) par service. Mots de passe lus depuis les variables d'environnement (.env)
\getenv orders_pw ORDERS_DB_PASSWORD
\getenv inventory_pw INVENTORY_DB_PASSWORD
\getenv payments_pw PAYMENTS_DB_PASSWORD
\getenv auth_pw AUTH_DB_PASSWORD
\getenv analytics_pw ANALYTICS_DB_PASSWORD
CREATE ROLE orders_svc    LOGIN PASSWORD :'orders_pw';
CREATE ROLE inventory_svc LOGIN PASSWORD :'inventory_pw';
CREATE ROLE payments_svc  LOGIN PASSWORD :'payments_pw';
CREATE ROLE auth_svc      LOGIN PASSWORD :'auth_pw';
CREATE ROLE analytics_svc LOGIN PASSWORD :'analytics_pw';
