import os
import io
import csv
from datetime import date
from typing import Optional
from fastapi import FastAPI, Depends, Form, Request, status, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse, FileResponse, Response
from pydantic import BaseModel
from starlette.middleware.sessions import SessionMiddleware
from starlette.middleware.base import BaseHTTPMiddleware
from sqlalchemy.orm import Session
from sqlalchemy import or_, func
from sqlalchemy.exc import IntegrityError
import bcrypt

from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.util import get_remote_address
from slowapi.errors import RateLimitExceeded

from database import engine, get_db, Base
import models

# ---------------------------------------------------------
# Database Initialization
# ---------------------------------------------------------
Base.metadata.create_all(bind=engine)

# ---------------------------------------------------------
# Security & Native Bcrypt Helpers
# ---------------------------------------------------------
def verify_password(plain_password: str, hashed_password: str) -> bool:
    password_bytes = plain_password.encode("utf-8")[:72]
    hashed_bytes = hashed_password.encode("utf-8")
    return bcrypt.checkpw(password_bytes, hashed_bytes)

def get_password_hash(password: str) -> str:
    password_bytes = password.encode("utf-8")[:72]
    salt = bcrypt.gensalt()
    return bcrypt.hashpw(password_bytes, salt).decode("utf-8")

def init_default_users():
    """Seeds default accounts with bcrypt hashes if the users table is empty."""
    db: Session = next(get_db())
    try:
        if db.query(models.User).count() == 0:
            usher_user = models.User(
                username="usher",
                hashed_password=get_password_hash(os.getenv("USHER_PASSWORD", "usher123@cfcc")),
                role="usher",
                full_name="Default Usher",
                is_active=True
            )
            leader_user = models.User(
                username="pastor",
                hashed_password=get_password_hash(os.getenv("LEADER_PASSWORD", "pastor123@cfcc")),
                role="leader",
                full_name="Pastoral Leadership",
                is_active=True
            )
            db.add_all([usher_user, leader_user])
            db.commit()
    finally:
        db.close()

init_default_users()

# ---------------------------------------------------------
# FastAPI App & Middleware Setup
# ---------------------------------------------------------
app = FastAPI(title="CFCC Attendance & Operations Portal")

# Brute-force rate limiter
limiter = Limiter(key_func=get_remote_address)
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

ENVIRONMENT = os.getenv("ENVIRONMENT", "production")
SECRET_KEY = os.getenv("SESSION_SECRET", "cfcc-super-secret-church-key-2026")
SESSION_COOKIE_NAME = "cfcc_auth_session"

class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        if ENVIRONMENT == "production":
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        return response

app.add_middleware(SecurityHeadersMiddleware)

app.add_middleware(
    SessionMiddleware,
    secret_key=SECRET_KEY,
    session_cookie=SESSION_COOKIE_NAME,
    max_age=14 * 86400,
    same_site="lax",
    https_only=(ENVIRONMENT == "production")
)

# ---------------------------------------------------------
# RBAC & Defense-in-Depth Dependencies
# ---------------------------------------------------------
def require_authenticated_user(request: Request) -> str:
    """Blocks any request without an active usher or leader session."""
    role = request.session.get("role")
    if role not in ["usher", "leader"]:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required. Please log in."
        )
    return role

def require_leader(request: Request) -> str:
    """Restricts access exclusively to Pastoral Leadership."""
    role = request.session.get("role")
    if role != "leader":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Pastoral Leadership access required."
        )
    return role

def no_cache_file(path: str) -> FileResponse:
    """Helper to prevent browser back-button caching of protected pages."""
    res = FileResponse(path)
    res.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    res.headers["Pragma"] = "no-cache"
    res.headers["Expires"] = "0"
    return res

def sanitize_csv_cell(value: Optional[str]) -> str:
    """Neutralizes spreadsheet formula injection vulnerabilities."""
    if not value:
        return ""
    val_str = str(value).strip()
    if val_str.startswith(("=", "+", "-", "@", "\t", "\r")):
        return f"'{val_str}"
    return val_str

# ---------------------------------------------------------
# Pydantic Schemas
# ---------------------------------------------------------
class CreateServiceRequest(BaseModel):
    service_name: str

