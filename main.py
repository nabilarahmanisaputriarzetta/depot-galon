from fastapi import FastAPI, Request, Depends, Form, HTTPException, status, Response
from fastapi.responses import RedirectResponse, HTMLResponse, StreamingResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session
from datetime import date, datetime, timedelta
import io
import pandas as pd

from database import SessionLocal, init_db, User, Item, DailyReport, DailyReportItem, FinancialTransaction, Customer, CustomerDebt, DebtPayment, SalesTarget

init_db()

app = FastAPI(title="Sistem Manajemen Depot Galon Om Heri")

templates = Jinja2Templates(directory="/opt/data/depot-app/templates")

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

def get_current_user(request: Request, db: Session = Depends(get_db)):
    username = request.cookies.get("username")
    if not username:
        return None
    return db.query(User).filter(User.username == username).first()

@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request):
    return templates.TemplateResponse(request, "login.html", {"error": None})

@app.post("/login")
def login(request: Request, username: str = Form(...), password: str = Form(...), db: Session = Depends(get_db)):
    user = db.query(User).filter(User.username == username, User.password == password).first()
    if not user:
        return templates.TemplateResponse(request, "login.html", {"error": "Username atau password salah!"})
    
    response = RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)
    response.set_cookie(key="username", value=user.username)
    return response

@app.get("/logout")
def logout():
    response = RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)
    response.delete_cookie(key="username")
    return response

@app.get("/")
def index(request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if not user:
        return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)
    
    if user.role == "admin":
        return RedirectResponse(url="/dashboard", status_code=status.HTTP_303_SEE_OTHER)
    else:
        return RedirectResponse(url="/daily-report", status_code=status.HTTP_303_SEE_OTHER)

@app.get("/dashboard", response_class=HTMLResponse)
def dashboard(request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if not user or user.role != "admin":
        return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)
    
    today = date.today()
    today_report = db.query(DailyReport).filter(DailyReport.report_date == today).first()
    
    items = db.query(Item).all()
    item_stats = []
    min_stock_warnings = []
    for item in items:
        latest_rep_item = db.query(DailyReportItem).join(DailyReport).filter(DailyReportItem.item_id == item.id).order_by(DailyReport.report_date.desc()).first()
        current_stock = latest_rep_item.stock_today if latest_rep_item else item.initial_stock
        if current_stock <= item.min_stock:
            min_stock_warnings.append(item.name)
        item_stats.append({
            "name": item.name,
            "stock": current_stock,
            "min_stock": item.min_stock,
            "buying_price": item.purchase_price,
            "selling_price": item.selling_price
        })

    tx_today = db.query(FinancialTransaction).filter(FinancialTransaction.report_date == today).all()
    total_income = sum([t.amount for t in tx_today if t.type == 'pemasukan'])
    total_expense = sum([t.amount for t in tx_today if t.type == 'pengeluaran'])
    cash_received = sum([t.amount for t in tx_today if t.category in ['Penjualan Tunai', 'Pembayaran Utang', 'Pemasukan Lainnya']])

    week_ago = today - timedelta(days=7)
    month_ago = today - timedelta(days=30)
    sales_week = db.query(FinancialTransaction).filter(FinancialTransaction.report_date >= week_ago, FinancialTransaction.category.in_(['Penjualan Tunai', 'Penjualan Utang'])).all()
    sales_month = db.query(FinancialTransaction).filter(FinancialTransaction.report_date >= month_ago, FinancialTransaction.category.in_(['Penjualan Tunai', 'Penjualan Utang'])).all()
    total_sales_week = sum([s.amount for s in sales_week])
    total_sales_month = sum([s.amount for s in sales_month])
    total_sales_today = sum([t.amount for t in tx_today if t.category in ['Penjualan Tunai', 'Penjualan Utang']])

    debts = db.query(CustomerDebt).filter(CustomerDebt.status != 'Lunas').all()
    total_debt = sum([d.remaining_debt for d in debts])
    debt_customers_count = len(set([d.customer_id for d in debts]))
    top_debts = db.query(CustomerDebt).filter(CustomerDebt.status != 'Lunas').order_by(CustomerDebt.remaining_debt.desc()).limit(5).all()

    target_obj = db.query(SalesTarget).filter(SalesTarget.target_date == today).first()
    target_amount = target_obj.target_amount if target_obj else 500000
    target_percentage = (total_sales_today / target_amount * 100) if target_amount > 0 else 0

    return templates.TemplateResponse(request, "dashboard.html", {
        "user": user,
        "today": today,
        "item_stats": item_stats,
        "min_stock_warnings": min_stock_warnings,
        "total_income": total_income,
        "total_expense": total_expense,
        "cash_received": cash_received,
        "total_sales_today": total_sales_today,
        "total_sales_week": total_sales_week,
        "total_sales_month": total_sales_month,
        "total_debt": total_debt,
        "debt_customers_count": debt_customers_count,
        "top_debts": top_debts,
        "target_amount": target_amount,
        "target_percentage": min(target_percentage, 100),
        "target_percentage_raw": target_percentage,
        "today_report": today_report
    })

