"""Accès à PostgreSQL (schéma auth). Le SEUL fichier qui écrit du SQL."""
import bcrypt


def hash_password(password: str) -> str:
    # bcrypt ajoute un « sel » aléatoire et est volontairement lent : un vol de la base ne révèle pas les mots de passe
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


def check_password(password: str, password_hash: str) -> bool:
    return bcrypt.checkpw(password.encode(), password_hash.encode())


def find_by_email(conn, email):
    return conn.execute("""SELECT u.id, u.email, u.password_hash, u.is_active,
                                  COALESCE(array_agg(r.name) FILTER (WHERE r.name IS NOT NULL), '{}') AS roles
                           FROM auth.users u
                           LEFT JOIN auth.user_roles ur ON ur.user_id = u.id
                           LEFT JOIN auth.roles r ON r.id = ur.role_id
                           WHERE u.email = %s GROUP BY u.id""", (email.lower(),)).fetchone()


def find_by_id(conn, user_id):
    row = conn.execute("SELECT email FROM auth.users WHERE id = %s", (user_id,)).fetchone()
    return find_by_email(conn, row["email"]) if row else None


def list_users(conn):
    return conn.execute("""SELECT u.id, u.email, u.is_active,
                                  COALESCE(array_agg(r.name ORDER BY r.name) FILTER (WHERE r.name IS NOT NULL), '{}') AS roles
                           FROM auth.users u
                           LEFT JOIN auth.user_roles ur ON ur.user_id = u.id
                           LEFT JOIN auth.roles r ON r.id = ur.role_id
                           GROUP BY u.id ORDER BY u.id""").fetchall()


def create_user(conn, email, password, roles):
    """Crée l'utilisateur et ses rôles dans une seule transaction. Renvoie None si l'email existe déjà."""
    row = conn.execute("""INSERT INTO auth.users (email, password_hash) VALUES (%s, %s)
                          ON CONFLICT (email) DO NOTHING RETURNING id""",
                       (email.lower(), hash_password(password))).fetchone()
    if row is None:
        return None
    for role in roles:
        conn.execute("""INSERT INTO auth.user_roles (user_id, role_id)
                        SELECT %s, id FROM auth.roles WHERE name = %s""", (row["id"], role))
    return find_by_email(conn, email)