class UpdateMemberRequest(BaseModel):
    member_id: int
    first_name: str
    last_name: str
    phone: Optional[str] = None
    residential_address: Optional[str] = None
    person_type: str
    category: str

class QuickRegisterRequest(BaseModel):
    first_name: str
    last_name: str
    phone: Optional[str] = None
    residential_address: Optional[str] = None
    person_type: str = "Member"
    category: str = "General"
    service_id: int

class CheckInRequest(BaseModel):
    service_id: int
    member_id: int

class UpdateFollowUpRequest(BaseModel):
    member_id: int
    follow_up_status: str
    notes: Optional[str] = None

# ---------------------------------------------------------
# Authentication & Static Page Routes
# ---------------------------------------------------------
@app.get("/login", response_class=HTMLResponse)
def serve_login(request: Request):
    if request.query_params.get("status") == "logged_out":
        request.session.clear()
        res = no_cache_file("login.html")
        res.delete_cookie(SESSION_COOKIE_NAME, path="/")
        return res

    role = request.session.get("role")
    if role == "leader":
        return RedirectResponse(url="/admin", status_code=status.HTTP_303_SEE_OTHER)
    if role == "usher":
        return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)

    return no_cache_file("login.html")

@app.post("/api/auth/login")
@limiter.limit("5/minute")
def login(
    request: Request,
    access_code: str = Form(...),
    login_type: str = Form(...),
    db: Session = Depends(get_db)
):
    target_username = "usher" if login_type == "usher" else "pastor"

    user = db.query(models.User).filter(
        models.User.username == target_username,
        models.User.is_active == True
    ).first()

    if not user or not verify_password(access_code.strip(), user.hashed_password):
        return RedirectResponse(
            url=f"/login?tab={login_type}&error=invalid",
            status_code=status.HTTP_303_SEE_OTHER
        )

    if user.role != login_type:
        return RedirectResponse(
            url=f"/login?tab={login_type}&error=invalid",
            status_code=status.HTTP_303_SEE_OTHER
        )

    request.session.clear()
    request.session["user_id"] = user.id
    request.session["username"] = user.username
    request.session["role"] = user.role

    if user.role == "leader":
        return RedirectResponse(url="/admin", status_code=status.HTTP_303_SEE_OTHER)
    return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)

@app.get("/logout")
def logout(request: Request):
    request.session.pop("role", None)
    request.session.clear()

    content = f"""
    <!DOCTYPE html>
    <html lang="en">
      <head>
        <meta charset="UTF-8">
        <meta http-equiv="Cache-Control" content="no-store, no-cache, must-revalidate, max-age=0" />
        <meta http-equiv="Pragma" content="no-cache" />
        <meta http-equiv="Expires" content="0" />
        <title>Logging Out...</title>
        <script>
          document.cookie = "{SESSION_COOKIE_NAME}=; path=/; expires=Thu, 01 Jan 1970 00:00:00 GMT; max-age=0;";
          document.cookie = "{SESSION_COOKIE_NAME}=; path=/; domain=" + window.location.hostname + "; expires=Thu, 01 Jan 1970 00:00:00 GMT; max-age=0;";
          document.cookie = "session=; path=/; expires=Thu, 01 Jan 1970 00:00:00 GMT; max-age=0;";
          document.cookie = "session=; path=/; domain=" + window.location.hostname + "; expires=Thu, 01 Jan 1970 00:00:00 GMT; max-age=0;";

          sessionStorage.clear();
          localStorage.clear();

          window.location.replace("/login?status=logged_out");
        </script>
      </head>
      <body style="font-family: sans-serif; text-align: center; padding-top: 50px; background-color: #f8fafc; color: #475569;">
        <p>Logging out, please wait...</p>
      </body>
    </html>
    """
    res = HTMLResponse(content=content, status_code=200)
    res.delete_cookie(SESSION_COOKIE_NAME, path="/")
    res.delete_cookie("session", path="/")
    res.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    res.headers["Pragma"] = "no-cache"
    return res

@app.get("/api/auth/me")
def get_current_user(request: Request):
    role = request.session.get("role")
    if not role:
        return {"authenticated": False, "role": None}
    return {"authenticated": True, "role": role}

