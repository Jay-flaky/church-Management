import os
import io
import csv
from typing import Optional
from fastapi import FastAPI, Depends, Form, Request, status, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse, FileResponse, Response
from pydantic import BaseModel
from starlette.middleware.sessions import SessionMiddleware
from sqlalchemy.orm import Session
from sqlalchemy import or_

from database import engine, get_db, Base
import models

# Create database tables if they do not exist
Base.metadata.create_all(bind=engine)

app = FastAPI(title="CFCC Attendance Portal")

# Session Cookie Configuration
SECRET_KEY = os.getenv("SESSION_SECRET", "cfcc-super-secret-church-key-2026")
app.add_middleware(SessionMiddleware, secret_key=SECRET_KEY, max_age=14 * 86400)

CREDENTIALS = {
    "usher": {"password": "usher123@cfcc", "role": "usher"},
    "leader": {"password": "pastor123@cfcc", "role": "leader"}
}

# --- Pydantic Models ---
class QuickRegisterRequest(BaseModel):
    first_name: str
    last_name: str
    phone: Optional[str] = None
    residential_address: Optional[str] = None
    person_type: str = "Member"  # "Member" or "Visitor"
    category: str = "General"    # "Pastor", "Usher", "Youth", etc.
    service_id: int

class CheckInRequest(BaseModel):
    service_id: int
    member_id: int

# --- Authentication & Page Routes ---
@app.get("/login", response_class=HTMLResponse)
def serve_login():
    return FileResponse("login.html")

@app.post("/api/auth/login")
def login(request: Request, access_code: str = Form(...), login_type: str = Form(...)):
    user_data = CREDENTIALS.get(login_type)
    if not user_data or access_code.strip() != user_data["password"]:
        return RedirectResponse(
            url=f"/login?tab={login_type}&error=invalid",
            status_code=status.HTTP_303_SEE_OTHER
        )

    request.session["role"] = user_data["role"]
    if user_data["role"] == "leader":
        return RedirectResponse(url="/admin", status_code=status.HTTP_303_SEE_OTHER)
    return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)

@app.get("/logout")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)

@app.get("/")
def serve_home(request: Request):
    role = request.session.get("role")
    if role not in ["usher", "leader"]:
        return RedirectResponse(url="/login?error=unauthorized", status_code=status.HTTP_303_SEE_OTHER)
    return FileResponse("index.html")

@app.get("/admin")
def serve_admin(request: Request):
    role = request.session.get("role")
    if role != "leader":
        return RedirectResponse(url="/login?tab=leader&error=admin_required", status_code=status.HTTP_303_SEE_OTHER)
    return FileResponse("admin.html")

@app.get("/logo.png")
def serve_logo():
    return FileResponse("logo.png")

# --- Service & Check-In Endpoints (MySQL) ---
@app.get("/api/service/active")
def get_active_service(db: Session = Depends(get_db)):
    service = db.query(models.Service).filter(models.Service.is_active == True).first()
    if not service:
        service = models.Service(service_name="Sunday Celebration Service", is_active=True)
        db.add(service)
        db.commit()
        db.refresh(service)
    
    return {
        "id": service.id,
        "service_name": service.service_name,
        "name": service.service_name
    }

@app.get("/api/attendance/stats")
def get_attendance_stats(service_id: int, db: Session = Depends(get_db)):
    total = db.query(models.Attendance).filter(models.Attendance.service_id == service_id).count()
    return {"total_checked_in": total}

@app.get("/api/members/search")
def search_members(q: str, service_id: int, db: Session = Depends(get_db)):
    search_term = f"%{q}%"
    members = db.query(models.Member).filter(
        or_(
            models.Member.first_name.ilike(search_term),
            models.Member.last_name.ilike(search_term),
            models.Member.phone.ilike(search_term)
        )
    ).limit(20).all()

    checked_in = db.query(models.Attendance.member_id).filter(
        models.Attendance.service_id == service_id
    ).all()
    checked_in_ids = {row[0] for row in checked_in}

    return [
        {
            "id": m.id,
            "first_name": m.first_name,
            "last_name": m.last_name,
            "phone": m.phone,
            "person_type": m.person_type,
            "category": m.category,
            "is_checked_in": m.id in checked_in_ids
        }
        for m in members
    ]

