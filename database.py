import os
import hashlib
import hmac
import secrets
from pathlib import Path
from datetime import datetime

from sqlalchemy import (
    create_engine, Column, Integer, String, Float, Date, DateTime,
    ForeignKey, Text, UniqueConstraint
)
from sqlalchemy.orm import sessionmaker, relationship, declarative_base

BASE_DIR = Path(__file__).resolve().parent

# Vercel wajib memakai DATABASE_URL dari Supabase.
# Untuk menjalankan lokal, aplikasi boleh memakai SQLite di folder project.
IS_VERCEL = bool(os.getenv("VERCEL"))
DATABASE_URL = os.getenv("DATABASE_URL")

if not DATABASE_URL:
    if IS_VERCEL:
        raise RuntimeError(
            "DATABASE_URL belum diatur. Tambahkan connection string Supabase "
            "di Vercel > Settings > Environment Variables."
        )
    DATABASE_URL = f"sqlite:///{(BASE_DIR / 'depot.db').as_posix()}"

if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = DATABASE_URL.replace(
        "postgres://", "postgresql+psycopg2://", 1
    )
elif DATABASE_URL.startswith("postgresql://"):
    DATABASE_URL = DATABASE_URL.replace(
        "postgresql://", "postgresql+psycopg2://", 1
    )

connect_args = {}
engine_options = {"pool_pre_ping": True}

if DATABASE_URL.startswith("sqlite"):
    connect_args = {"check_same_thread": False}
    engine_options["connect_args"] = connect_args
else:
    # Supabase Transaction Pooler umumnya memakai port 6543.
    # Batasi pool karena Vercel menjalankan fungsi serverless.
    engine_options.update({
        "pool_size": 1,
        "max_overflow": 0,
        "pool_recycle": 300,
    })

engine = create_engine(DATABASE_URL, **engine_options)
SessionLocal = sessionmaker(
    autocommit=False,
    autoflush=False,
    bind=engine,
    expire_on_commit=False,
)
Base = declarative_base()


def hash_password(password: str) -> str:
    """Hash password dengan PBKDF2-HMAC-SHA256."""
    salt = secrets.token_bytes(16)
    iterations = 310_000
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, iterations
    )
    return f"pbkdf2_sha256${iterations}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored_password: str) -> bool:
    """Mendukung hash baru dan password teks lama untuk migrasi."""
    if not stored_password:
        return False

    if stored_password.startswith("pbkdf2_sha256$"):
        try:
            _, iterations, salt_hex, digest_hex = stored_password.split("$", 3)
            digest = hashlib.pbkdf2_hmac(
                "sha256",
                password.encode("utf-8"),
                bytes.fromhex(salt_hex),
                int(iterations),
            )
            return hmac.compare_digest(digest.hex(), digest_hex)
        except (ValueError, TypeError):
            return False

    # Kompatibilitas dengan akun lama yang password-nya masih plain text.
    return hmac.compare_digest(password, stored_password)


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    username = Column(String, unique=True, index=True, nullable=False)
    password = Column(String, nullable=False)
    role = Column(String, nullable=False)
    full_name = Column(String, nullable=False)


class Item(Base):
    __tablename__ = "items"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, unique=True, index=True, nullable=False)
    initial_stock = Column(Integer, default=0)
    purchase_price = Column(Float, default=0.0)
    selling_price = Column(Float, default=0.0)
    min_stock = Column(Integer, default=5)


class DailyReport(Base):
    __tablename__ = "daily_reports"

    id = Column(Integer, primary_key=True, index=True)
    report_date = Column(Date, unique=True, index=True, nullable=False)
    employee_name = Column(String, nullable=False)
    notes = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    items = relationship(
        "DailyReportItem",
        back_populates="report",
        cascade="all, delete-orphan",
    )