@app.get("/")
def serve_home(request: Request):
    role = request.session.get("role")
    if role not in ["usher", "leader"]:
        return RedirectResponse(url="/login?error=unauthorized", status_code=status.HTTP_303_SEE_OTHER)
    return no_cache_file("index.html")

@app.get("/usher/dashboard")
def serve_usher_dashboard(request: Request):
    role = request.session.get("role")
    if role not in ["usher", "leader"]:
        return RedirectResponse(url="/login?error=unauthorized", status_code=status.HTTP_303_SEE_OTHER)
    return no_cache_file("usher_dashboard.html")

@app.get("/admin")
def serve_admin(request: Request):
    role = request.session.get("role")
    if role == "usher":
        return RedirectResponse(url="/?error=admin_restricted", status_code=status.HTTP_303_SEE_OTHER)
    if role != "leader":
        return RedirectResponse(url="/login?tab=leader&error=admin_required", status_code=status.HTTP_303_SEE_OTHER)
    return no_cache_file("admin.html")

@app.get("/logo.png")
def serve_logo():
    return FileResponse("logo.png")

# ---------------------------------------------------------
# Service Management Endpoints
# ---------------------------------------------------------
@app.get("/api/services")
def list_services(db: Session = Depends(get_db), _: str = Depends(require_authenticated_user)):
    services = db.query(models.Service).order_by(models.Service.id.desc()).all()
    if not services:
        today_str = date.today().strftime("%b %d, %Y")
        initial = models.Service(service_name=f"Sunday Celebration - {today_str}", is_active=True)
        db.add(initial)
        db.commit()
        db.refresh(initial)
        services = [initial]

    return [
        {
            "id": s.id,
            "service_name": s.service_name,
            "is_active": s.is_active
        }
        for s in services
    ]

@app.post("/api/services/create")
def create_service(req: CreateServiceRequest, db: Session = Depends(get_db), _: str = Depends(require_authenticated_user)):
    clean_name = req.service_name.strip()
    if not clean_name:
        raise HTTPException(status_code=400, detail="Service name cannot be empty")

    new_srv = models.Service(service_name=clean_name, is_active=True)
    db.add(new_srv)
    db.commit()
    db.refresh(new_srv)
    return {"id": new_srv.id, "service_name": new_srv.service_name}

@app.get("/api/service/active")
def get_active_service(db: Session = Depends(get_db), _: str = Depends(require_authenticated_user)):
    service = db.query(models.Service).order_by(models.Service.id.desc()).first()
    if not service:
        today_str = date.today().strftime("%b %d, %Y")
        service = models.Service(service_name=f"Sunday Celebration Service - {today_str}", is_active=True)
        db.add(service)
        db.commit()
        db.refresh(service)

    return {
        "id": service.id,
        "service_name": service.service_name,
        "name": service.service_name
    }

@app.delete("/api/services/{service_id}")
def delete_service(service_id: int, db: Session = Depends(get_db), _: str = Depends(require_leader)):
    srv = db.query(models.Service).filter(models.Service.id == service_id).first()
    if not srv:
        raise HTTPException(status_code=404, detail="Service session not found")

    total_services = db.query(models.Service).count()
    if total_services <= 1:
        raise HTTPException(status_code=400, detail="Cannot delete the only existing service session.")

    db.query(models.Attendance).filter(models.Attendance.service_id == service_id).delete()
    db.delete(srv)
    db.commit()

    return {"status": "success", "message": f"Service '{srv.service_name}' and its records have been removed."}

# ---------------------------------------------------------
# Member Profile Management
# ---------------------------------------------------------
@app.post("/api/admin/members/update")
def update_member_profile(req: UpdateMemberRequest, db: Session = Depends(get_db), _: str = Depends(require_leader)):
    member = db.query(models.Member).filter(models.Member.id == req.member_id).first()
    if not member:
        raise HTTPException(status_code=404, detail="Member record not found.")

    member.first_name = req.first_name.strip()
    member.last_name = req.last_name.strip()
    member.phone = req.phone.strip() if req.phone else None
    member.residential_address = req.residential_address.strip() if req.residential_address else None
    member.person_type = req.person_type
    member.category = req.category

    db.commit()
    db.refresh(member)
    return {"status": "success", "message": "Profile updated successfully."}

