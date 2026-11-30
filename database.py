import os
from sqlalchemy import create_engine, Column, Integer, String, Float, Date, DateTime, ForeignKey, Text
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker, relationship
from datetime import date, datetime

DB_PATH = "/opt/data/depot-app/depot.db"
DATABASE_URL = os.getenv("DATABASE_URL", f"sqlite:///{DB_PATH}")

if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql+psycopg2://", 1)
elif DATABASE_URL.startswith("postgresql://") and not DATABASE_URL.startswith("postgresql+"):
    DATABASE_URL = DATABASE_URL.replace("postgresql://", "postgresql+psycopg2://", 1)

connect_args = {"check_same_thread": False} if "sqlite" in DATABASE_URL else {}
engine = create_engine(DATABASE_URL, connect_args=connect_args)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True, index=True)
    username = Column(String, unique=True, index=True, nullable=False)
    password = Column(String, nullable=False) # plain or simple hashed for demo
    role = Column(String, nullable=False) # 'admin' or 'pegawai'
    full_name = Column(String, nullable=False)

class Item(Base):
    __tablename__ = "items"
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, unique=True, index=True, nullable=False)
    initial_stock = Column(Integer, default=0)
    purchase_price = Column(Float, default=0.0) # Harga modal
    selling_price = Column(Float, default=0.0) # Harga jual
    min_stock = Column(Integer, default=5) # Peringatan batas minimum

class DailyReport(Base):
    __tablename__ = "daily_reports"
    id = Column(Integer, primary_key=True, index=True)
    report_date = Column(Date, unique=True, index=True, nullable=False)
    employee_name = Column(String, nullable=False)
    notes = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.now)

    items = relationship("DailyReportItem", back_populates="report", cascade="all, delete-orphan")

class DailyReportItem(Base):
    __tablename__ = "daily_report_items"
    id = Column(Integer, primary_key=True, index=True)
    report_id = Column(Integer, ForeignKey("daily_reports.id"), nullable=False)
    item_id = Column(Integer, ForeignKey("items.id"), nullable=False)
    stock_yesterday = Column(Integer, default=0) # Sisa kemarin
    purchase_today = Column(Integer, default=0) # Pembelian hari ini
    sales_today = Column(Integer, default=0) # Penjualan hari ini
    stock_today = Column(Integer, default=0) # Sisa hari ini (calculated)
    adjustment = Column(Integer, default=0) # Penyesuaian stok fisik jika ada selisih
    adjustment_reason = Column(String, nullable=True)

    report = relationship("DailyReport", back_populates="items")
    item = relationship("Item")

class FinancialTransaction(Base):
    __tablename__ = "financial_transactions"
    id = Column(Integer, primary_key=True, index=True)
    report_date = Column(Date, index=True, nullable=False)
    type = Column(String, nullable=False) # 'pemasukan' or 'pengeluaran'
    category = Column(String, nullable=False) # 'Penjualan Tunai', 'Penjualan Utang', 'Pembayaran Utang', 'Pemasukan Lainnya', 'Pembelian Barang', 'Biaya Operasional', 'Pengeluaran Lainnya'
    description = Column(String, nullable=False)
    amount = Column(Float, nullable=False)
    created_at = Column(DateTime, default=datetime.now)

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
    item_description = Column(String, nullable=False) # Barang yang dibeli & jumlah
    total_bill = Column(Float, nullable=False)
    paid_amount = Column(Float, default=0.0)
    remaining_debt = Column(Float, nullable=False)
    status = Column(String, default="Belum Lunas") # 'Belum Lunas', 'Cicilan', 'Lunas'

    customer = relationship("Customer", back_populates="debts")
    payments = relationship("DebtPayment", back_populates="debt", cascade="all, delete-orphan")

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
    target_date = Column(Date, unique=True, index=True, nullable=False) # or monthly/daily
    target_amount = Column(Float, nullable=False) # Target rupiah harian

def init_db():
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    # Seed users if empty
    if not db.query(User).first():
        admin_user = User(username="admin", password="adminpassword123", role="admin", full_name="Om Heri (Pemilik)")
        pegawai_user = User(username="omheri", password="heripassword123", role="pegawai", full_name="Om Heri (Pegawai)")
        db.add_all([admin_user, pegawai_user])

    # Seed initial items if empty
    if not db.query(Item).first():
        items_seed = [
            Item(name="Aqua", initial_stock=50, purchase_price=15000, selling_price=19000, min_stock=10),
            Item(name="Vit", initial_stock=40, purchase_price=12000, selling_price=16000, min_stock=10),
            Item(name="Isi Ulang", initial_stock=100, purchase_price=3000, selling_price=5000, min_stock=20),
            Item(name="Gas 12 KG", initial_stock=15, purchase_price=180000, selling_price=200000, min_stock=3),
            Item(name="Gas 3 KG", initial_stock=30, purchase_price=18000, selling_price=22000, min_stock=5),
        ]
        db.add_all(items_seed)

    db.commit()
    db.close()

if __name__ == "__main__":
    init_db()
    print("Database initialized successfully.")