class DailyReportItem(Base):
    __tablename__ = "daily_report_items"
    __table_args__ = (
        UniqueConstraint("report_id", "item_id", name="uq_report_item"),
    )

    id = Column(Integer, primary_key=True, index=True)
    report_id = Column(Integer, ForeignKey("daily_reports.id"), nullable=False)
    item_id = Column(Integer, ForeignKey("items.id"), nullable=False)
    stock_yesterday = Column(Integer, default=0)
    purchase_today = Column(Integer, default=0)
    sales_today = Column(Integer, default=0)
    stock_today = Column(Integer, default=0)
    adjustment = Column(Integer, default=0)
    adjustment_reason = Column(String, nullable=True)

    report = relationship("DailyReport", back_populates="items")
    item = relationship("Item")


class FinancialTransaction(Base):
    __tablename__ = "financial_transactions"

    id = Column(Integer, primary_key=True, index=True)
    report_date = Column(Date, index=True, nullable=False)
    type = Column(String, nullable=False)
    category = Column(String, nullable=False)
    description = Column(String, nullable=False)
    amount = Column(Float, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)


class Customer(Base):
    __tablename__ = "customers"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, unique=True, index=True, nullable=False)
    phone = Column(String, nullable=True)
    address = Column(String, nullable=True)

    debts = relationship("CustomerDebt", back_populates="customer")


class CustomerDebt(Base):
    __tablename__ = "customer_debts"

    id = Column(Integer, primary_key=True, index=True)
    customer_id = Column(Integer, ForeignKey("customers.id"), nullable=False)
    transaction_date = Column(Date, nullable=False)
    item_description = Column(String, nullable=False)
    total_bill = Column(Float, nullable=False)
    paid_amount = Column(Float, default=0.0)
    remaining_debt = Column(Float, nullable=False)
    status = Column(String, default="Belum Lunas")

    customer = relationship("Customer", back_populates="debts")
    payments = relationship(
        "DebtPayment",
        back_populates="debt",
        cascade="all, delete-orphan",
    )


class DebtPayment(Base):
    __tablename__ = "debt_payments"

    id = Column(Integer, primary_key=True, index=True)
    debt_id = Column(Integer, ForeignKey("customer_debts.id"), nullable=False)
    payment_date = Column(Date, nullable=False)
    amount = Column(Float, nullable=False)
    notes = Column(String, nullable=True)

    debt = relationship("CustomerDebt", back_populates="payments")


class SalesTarget(Base):
    __tablename__ = "sales_targets"

    id = Column(Integer, primary_key=True, index=True)
    target_date = Column(Date, unique=True, index=True, nullable=False)
    target_amount = Column(Float, nullable=False)


def init_db():
    """Buat tabel yang belum ada dan seed data awal jika tabel masih kosong."""
    Base.metadata.create_all(bind=engine)

    db = SessionLocal()
    try:
        if db.query(User).count() == 0:
            admin_password = os.getenv("ADMIN_PASSWORD", "adminpassword123")
            employee_password = os.getenv("EMPLOYEE_PASSWORD", "heripassword123")

            db.add_all([
                User(
                    username=os.getenv("ADMIN_USERNAME", "admin"),
                    password=hash_password(admin_password),
                    role="admin",
                    full_name="Om Heri (Pemilik)",
                ),
                User(
                    username=os.getenv("EMPLOYEE_USERNAME", "omheri"),
                    password=hash_password(employee_password),
                    role="pegawai",
                    full_name="Om Heri (Pegawai)",
                ),
            ])

        if db.query(Item).count() == 0:
            db.add_all([
                Item(name="Aqua", initial_stock=50, purchase_price=15000,
                     selling_price=19000, min_stock=10),
                Item(name="Vit", initial_stock=40, purchase_price=12000,
                     selling_price=16000, min_stock=10),
                Item(name="Isi Ulang", initial_stock=100, purchase_price=3000,
                     selling_price=5000, min_stock=20),
                Item(name="Gas 12 KG", initial_stock=15, purchase_price=180000,
                     selling_price=200000, min_stock=3),
                Item(name="Gas 3 KG", initial_stock=30, purchase_price=18000,
                     selling_price=22000, min_stock=5),
            ])

        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


if __name__ == "__main__":
    init_db()
    print("Database initialized successfully.")