# ---------------------------------------------------------
# Check-in, Search & Registration Flow
# ---------------------------------------------------------
@app.get("/api/attendance/stats")
def get_attendance_stats(service_id: int, db: Session = Depends(get_db), _: str = Depends(require_authenticated_user)):
    total = db.query(models.Attendance).filter(models.Attendance.service_id == service_id).count()
    return {"total_checked_in": total}

@app.get("/api/members/search")
def search_members(q: str, service_id: int, db: Session = Depends(get_db), _: str = Depends(require_authenticated_user)):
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

@app.get("/api/members/roster")
def get_service_roster(service_id: int, db: Session = Depends(get_db), _: str = Depends(require_authenticated_user)):
    members = db.query(models.Member).order_by(models.Member.first_name.asc()).all()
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
            "residential_address": m.residential_address,
            "is_checked_in": m.id in checked_in_ids
        }
        for m in members
    ]

@app.post("/api/attendance/toggle")
def toggle_attendance(req: CheckInRequest, db: Session = Depends(get_db), _: str = Depends(require_authenticated_user)):
    records = db.query(models.Attendance).filter(
        models.Attendance.service_id == req.service_id,
        models.Attendance.member_id == req.member_id
    ).all()

    if records:
        for r in records:
            db.delete(r)
        db.commit()
        return {"status": "unmarked", "is_checked_in": False, "member_id": req.member_id}
    else:
        new_attendance = models.Attendance(service_id=req.service_id, member_id=req.member_id)
        db.add(new_attendance)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
        return {"status": "marked", "is_checked_in": True, "member_id": req.member_id}

@app.post("/api/members/quick-register")
def quick_register(req: QuickRegisterRequest, db: Session = Depends(get_db), _: str = Depends(require_authenticated_user)):
    clean_first = req.first_name.strip()
    clean_last = req.last_name.strip()
    clean_phone = req.phone.strip() if req.phone else None

    existing_member = None
    if clean_phone:
        existing_member = db.query(models.Member).filter(models.Member.phone == clean_phone).first()

    if not existing_member:
        existing_member = db.query(models.Member).filter(
            func.lower(models.Member.first_name) == clean_first.lower(),
            func.lower(models.Member.last_name) == clean_last.lower()
        ).first()

    if existing_member:
        attendance_exists = db.query(models.Attendance).filter(
            models.Attendance.service_id == req.service_id,
            models.Attendance.member_id == existing_member.id
        ).first()

        if not attendance_exists:
            attendance = models.Attendance(service_id=req.service_id, member_id=existing_member.id)
            db.add(attendance)
            try:
                db.commit()
            except IntegrityError:
                db.rollback()

        return {
            "status": "already_exists",
            "message": f"{existing_member.first_name} {existing_member.last_name} already exists and has been marked present!",
            "member_id": existing_member.id
        }

    new_member = models.Member(
        first_name=clean_first,
        last_name=clean_last,
        phone=clean_phone,
        residential_address=req.residential_address.strip() if req.residential_address else None,
        person_type=req.person_type,
        category=req.category
    )
    db.add(new_member)
    db.commit()
    db.refresh(new_member)

    attendance = models.Attendance(service_id=req.service_id, member_id=new_member.id)
    db.add(attendance)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()

    return {
        "status": "success",
        "message": f"{new_member.first_name} {new_member.last_name} registered and checked in successfully!",
        "member_id": new_member.id,
        "first_name": new_member.first_name,
        "last_name": new_member.last_name,
        "person_type": new_member.person_type,
        "category": new_member.category
    }

# ---------------------------------------------------------
# Pastoral Leadership Analytics & Retention Operations
# ---------------------------------------------------------
@app.get("/api/admin/stats")
def get_admin_stats(service_id: int, db: Session = Depends(get_db), _: str = Depends(require_leader)):
    """Legacy endpoint kept for backward compatibility."""
    total_checked = db.query(models.Attendance).filter(models.Attendance.service_id == service_id).count()
    total_members = db.query(models.Member).count()
    return {
        "total_checked_in": total_checked,
        "total_members": total_members
    }