@app.get("/daily-report", response_class=HTMLResponse)
def daily_report_page(request: Request, report_date: str = None, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if not user:
        return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)
    
    rep_date = datetime.strptime(report_date, "%Y-%m-%d").date() if report_date else date.today()
    report = db.query(DailyReport).filter(DailyReport.report_date == rep_date).first()
    items = db.query(Item).all()
    
    item_rows = []
    for item in items:
        sisa_kemarin = 0
        pembelian = 0
        penjualan = 0
        adjustment = 0
        adjustment_reason = ""
        
        if report:
            rep_item = db.query(DailyReportItem).filter(DailyReportItem.report_id == report.id, DailyReportItem.item_id == item.id).first()
            if rep_item:
                sisa_kemarin = rep_item.stock_yesterday
                pembelian = rep_item.purchase_today
                penjualan = rep_item.sales_today
                adjustment = rep_item.adjustment
                adjustment_reason = rep_item.adjustment_reason or ""
        else:
            prev_report = db.query(DailyReport).filter(DailyReport.report_date < rep_date).order_by(DailyReport.report_date.desc()).first()
            if prev_report:
                prev_item = db.query(DailyReportItem).filter(DailyReportItem.report_id == prev_report.id, DailyReportItem.item_id == item.id).first()
                if prev_item:
                    sisa_kemarin = prev_item.stock_today
            else:
                sisa_kemarin = item.initial_stock

        item_rows.append({
            "item_id": item.id,
            "name": item.name,
            "sisa_kemarin": sisa_kemarin,
            "pembelian": pembelian,
            "penjualan": penjualan,
            "adjustment": adjustment,
            "adjustment_reason": adjustment_reason,
            "sisa_hari_ini": sisa_kemarin + pembelian - penjualan + adjustment
        })

    transactions = db.query(FinancialTransaction).filter(FinancialTransaction.report_date == rep_date).all()
    customers = db.query(Customer).all()

    return templates.TemplateResponse(request, "daily_report.html", {
        "user": user,
        "rep_date": rep_date,
        "report": report,
        "item_rows": item_rows,
        "transactions": transactions,
        "customers": customers,
        "success": request.query_params.get("success"),
        "error": request.query_params.get("error")
    })

