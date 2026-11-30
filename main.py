import os
import hmac
import hashlib
from pathlib import Path
from datetime import date, datetime, timedelta
from urllib.parse import quote

import io
import pandas as pd
from fastapi import FastAPI, Request, Depends, Form, status
from fastapi.responses import RedirectResponse, HTMLResponse, StreamingResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session
from sqlalchemy import desc

from database import (
    SessionLocal, init_db, verify_password, hash_password,
    User, Item, DailyReport, DailyReportItem, FinancialTransaction,
    Customer, CustomerDebt, DebtPayment, SalesTarget,
)

BASE_DIR = Path(__file__).resolve().parent
TEMPLATE_DIR = BASE_DIR / "templates"

app = FastAPI(title="Sistem Manajemen Depot Galon Om Heri")
templates = Jinja2Templates(directory=str(TEMPLATE_DIR))

# Ganti SECRET_KEY di Vercel Environment Variables dengan nilai acak panjang.
SECRET_KEY = os.getenv("SECRET_KEY", "local-only-change-this-secret-key")


def _sign_username(username: str) -> str:
    signature = hmac.new(
        SECRET_KEY.encode("utf-8"),
        username.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return f"{username}.{signature}"


def _read_signed_username(cookie_value: str | None) -> str | None:
    if not cookie_value or "." not in cookie_value:
        return None
    username, signature = cookie_value.rsplit(".", 1)
    expected = _sign_username(username).rsplit(".", 1)[1]
    if hmac.compare_digest(signature, expected):
        return username
    return None


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def get_current_user(request: Request, db: Session = Depends(get_db)):
    username = _read_signed_username(request.cookies.get("session"))
    if not username:
        return None
    return db.query(User).filter(User.username == username).first()


def redirect_login():
    return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)


def safe_date(value: str | None, default: date | None = None) -> date:
    if not value:
        return default or date.today()
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return default or date.today()


def money(value) -> float:
    try:
        return max(0.0, float(value or 0))
    except (TypeError, ValueError):
        return 0.0


@app.on_event("startup")
def startup():
    init_db()


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request):
    return templates.TemplateResponse(
        request, "login.html", {"error": request.query_params.get("error")}
    )


@app.post("/login")
def login(
    request: Request,
    username: str = Form(...),
    password: str = Form(...),
    db: Session = Depends(get_db),
):
    user = db.query(User).filter(User.username == username.strip()).first()
    if not user or not verify_password(password, user.password):
        return templates.TemplateResponse(
            request,
            "login.html",
            {"error": "Username atau password salah!"},
            status_code=401,
        )

    # Upgrade password lama yang masih tersimpan sebagai teks biasa.
    if not user.password.startswith("pbkdf2_sha256$"):
        user.password = hash_password(password)
        db.commit()

    response = RedirectResponse("/", status_code=status.HTTP_303_SEE_OTHER)
    response.set_cookie(
        key="session",
        value=_sign_username(user.username),
        httponly=True,
        secure=bool(os.getenv("VERCEL")),
        samesite="lax",
        max_age=60 * 60 * 12,
        path="/",
    )
    return response


@app.get("/logout")
def logout():
    response = RedirectResponse("/login", status_code=status.HTTP_303_SEE_OTHER)
    response.delete_cookie(key="session", path="/")
    response.delete_cookie(key="username", path="/")  # hapus cookie versi lama
    return response