@app.get("/api/admin/dashboard-stats")
def get_admin_dashboard_stats(
    service_id: int, 
    db: Session = Depends(get_db), 
    _: str = Depends(require_leader)
):
    """Provides high-level dashboard metrics for pastoral leadership."""
    total_members = db.query(models.Member).count()
    checked_in_records = db.query(models.Attendance).filter(models.Attendance.service_id == service_id).all()
    total_checked = len(checked_in_records)
    checked_in_member_ids = {r.member_id for r in checked_in_records}

    # Visitors/First-Timers checked in today
    visitors_today = 0
    if checked_in_member_ids:
        visitors_today = db.query(models.Member).filter(
            models.Member.id.in_(checked_in_member_ids),
            models.Member.person_type.ilike("%visitor%")
        ).count()

    # Department breakdown for checked-in attendees
    breakdown = {}
    if checked_in_member_ids:
        department_counts = db.query(
            models.Member.category, func.count(models.Member.id)
        ).filter(
            models.Member.id.in_(checked_in_member_ids)
        ).group_by(models.Member.category).all()
        breakdown = {cat: count for cat, count in department_counts if cat}

    absentees_count = max(0, total_members - total_checked)
    attendance_rate = round((total_checked / total_members * 100), 1) if total_members > 0 else 0.0

    return {
        "total_members": total_members,
        "total_checked_in": total_checked,
        "visitors_today": visitors_today,
        "absentees_today": absentees_count,
        "attendance_rate": attendance_rate,
        "category_breakdown": breakdown
    }

@app.get("/api/admin/visitors")
def get_visitors_pipeline(
    service_id: Optional[int] = None, 
    db: Session = Depends(get_db), 
    _: str = Depends(require_leader)
):
    """Retrieves visitors and their current assimilation pipeline status."""
    query = db.query(models.Member).filter(models.Member.person_type.ilike("%visitor%"))
    
    if service_id:
        checked_ids = db.query(models.Attendance.member_id).filter(
            models.Attendance.service_id == service_id
        ).all()
        ids = {r[0] for r in checked_ids}
        query = query.filter(models.Member.id.in_(ids))

    visitors = query.order_by(models.Member.id.desc()).limit(50).all()

    return [
        {
            "id": v.id,
            "first_name": v.first_name,
            "last_name": v.last_name,
            "phone": v.phone,
            "residential_address": v.residential_address,
            "category": v.category,
            "follow_up_status": getattr(v, "follow_up_status", "Pending Call"),
            "notes": getattr(v, "notes", "")
        }
        for v in visitors
    ]

@app.post("/api/admin/visitors/update-status")
def update_visitor_followup(
    req: UpdateFollowUpRequest, 
    db: Session = Depends(get_db), 
    _: str = Depends(require_leader)
):
    """Updates the follow-up stage or notes for a visitor."""
    member = db.query(models.Member).filter(models.Member.id == req.member_id).first()
    if not member:
        raise HTTPException(status_code=404, detail="Visitor record not found")

    if hasattr(member, "follow_up_status"):
        member.follow_up_status = req.follow_up_status
    if req.notes is not None and hasattr(member, "notes"):
        member.notes = req.notes.strip()

    db.commit()
    return {"status": "success", "message": "Follow-up status updated"}

@app.get("/api/admin/members/search")
def admin_member_search(q: str, db: Session = Depends(get_db), _: str = Depends(require_leader)):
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
def export_attendance_csv(service_id: int, db: Session = Depends(get_db), _: str = Depends(require_leader)):
    records = db.query(models.Attendance, models.Member).join(
        models.Member, models.Attendance.member_id == models.Member.id
    ).filter(models.Attendance.service_id == service_id).all()

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["First Name", "Last Name", "Phone", "Type", "Category", "Residential Address", "Checked In At"])

    for att, mem in records:
        writer.writerow([
            sanitize_csv_cell(mem.first_name),
            sanitize_csv_cell(mem.last_name),
            sanitize_csv_cell(mem.phone),
            sanitize_csv_cell(mem.person_type),
            sanitize_csv_cell(mem.category),
            sanitize_csv_cell(mem.residential_address),
            att.checked_in_at.strftime("%Y-%m-%d %H:%M:%S") if getattr(att, "checked_in_at", None) else ""
        ])

    return Response(
        content=output.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename=cfcc_service_{service_id}_attendance.csv"}
    )