@app.post("/daily-report/submit")
async def submit_daily_report(request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if not user:
        return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)
    
    form = await request.form()
    report_date_str = form.get("report_date")
    employee_name = form.get("employee_name")
    notes = form.get("notes", "")
    rep_date = datetime.strptime(report_date_str, "%Y-%m-%d").date()

    # Security check: if report exists and user is pegawai trying to edit past report, block
    existing_report = db.query(DailyReport).filter(DailyReport.report_date == rep_date).first()
    if existing_report and user.role == 'pegawai' and rep_date < date.today():
        return RedirectResponse(url=f"/daily-report?report_date={report_date_str}&error=Akses ditolak: Laporan tanggal lalu terkunci dan hanya dapat diubah oleh Admin.", status_code=status.HTTP_303_SEE_OTHER)

    report = existing_report
    if not report:
        report = DailyReport(report_date=rep_date, employee_name=employee_name, notes=notes)
        db.add(report)
        db.commit()
        db.refresh(report)
    else:
        report.employee_name = employee_name
        report.notes = notes
        db.commit()
        db.query(DailyReportItem).filter(DailyReportItem.report_id == report.id).delete()

    items = db.query(Item).all()
    for item in items:
        sisa_kemarin = int(form.get(f"sisa_kemarin_{item.id}", 0))
        pembelian = int(form.get(f"pembelian_{item.id}", 0))
        penjualan = int(form.get(f"penjualan_{item.id}", 0))
        adjustment = int(form.get(f"adjustment_{item.id}", 0) or 0)
        adjustment_reason = form.get(f"adjustment_reason_{item.id}", "")
        
        stock_today = sisa_kemarin + pembelian - penjualan + adjustment

        rep_item = DailyReportItem(
            report_id=report.id,
            item_id=item.id,
            stock_yesterday=sisa_kemarin,
            purchase_today=pembelian,
            sales_today=penjualan,
            stock_today=stock_today,
            adjustment=adjustment,
            adjustment_reason=adjustment_reason
        )
        db.add(rep_item)

    db.query(FinancialTransaction).filter(FinancialTransaction.report_date == rep_date).delete()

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

    for f_type, category, field_name in fields:
        amount_str = form.get(field_name, "0")
        amount = float(amount_str) if amount_str else 0.0
        if amount > 0:
            desc = form.get(f"{field_name}_desc", category)
            tx = FinancialTransaction(
                report_date=rep_date,
                type=f_type,
                category=category,
                description=desc,
                amount=amount
            )
            db.add(tx)

    db.commit()
    return RedirectResponse(url=f"/daily-report?report_date={report_date_str}&success=Laporan harian berhasil disimpan dan dikunci!", status_code=status.HTTP_303_SEE_OTHER)

@app.get("/items", response_class=HTMLResponse)
def items_page(request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if not user or user.role != "admin":
        return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)
    items = db.query(Item).all()
    return templates.TemplateResponse(request, "items.html", {"user": user, "items": items, "success": request.query_params.get("success")})

@app.post("/items/update")
def update_items(
    request: Request,
    item_id: int = Form(...),
    initial_stock: int = Form(...),
    purchase_price: float = Form(...),
    selling_price: float = Form(...),
    min_stock: int = Form(...),
    db: Session = Depends(get_db)
):
    user = get_current_user(request, db)
    if not user or user.role != "admin":
        return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)
    
    item = db.query(Item).filter(Item.id == item_id).first()
    if item:
        item.initial_stock = initial_stock
        item.purchase_price = purchase_price
        item.selling_price = selling_price
        item.min_stock = min_stock
        db.commit()
    
    return RedirectResponse(url="/items?success=Item berhasil diperbarui!", status_code=status.HTTP_303_SEE_OTHER)

@app.get("/customers", response_class=HTMLResponse)
def customers_page(request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if not user:
        return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)
    
    customers = db.query(Customer).all()
    debts = db.query(CustomerDebt).all()
    return templates.TemplateResponse(request, "customers.html", {
        "user": user,
        "customers": customers,
        "debts": debts,
        "success": request.query_params.get("success"),
        "today": date.today()
    })

@app.post("/customers/add")
def add_customer(
    request: Request,
    name: str = Form(...),
    phone: str = Form(""),
    address: str = Form(""),
    db: Session = Depends(get_db)
):
    user = get_current_user(request, db)
    if not user:
        return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)
    
    existing = db.query(Customer).filter(Customer.name == name).first()
    if not existing:
        cust = Customer(name=name, phone=phone, address=address)
        db.add(cust)
        db.commit()
    
    return RedirectResponse(url="/customers?success=Pelanggan berhasil ditambahkan!", status_code=status.HTTP_303_SEE_OTHER)

@app.post("/debts/add")
def add_debt(
    request: Request,
    customer_id: int = Form(...),
    transaction_date: str = Form(...),
    item_description: str = Form(...),
    total_bill: float = Form(...),
    paid_amount: float = Form(0.0),
    db: Session = Depends(get_db)
):
    user = get_current_user(request, db)
    if not user:
        return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)
    
    t_date = datetime.strptime(transaction_date, "%Y-%m-%d").date()
    remaining = total_bill - paid_amount
    status_str = "Lunas" if remaining <= 0 else ("Cicilan" if paid_amount > 0 else "Belum Lunas")
    
    debt = CustomerDebt(
        customer_id=customer_id,
        transaction_date=t_date,
        item_description=item_description,
        total_bill=total_bill,
        paid_amount=paid_amount,
        remaining_debt=max(0.0, remaining),
        status=status_str
    )
    db.add(debt)
    db.commit()
    
    return RedirectResponse(url="/customers?success=Catatan utang berhasil ditambahkan!", status_code=status.HTTP_303_SEE_OTHER)

