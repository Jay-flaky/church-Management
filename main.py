import os
from typing import Optional
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel
from supabase import create_client, Client

load_dotenv()

app = FastAPI(title="Church Attendance API")

# Serve the check-in web app directly at root
@app.get("/")
def serve_home():
    return FileResponse("index.html")
@app.get("/logo.png")
def serve_logo():
    return FileResponse("logo.png")

# Serve the leadership/admin dashboard
@app.get("/admin")
def serve_admin():
    return FileResponse("admin.html")

# Enable CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

SUPABASE_URL = os.getenv("SUPABASE_URL") or "https://nkkvezbbxcflytatrdgh.supabase.co"
SUPABASE_KEY = os.getenv("SUPABASE_KEY") or "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJpc3MiOiJzdXBhYmFzZSIsInJlZiI6Im5ra3ZlemJieGNmbHl0YXRyZGdoIiwicm9sZSI6ImFub24iLCJpYXQiOjE3ODgzNDg4NDAsImV4cCI6MjEwMzkyNDg0MH0.08OrvIYRlAK1USQKCYJWFfylhbJMmRyVrCW-zQ2vGvc"

supabase: Client = create_client(SUPABASE_URL, SUPABASE_KEY)

class CheckInRequest(BaseModel):
    service_id: int
    member_id: int
    marked_by: Optional[str] = "Usher Phone"

class QuickRegisterMember(BaseModel):
    first_name: str
    last_name: str
    phone: Optional[str] = None
    department: Optional[str] = "First Timer"
    service_id: int

@app.get("/api/service/active")
def get_active_service():
    response = (
        supabase.table("services")
        .select("*")
        .order("created_at", desc=True)
        .limit(1)
        .execute()
    )
    if not response.data:
        raise HTTPException(status_code=404, detail="No active service found")
    return response.data[0]

@app.get("/api/members/search")
def search_members(q: str = Query(..., min_length=1), service_id: int = Query(...)):
    query = (
        supabase.table("members")
        .select("id, first_name, last_name, phone, department")
        .or_(f"first_name.ilike.%{q}%,last_name.ilike.%{q}%,phone.ilike.%{q}%")
        .limit(10)
        .execute()
    )
    members = query.data or []
    if not members:
        return []

    member_ids = [m["id"] for m in members]

    att_query = (
        supabase.table("attendance")
        .select("member_id")
        .eq("service_id", service_id)
        .in_("member_id", member_ids)
        .execute()
    )
    checked_in_ids = {row["member_id"] for row in (att_query.data or [])}

    for m in members:
        m["is_checked_in"] = m["id"] in checked_in_ids

    return members

@app.post("/api/attendance/checkin")
def check_in(req: CheckInRequest):
    payload = {
        "service_id": req.service_id,
        "member_id": req.member_id,
        "marked_by": req.marked_by,
    }
    try:
        res = supabase.table("attendance").insert(payload).execute()
        return {"status": "success", "data": res.data}
    except Exception as e:
        if "duplicate key" in str(e).lower() or "unique" in str(e).lower():
            raise HTTPException(status_code=400, detail="Already checked in")
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/members/quick-register")
def quick_register(req: QuickRegisterMember):
    member_payload = {
        "first_name": req.first_name.strip(),
        "last_name": req.last_name.strip(),
        "phone": req.phone.strip() if req.phone else None,
        "department": req.department,
    }
    member_res = supabase.table("members").insert(member_payload).execute()
    if not member_res.data:
        raise HTTPException(status_code=500, detail="Failed to register member")

    new_member_id = member_res.data[0]["id"]

    supabase.table("attendance").insert({
        "service_id": req.service_id,
        "member_id": new_member_id,
        "marked_by": "Usher - New Registration",
    }).execute()

    return {"status": "success", "member": member_res.data[0]}

@app.get("/api/attendance/stats")
def get_service_stats(service_id: int):
    res = supabase.table("attendance").select("id", count="exact").eq("service_id", service_id).execute()
    return {"total_checked_in": res.count if res.count is not None else len(res.data)}

@app.get("/api/admin/stats")
def get_admin_stats(service_id: int):
    checked_in_res = supabase.table("attendance").select("member_id", count="exact").eq("service_id", service_id).execute()
    total_checked = len(checked_in_res.data) if checked_in_res.data else 0
    
    members_res = supabase.table("members").select("id", count="exact").execute()
    total_members = len(members_res.data) if members_res.data else 0

    return {
        "total_checked_in": total_checked,
        "total_members": total_members
    }

@app.get("/api/admin/members/search")
def admin_search_members(q: str):
    res = supabase.table("members") \
        .select("id, first_name, last_name, phone, department, residential_address") \
        .or_(f"first_name.ilike.%{q}%,last_name.ilike.%{q}%,phone.ilike.%{q}%") \
        .limit(15) \
        .execute()
    return res.data