@app.get("/")
def index(request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if not user:
        return redirect_login()
    destination = "/dashboard" if user.role == "admin" else "/daily-report"
    return RedirectResponse(destination, status_code=status.HTTP_303_SEE_OTHER)


@app.get("/dashboard", response_class=HTMLResponse)
def dashboard(request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if not user or user.role != "admin":
        return redirect_login()

    today = date.today()
    today_report = db.query(DailyReport).filter(
        DailyReport.report_date == today
    ).first()

    items = db.query(Item).order_by(Item.id).all()
    item_stats = []
    min_stock_warnings = []
    for item in items:
        latest = (
            db.query(DailyReportItem)
            .join(DailyReport)
            .filter(DailyReportItem.item_id == item.id)
            .order_by(desc(DailyReport.report_date))
            .first()
        )
        current_stock = latest.stock_today if latest else item.initial_stock
        if current_stock <= item.min_stock:
            min_stock_warnings.append(item.name)
        item_stats.append({
            "name": item.name,
            "stock": current_stock,
            "min_stock": item.min_stock,
            "buying_price": item.purchase_price,
            "selling_price": item.selling_price,
        })

    tx_today = db.query(FinancialTransaction).filter(
        FinancialTransaction.report_date == today
    ).all()
    total_income = sum(t.amount for t in tx_today if t.type == "pemasukan")
    total_expense = sum(t.amount for t in tx_today if t.type == "pengeluaran")
    cash_received = sum(
        t.amount for t in tx_today
        if t.category in ["Penjualan Tunai", "Pembayaran Utang", "Pemasukan Lainnya"]
    )

    week_ago = today - timedelta(days=7)
    month_ago = today - timedelta(days=30)
    sales_week = db.query(FinancialTransaction).filter(
        FinancialTransaction.report_date >= week_ago,
        FinancialTransaction.category.in_(["Penjualan Tunai", "Penjualan Utang"]),
    ).all()
    sales_month = db.query(FinancialTransaction).filter(
        FinancialTransaction.report_date >= month_ago,
        FinancialTransaction.category.in_(["Penjualan Tunai", "Penjualan Utang"]),
    ).all()
    total_sales_week = sum(t.amount for t in sales_week)
    total_sales_month = sum(t.amount for t in sales_month)
    total_sales_today = sum(
        t.amount for t in tx_today
        if t.category in ["Penjualan Tunai", "Penjualan Utang"]
    )

    debts = db.query(CustomerDebt).filter(CustomerDebt.status != "Lunas").all()
    total_debt = sum(d.remaining_debt for d in debts)
    debt_customers_count = len({d.customer_id for d in debts})
    top_debts = (
        db.query(CustomerDebt)
        .filter(CustomerDebt.status != "Lunas")
        .order_by(desc(CustomerDebt.remaining_debt))
        .limit(5)
        .all()
    )

    target_obj = db.query(SalesTarget).filter(
        SalesTarget.target_date == today
    ).first()
    target_amount = target_obj.target_amount if target_obj else 500000
    target_percentage = (
        total_sales_today / target_amount * 100 if target_amount > 0 else 0
    )

    return templates.TemplateResponse(request, "dashboard.html", {
        "user": user, "today": today, "item_stats": item_stats,
        "min_stock_warnings": min_stock_warnings,
        "total_income": total_income, "total_expense": total_expense,
        "cash_received": cash_received, "total_sales_today": total_sales_today,
        "total_sales_week": total_sales_week, "total_sales_month": total_sales_month,
        "total_debt": total_debt, "debt_customers_count": debt_customers_count,
        "top_debts": top_debts, "target_amount": target_amount,
        "target_percentage": min(target_percentage, 100),
        "target_percentage_raw": target_percentage, "today_report": today_report,
    })


@app.get("/daily-report", response_class=HTMLResponse)
def daily_report_page(
    request: Request,
    report_date: str | None = None,
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    if not user:
        return redirect_login()

    rep_date = safe_date(report_date)
    report = db.query(DailyReport).filter(
        DailyReport.report_date == rep_date
    ).first()
    items = db.query(Item).order_by(Item.id).all()
    item_rows = []

    for item in items:
        sisa_kemarin = pembelian = penjualan = adjustment = 0
        adjustment_reason = ""
        if report:
            rep_item = db.query(DailyReportItem).filter(
                DailyReportItem.report_id == report.id,
                DailyReportItem.item_id == item.id,
            ).first()
            if rep_item:
                sisa_kemarin = rep_item.stock_yesterday
                pembelian = rep_item.purchase_today
                penjualan = rep_item.sales_today
                adjustment = rep_item.adjustment
                adjustment_reason = rep_item.adjustment_reason or ""
        else:
            prev_report = (
                db.query(DailyReport)
                .filter(DailyReport.report_date < rep_date)
                .order_by(desc(DailyReport.report_date))
                .first()
            )
            if prev_report:
                prev_item = db.query(DailyReportItem).filter(
                    DailyReportItem.report_id == prev_report.id,
                    DailyReportItem.item_id == item.id,
                ).first()
                sisa_kemarin = prev_item.stock_today if prev_item else item.initial_stock
            else:
                sisa_kemarin = item.initial_stock

        item_rows.append({
            "item_id": item.id, "name": item.name,
            "sisa_kemarin": sisa_kemarin, "pembelian": pembelian,
            "penjualan": penjualan, "adjustment": adjustment,
            "adjustment_reason": adjustment_reason,
            "sisa_hari_ini": sisa_kemarin + pembelian - penjualan + adjustment,
        })

    transactions = db.query(FinancialTransaction).filter(
        FinancialTransaction.report_date == rep_date
    ).all()
    customers = db.query(Customer).order_by(Customer.name).all()

    return templates.TemplateResponse(request, "daily_report.html", {
        "user": user, "rep_date": rep_date, "report": report,
        "item_rows": item_rows, "transactions": transactions,
        "customers": customers,
        "success": request.query_params.get("success"),
        "error": request.query_params.get("error"),
    })


@app.post("/daily-report/submit")
async def submit_daily_report(request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if not user:
        return redirect_login()

    form = await request.form()
    report_date_str = form.get("report_date")
    rep_date = safe_date(report_date_str)
    employee_name = str(form.get("employee_name") or user.full_name)
    notes = str(form.get("notes") or "")

    existing_report = db.query(DailyReport).filter(
        DailyReport.report_date == rep_date
    ).first()

    if existing_report and user.role == "pegawai" and rep_date < date.today():
        message = quote("Akses ditolak: laporan tanggal lalu hanya dapat diubah Admin.")
        return RedirectResponse(
            f"/daily-report?report_date={rep_date}&error={message}",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    try:
        report = existing_report
        if not report:
            report = DailyReport(
                report_date=rep_date, employee_name=employee_name, notes=notes
            )
            db.add(report)
            db.flush()
        else:
            report.employee_name = employee_name
            report.notes = notes
            db.query(DailyReportItem).filter(
                DailyReportItem.report_id == report.id
            ).delete(synchronize_session=False)

        for item in db.query(Item).all():
            sisa = int(form.get(f"sisa_kemarin_{item.id}", 0) or 0)
            beli = int(form.get(f"pembelian_{item.id}", 0) or 0)
            jual = int(form.get(f"penjualan_{item.id}", 0) or 0)
            adjustment = int(form.get(f"adjustment_{item.id}", 0) or 0)
            reason = str(form.get(f"adjustment_reason_{item.id}") or "")
            if min(sisa, beli, jual) < 0:
                raise ValueError("Jumlah stok tidak boleh negatif.")
            stock_today = sisa + beli - jual + adjustment
            if stock_today < 0:
                raise ValueError(f"Stok akhir {item.name} tidak boleh negatif.")

            db.add(DailyReportItem(
                report_id=report.id, item_id=item.id,
                stock_yesterday=sisa, purchase_today=beli,
                sales_today=jual, stock_today=stock_today,
                adjustment=adjustment, adjustment_reason=reason,
            ))

        db.query(FinancialTransaction).filter(
            FinancialTransaction.report_date == rep_date
        ).delete(synchronize_session=False)

        fields = [
            ("pemasukan", "Penjualan Tunai", "penjualan_tunai"),
            ("pemasukan", "Penjualan Utang", "penjualan_utang"),
            ("pemasukan", "Pembayaran Utang", "pembayaran_utang"),
            ("pemasukan", "Pemasukan Lainnya", "pemasukan_lainnya"),
            ("pengeluaran", "Pembelian Barang", "pembelian_barang"),
            ("pengeluaran", "Biaya BBM", "biaya_bbm"),
            ("pengeluaran", "Biaya Isi Ulang", "biaya_isi_ulang"),
            ("pengeluaran", "Biaya Operasional", "biaya_operasional"),
        ]
        for tx_type, category, field_name in fields:
            amount = money(form.get(field_name, 0))
            if amount > 0:
                description = str(form.get(f"{field_name}_desc") or category)
                db.add(FinancialTransaction(
                    report_date=rep_date, type=tx_type, category=category,
                    description=description, amount=amount,
                ))

        db.commit()
    except Exception as exc:
        db.rollback()
        message = quote(str(exc)[:180])
        return RedirectResponse(
            f"/daily-report?report_date={rep_date}&error={message}",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    message = quote("Laporan harian berhasil disimpan!")
    return RedirectResponse(
        f"/daily-report?report_date={rep_date}&success={message}",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@app.get("/items", response_class=HTMLResponse)
def items_page(request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if not user or user.role != "admin":
        return redirect_login()
    items = db.query(Item).order_by(Item.id).all()
    return templates.TemplateResponse(request, "items.html", {
        "user": user, "items": items,
        "success": request.query_params.get("success"),
    })


@app.post("/items/update")
def update_items(
    request: Request, item_id: int = Form(...),
    initial_stock: int = Form(...), purchase_price: float = Form(...),
    selling_price: float = Form(...), min_stock: int = Form(...),
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    if not user or user.role != "admin":
        return redirect_login()
    item = db.query(Item).filter(Item.id == item_id).first()
    if item and min(initial_stock, purchase_price, selling_price, min_stock) >= 0:
        item.initial_stock = initial_stock
        item.purchase_price = purchase_price
        item.selling_price = selling_price
        item.min_stock = min_stock
        db.commit()
    return RedirectResponse(
        "/items?success=Item%20berhasil%20diperbarui",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@app.get("/customers", response_class=HTMLResponse)
def customers_page(request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if not user:
        return redirect_login()
    customers = db.query(Customer).order_by(Customer.name).all()
    debts = db.query(CustomerDebt).order_by(desc(CustomerDebt.transaction_date)).all()
    return templates.TemplateResponse(request, "customers.html", {
        "user": user, "customers": customers, "debts": debts,
        "success": request.query_params.get("success"), "today": date.today(),
    })


@app.post("/customers/add")
def add_customer(
    request: Request, name: str = Form(...), phone: str = Form(""),
    address: str = Form(""), db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    if not user:
        return redirect_login()
    name = name.strip()
    if name and not db.query(Customer).filter(Customer.name == name).first():
        db.add(Customer(name=name, phone=phone.strip(), address=address.strip()))
        db.commit()
    return RedirectResponse(
        "/customers?success=Pelanggan%20berhasil%20ditambahkan",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@app.post("/debts/add")
def add_debt(
    request: Request, customer_id: int = Form(...),
    transaction_date: str = Form(...), item_description: str = Form(...),
    total_bill: float = Form(...), paid_amount: float = Form(0.0),
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    if not user:
        return redirect_login()

    customer = db.query(Customer).filter(Customer.id == customer_id).first()
    if not customer or total_bill <= 0 or paid_amount < 0 or paid_amount > total_bill:
        return RedirectResponse(
            "/customers?success=Data%20utang%20tidak%20valid",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    t_date = safe_date(transaction_date)
    remaining = total_bill - paid_amount
    debt = CustomerDebt(
        customer_id=customer_id, transaction_date=t_date,
        item_description=item_description.strip(), total_bill=total_bill,
        paid_amount=paid_amount, remaining_debt=remaining,
        status="Lunas" if remaining == 0 else ("Cicilan" if paid_amount else "Belum Lunas"),
    )
    db.add(debt)
    db.flush()

    if paid_amount > 0:
        db.add(DebtPayment(
            debt_id=debt.id, payment_date=t_date,
            amount=paid_amount, notes="Pembayaran awal",
        ))
        db.add(FinancialTransaction(
            report_date=t_date, type="pemasukan",
            category="Pembayaran Utang",
            description=f"Pembayaran awal utang {customer.name}",
            amount=paid_amount,
        ))

    db.commit()
    return RedirectResponse(
        "/customers?success=Catatan%20utang%20berhasil%20ditambahkan",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@app.post("/debts/{debt_id}/pay")
def pay_debt(
    request: Request, debt_id: int,
    payment_date: str = Form(...), amount: float = Form(...),
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    if not user:
        return redirect_login()

    debt = db.query(CustomerDebt).filter(CustomerDebt.id == debt_id).first()
    if not debt or amount <= 0 or amount > debt.remaining_debt:
        return RedirectResponse(
            "/customers?success=Nominal%20pembayaran%20tidak%20valid",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    p_date = safe_date(payment_date)
    debt.paid_amount += amount
    debt.remaining_debt = max(0.0, debt.total_bill - debt.paid_amount)
    debt.status = "Lunas" if debt.remaining_debt == 0 else "Cicilan"

    db.add(DebtPayment(
        debt_id=debt.id, payment_date=p_date,
        amount=amount, notes="Cicilan pembayaran",
    ))
    customer_name = debt.customer.name if debt.customer else f"ID {debt.customer_id}"
    db.add(FinancialTransaction(
        report_date=p_date, type="pemasukan",
        category="Pembayaran Utang",
        description=f"Cicilan utang oleh {customer_name}",
        amount=amount,
    ))
    db.commit()

    return RedirectResponse(
        "/customers?success=Pembayaran%20cicilan%20berhasil%20dicatat",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@app.get("/targets", response_class=HTMLResponse)
def targets_page(request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if not user or user.role != "admin":
        return redirect_login()
    today = date.today()
    target_obj = db.query(SalesTarget).filter(
        SalesTarget.target_date == today
    ).first()
    target_amount = target_obj.target_amount if target_obj else 500000
    return templates.TemplateResponse(request, "targets.html", {
        "user": user, "target_date": today, "target_amount": target_amount,
        "success": request.query_params.get("success"),
    })


@app.post("/targets/update")
def update_target(
    request: Request, target_date: str = Form(...),
    target_amount: float = Form(...), db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    if not user or user.role != "admin":
        return redirect_login()
    if target_amount < 0:
        return RedirectResponse("/targets", status_code=status.HTTP_303_SEE_OTHER)
    t_date = safe_date(target_date)
    target_obj = db.query(SalesTarget).filter(
        SalesTarget.target_date == t_date
    ).first()
    if target_obj:
        target_obj.target_amount = target_amount
    else:
        db.add(SalesTarget(target_date=t_date, target_amount=target_amount))
    db.commit()
    return RedirectResponse(
        "/targets?success=Target%20penjualan%20berhasil%20diperbarui",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@app.get("/history", response_class=HTMLResponse)
def history_page(
    request: Request, start_date: str | None = None,
    end_date: str | None = None, db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    if not user:
        return redirect_login()
    query = db.query(DailyReport)
    if start_date:
        query = query.filter(DailyReport.report_date >= safe_date(start_date))
    if end_date:
        query = query.filter(DailyReport.report_date <= safe_date(end_date))
    reports = query.order_by(desc(DailyReport.report_date)).all()
    return templates.TemplateResponse(request, "history.html", {
        "user": user, "reports": reports,
        "start_date": start_date or "", "end_date": end_date or "",
    })


@app.get("/history/export/excel")
def export_excel(request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if not user:
        return redirect_login()

    reports = db.query(DailyReport).order_by(
        desc(DailyReport.report_date)
    ).all()
    data = []
    for report in reports:
        for report_item in report.items:
            data.append({
                "Tanggal": report.report_date,
                "Pegawai": report.employee_name,
                "Item": report_item.item.name if report_item.item else "",
                "Sisa Kemarin": report_item.stock_yesterday,
                "Pembelian": report_item.purchase_today,
                "Penjualan": report_item.sales_today,
                "Penyesuaian": report_item.adjustment,
                "Sisa Hari Ini": report_item.stock_today,
                "Catatan": report.notes,
            })

    df = pd.DataFrame(data, columns=[
        "Tanggal", "Pegawai", "Item", "Sisa Kemarin", "Pembelian",
        "Penjualan", "Penyesuaian", "Sisa Hari Ini", "Catatan",
    ])
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name="Laporan Harian")
    output.seek(0)

    headers = {
        "Content-Disposition": 'attachment; filename="laporan_depot_galon.xlsx"'
    }
    return StreamingResponse(
        output,
        headers=headers,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