@app.post("/debts/{debt_id}/pay")
def pay_debt(
    request: Request,
    debt_id: int,
    payment_date: str = Form(...),
    amount: float = Form(...),
    db: Session = Depends(get_db)
):
    user = get_current_user(request, db)
    if not user:
        return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)
    
    debt = db.query(CustomerDebt).filter(CustomerDebt.id == debt_id).first()
    if debt:
        p_date = datetime.strptime(payment_date, "%Y-%m-%d").date()
        payment = DebtPayment(
            debt_id=debt.id,
            payment_date=p_date,
            amount=amount,
            notes="Cicilan pembayaran"
        )
        db.add(payment)
        
        debt.paid_amount += amount
        debt.remaining_debt = max(0.0, debt.total_bill - debt.paid_amount)
        if debt.remaining_debt <= 0:
            debt.status = "Lunas"
        else:
            debt.status = "Cicilan"
        
        db.commit()

        tx = FinancialTransaction(
            report_date=p_date,
            type="pemasukan",
            category="Pembayaran Utang",
            description=f"Cicilan utang oleh pelanggan ID {debt.customer_id}",
            amount=amount
        )
        db.add(tx)
        db.commit()

    return RedirectResponse(url="/customers?success=Pembayaran cicilan berhasil dicatat!", status_code=status.HTTP_303_SEE_OTHER)

@app.get("/targets", response_class=HTMLResponse)
def targets_page(request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if not user or user.role != "admin":
        return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)
    
    today = date.today()
    target_obj = db.query(SalesTarget).filter(SalesTarget.target_date == today).first()
    target_amount = target_obj.target_amount if target_obj else 500000
    
    return templates.TemplateResponse(request, "targets.html", {
        "user": user,
        "target_date": today,
        "target_amount": target_amount,
        "success": request.query_params.get("success")
    })

@app.post("/targets/update")
def update_target(
    request: Request,
    target_date: str = Form(...),
    target_amount: float = Form(...),
    db: Session = Depends(get_db)
):
    user = get_current_user(request, db)
    if not user or user.role != "admin":
        return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)
    
    t_date = datetime.strptime(target_date, "%Y-%m-%d").date()
    target_obj = db.query(SalesTarget).filter(SalesTarget.target_date == t_date).first()
    if target_obj:
        target_obj.target_amount = target_amount
    else:
        target_obj = SalesTarget(target_date=t_date, target_amount=target_amount)
        db.add(target_obj)
    db.commit()
    
    return RedirectResponse(url="/targets?success=Target penjualan berhasil diperbarui!", status_code=status.HTTP_303_SEE_OTHER)

@app.get("/history", response_class=HTMLResponse)
def history_page(request: Request, start_date: str = None, end_date: str = None, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if not user:
        return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)
    
    query = db.query(DailyReport)
    if start_date:
        query = query.filter(DailyReport.report_date >= datetime.strptime(start_date, "%Y-%m-%d").date())
    if end_date:
        query = query.filter(DailyReport.report_date <= datetime.strptime(end_date, "%Y-%m-%d").date())
    
    reports = query.order_by(DailyReport.report_date.desc()).all()
    
    return templates.TemplateResponse(request, "history.html", {
        "user": user,
        "reports": reports,
        "start_date": start_date or "",
        "end_date": end_date or ""
    })

@app.get("/history/export/excel")
def export_excel(db: Session = Depends(get_db)):
    reports = db.query(DailyReport).order_by(DailyReport.report_date.desc()).all()
    data = []
    for r in reports:
        for ri in r.items:
            data.append({
                "Tanggal": r.report_date,
                "Pegawai": r.employee_name,
                "Item": ri.item.name,
                "Sisa Kemarin": ri.stock_yesterday,
                "Pembelian": ri.purchase_today,
                "Penjualan": ri.sales_today,
                "Sisa Hari Ini": ri.stock_today,
                "Catatan": r.notes
            })
    
    df = pd.DataFrame(data)
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine='openpyxl') as writer:
        df.to_excel(writer, index=False, sheet_name='Laporan Harian')
    output.seek(0)
    
    headers = {'Content-Disposition': 'attachment; filename="laporan_depot_galon.xlsx"'}
    return StreamingResponse(output, headers=headers, media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
