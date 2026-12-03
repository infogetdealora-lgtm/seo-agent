from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, declarative_base
from app.config import get_settings

settings = get_settings()
_is_sqlite = settings.database_url.startswith("sqlite")
connect_args = {"check_same_thread": False} if _is_sqlite else {}
# Egress matters on the free Neon plan (5 GB/month per project), so keep the
# pool small: a single free instance never needs more than a few connections,
# and every extra idle connection is another one to recycle and re-handshake.
pool_kw = {} if _is_sqlite else {"pool_pre_ping": True, "pool_recycle": 280,
                                 "pool_size": 3, "max_overflow": 2,
                                 "pool_timeout": 15}
engine = create_engine(settings.database_url, connect_args=connect_args, **pool_kw)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
Base = declarative_base()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
