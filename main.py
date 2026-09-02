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

# Serve the mobile web app directly at the root URL
@app.get("/")
def serve_home():
    return FileResponse("index.html")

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
    return {"total_checked_in": res.count if res.count is not None else len(res.data)}@app.get("/api/admin/stats")
def get_admin_stats(service_id: int):
    # Total checked in for this service
    checked_in_res = supabase.table("attendance").select("member_id", count="exact").eq("service_id", service_id).execute()
    total_checked = len(checked_in_res.data) if checked_in_res.data else 0
    
    # Total members in database
    members_res = supabase.table("members").select("id", count="exact").execute()
    total_members = len(members_res.data) if members_res.data else 0

    return {
        "total_checked_in": total_checked,
        "total_members": total_members
    }

@app.get("/api/admin/members/search")
def admin_search_members(q: str):
    # Search members and include address & department
    res = supabase.table("members") \
        .select("id, first_name, last_name, phone, department, residential_address") \
        .or_(f"first_name.ilike.%{q}%,last_name.ilike.%{q}%,phone.ilike.%{q}%") \
        .limit(15) \
        .execute()
    return res.datas
<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Church Leadership & Pastoral Dashboard</title>
  <script src="https://cdn.tailwindcss.com"></script>
</head>
<body class="bg-slate-900 text-slate-100 min-h-screen p-4 flex flex-col items-center">

  <div class="w-full max-w-lg flex flex-col gap-6">
    <!-- Top Nav -->
    <div class="flex justify-between items-center bg-slate-800 border border-slate-700 p-4 rounded-2xl">
      <h1 class="font-bold text-lg text-white">Leadership Dashboard</h1>
      <a href="/" class="text-xs bg-indigo-600 px-3 py-2 rounded-xl font-semibold text-white">← Back to Check-In</a>
    </div>

    <!-- Stats Card -->
    <div class="grid grid-cols-2 gap-4">
      <div class="bg-slate-800 border border-slate-700 p-4 rounded-2xl text-center">
        <p class="text-xs text-slate-400 uppercase">Checked In Today</p>
        <p id="statChecked" class="text-3xl font-black text-emerald-400 mt-1">-</p>
      </div>
      <div class="bg-slate-800 border border-slate-700 p-4 rounded-2xl text-center">
        <p class="text-xs text-slate-400 uppercase">Total Members</p>
        <p id="statMembers" class="text-3xl font-black text-indigo-400 mt-1">-</p>
      </div>
    </div>

    <!-- Member Search & Pastoral Care Directory -->
    <div class="bg-slate-800 border border-slate-700 p-4 rounded-2xl flex flex-col gap-4">
      <h2 class="font-bold text-sm text-indigo-300 uppercase tracking-wide">Member Directory & Home Visit Lookup</h2>
      <input
        type="text"
        id="adminSearch"
        placeholder="Search member name or phone..."
        class="w-full p-3.5 rounded-xl bg-slate-900 border border-slate-700 text-white placeholder-slate-500 focus:outline-none focus:border-indigo-500"
      />
      <div id="adminResults" class="flex flex-col gap-3 max-h-96 overflow-y-auto">
        <p class="text-xs text-slate-500 text-center py-4">Type a name above to view contact & address details</p>
      </div>
    </div>
  </div>

  <script>
    let activeServiceId = null;

    async function loadStats() {
      try {
        const res = await fetch(`/api/service/active`);
        const service = await res.json();
        activeServiceId = service.id;

        const statsRes = await fetch(`/api/admin/stats?service_id=${activeServiceId}`);
        const stats = await statsRes.json();
        document.getElementById("statChecked").textContent = stats.total_checked_in;
        document.getElementById("statMembers").textContent = stats.total_members;
      } catch (err) {
        console.error("Failed to load stats", err);
      }
    }

    const adminSearch = document.getElementById("adminSearch");
    const adminResults = document.getElementById("adminResults");

    let timer;
    adminSearch.addEventListener("input", (e) => {
      clearTimeout(timer);
      const q = e.target.value.trim();
      if (q.length < 1) {
        adminResults.innerHTML = `<p class="text-xs text-slate-500 text-center py-4">Type a name above to view contact & address details</p>`;
        return;
      }
      timer = setTimeout(() => searchMembers(q), 300);
    });

    async function searchMembers(query) {
      try {
        const res = await fetch(`/api/admin/members/search?q=${encodeURIComponent(query)}`);
        const members = await res.json();

        if (members.length === 0) {
          adminResults.innerHTML = `<p class="text-xs text-slate-400 text-center py-4">No matching members found.</p>`;
          return;
        }

        adminResults.innerHTML = members.map(m => `
          <div class="bg-slate-900 border border-slate-700 p-4 rounded-xl flex flex-col gap-2">
            <div class="flex justify-between items-start">
              <div>
                <h3 class="font-bold text-white text-base">${m.first_name} ${m.last_name}</h3>
                <p class="text-xs text-indigo-300 font-medium">${m.department || 'General Member'}</p>
              </div>
              <span class="text-xs bg-slate-800 text-slate-300 px-2.5 py-1 rounded-lg border border-slate-700">ID: #${m.id}</span>
            </div>
            <div class="text-xs text-slate-300 flex flex-col gap-1 mt-1">
              <p>📍 <strong>Address:</strong> ${m.residential_address || '<span class="text-slate-500 italic">No address recorded</span>'}</p>
              <p>📞 <strong>Phone:</strong> ${m.phone || '<span class="text-slate-500 italic">No phone</span>'}</p>
            </div>
            <div class="flex gap-2 mt-2 pt-2 border-t border-slate-800">
              ${m.phone ? `
                <a href="tel:${m.phone}" class="flex-1 text-center py-2 bg-emerald-600/20 text-emerald-300 border border-emerald-500/30 rounded-lg text-xs font-bold hover:bg-emerald-600/30">Call</a>
                <a href="https://wa.me/${m.phone.replace(/\D/g,'')}" target="_blank" class="flex-1 text-center py-2 bg-sky-600/20 text-sky-300 border border-sky-500/30 rounded-lg text-xs font-bold hover:bg-sky-600/30">WhatsApp</a>
              ` : ''}
            </div>
          </div>
        `).join("");
      } catch (err) {
        console.error(err);
      }
    }

    loadStats();
  </script>
</body>
</html>