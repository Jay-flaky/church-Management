import os
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, declarative_base
from dotenv import load_dotenv

load_dotenv()

# Fallback to local SQLite if DATABASE_URL is not set
DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./attendance.db")

connect_args = {}

if DATABASE_URL.startswith("sqlite"):
    connect_args = {"check_same_thread": False}
else:
    # Standard CA bundle paths across common Linux platforms (Debian/Ubuntu/Render/Alpine)
    possible_ca_paths = [
        "/etc/ssl/certs/ca-certificates.crt",             # Debian, Ubuntu, Render
        "/etc/pki/tls/certs/ca-bundle.crt",              # Fedora, CentOS, RHEL
        "/etc/ssl/cert.pem",                             # Alpine, macOS
    ]
    
    ca_path = next((path for path in possible_ca_paths if os.path.exists(path)), None)

    # Apply SSL if connecting to a remote cloud MySQL instance
    is_remote = "localhost" not in DATABASE_URL and "127.0.0.1" not in DATABASE_URL
    if is_remote and ca_path:
        connect_args = {"ssl": {"ca": ca_path}}

engine = create_engine(
    DATABASE_URL,
    connect_args=connect_args,
    pool_recycle=1800,  # Recycles stale connections every 30 mins (avoids MySQL server has gone away)
    pool_pre_ping=True, # Validates connection health before issuing queries
    pool_size=10,
    max_overflow=20
)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()