# 1. Toggle Attendance (Check & Uncheck)
@app.post("/api/attendance/toggle")
def toggle_attendance(req: CheckInRequest, db: Session = Depends(get_db)):
    record = db.query(models.Attendance).filter(
        models.Attendance.service_id == req.service_id,
        models.Attendance.member_id == req.member_id
    ).first()

    if record:
        db.delete(record)
        db.commit()
        return {"status": "unmarked", "is_checked_in": False, "member_id": req.member_id}
    else:
        new_attendance = models.Attendance(service_id=req.service_id, member_id=req.member_id)
        db.add(new_attendance)
        db.commit()
        return {"status": "marked", "is_checked_in": True, "member_id": req.member_id}

# Standard check-in retained for backwards compatibility
@app.post("/api/attendance/checkin")
def check_in(req: CheckInRequest, db: Session = Depends(get_db)):
    existing = db.query(models.Attendance).filter(
        models.Attendance.service_id == req.service_id,
        models.Attendance.member_id == req.member_id
    ).first()

    if not existing:
        attendance = models.Attendance(service_id=req.service_id, member_id=req.member_id)
        db.add(attendance)
        db.commit()

    return {"status": "ok"}

# 2. Quick Register with Dropdown Fields
@app.post("/api/members/quick-register")
def quick_register(req: QuickRegisterRequest, db: Session = Depends(get_db)):
    new_member = models.Member(
        first_name=req.first_name.strip(),
        last_name=req.last_name.strip(),
        phone=req.phone.strip() if req.phone else None,
        residential_address=req.residential_address.strip() if req.residential_address else None,
        person_type=req.person_type,
        category=req.category
    )
    db.add(new_member)
    db.commit()
    db.refresh(new_member)

    # Immediately mark present upon creation
    attendance = models.Attendance(service_id=req.service_id, member_id=new_member.id)
    db.add(attendance)
    db.commit()

    return {
        "status": "success",
        "member_id": new_member.id,
        "first_name": new_member.first_name,
        "last_name": new_member.last_name,
        "person_type": new_member.person_type,
        "category": new_member.category
    }

# --- Leadership / Admin Endpoints (MySQL) ---
@app.get("/api/admin/stats")
def get_admin_stats(service_id: int, request: Request, db: Session = Depends(get_db)):
    if request.session.get("role") != "leader":
        raise HTTPException(status_code=403, detail="Leadership access required")

    total_checked = db.query(models.Attendance).filter(models.Attendance.service_id == service_id).count()
    total_members = db.query(models.Member).count()

    return {
        "total_checked_in": total_checked,
        "total_members": total_members
    }

@app.get("/api/admin/members/search")
def admin_member_search(q: str, request: Request, db: Session = Depends(get_db)):
    if request.session.get("role") != "leader":
        raise HTTPException(status_code=403, detail="Leadership access required")

    search_term = f"%{q}%"
    members = db.query(models.Member).filter(
        or_(
            models.Member.first_name.ilike(search_term),
            models.Member.last_name.ilike(search_term),
            models.Member.phone.ilike(search_term)
        )
    ).limit(20).all()

    return [
        {
            "id": m.id,
            "first_name": m.first_name,
            "last_name": m.last_name,
            "phone": m.phone,
            "person_type": m.person_type,
            "category": m.category,
            "residential_address": m.residential_address
        }
        for m in members
    ]

@app.get("/api/admin/export/attendance")
def export_attendance_csv(service_id: int, request: Request, db: Session = Depends(get_db)):
    if request.session.get("role") != "leader":
        return RedirectResponse(url="/login?error=admin_required", status_code=status.HTTP_303_SEE_OTHER)

    records = db.query(models.Attendance, models.Member).join(
        models.Member, models.Attendance.member_id == models.Member.id
    ).filter(models.Attendance.service_id == service_id).all()

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["First Name", "Last Name", "Phone", "Type", "Category", "Residential Address", "Checked In At"])

    for att, mem in records:
        writer.writerow([
            mem.first_name,
            mem.last_name,
            mem.phone or "",
            mem.person_type or "",
            mem.category or "",
            mem.residential_address or "",
            att.checked_in_at.strftime("%Y-%m-%d %H:%M:%S") if att.checked_in_at else ""
        ])

    return Response(
        content=output.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename=cfcc_service_{service_id}_attendance.csv"}
    )