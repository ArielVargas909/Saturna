from alembic import context
from sqlalchemy import create_engine

from app import models  # noqa: F401  (registra las tablas)
from app.core.config import get_settings
from app.db.base import Base
from app.modules.ai_agent import session_models as ai_session_models  # noqa: F401  (sesiones y máquina de estados)
from app.modules.logistics import models as logistics_models  # noqa: F401  (registra tablas aditivas)
from app.modules.logistics import rbac_models as logistics_rbac_models  # noqa: F401  (registra tablas RBAC/QR)

target_metadata = Base.metadata
url = get_settings().database_url


def run_migrations_offline() -> None:
    context.configure(url=url, target_metadata=target_metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = create_engine(url, pool_pre_ping=True)
    with engine.connect() as conn:
        context.configure(connection=conn, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
