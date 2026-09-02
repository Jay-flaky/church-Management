import os
from fastapi import FastAPI, Depends, Form, Request, HTTPException, status
from fastapi.responses import HTMLResponse, RedirectResponse, FileResponse
from starlette.middleware.sessions import SessionMiddleware

app = FastAPI()

# Replace with a secure random secret key in production
SECRET_KEY = os.getenv("SESSION_SECRET", "cfcc-super-secret-church-key-2026")
app.add_middleware(SessionMiddleware, secret_key=SECRET_KEY)

# Define credentials (can also be moved to environment variables or Supabase table)
CREDENTIALS = {
    "usher": {"password": "usher123@cfcc", "role": "usher"},
    "leader": {"password": "pastor123@cfcc", "role": "leader"}
}

# --- Dependency Guards ---
def get_current_role(request: Request):
    return request.session.get("role")

def require_usher(request: Request):
    role = get_current_role(request)
    if role not in ["usher", "leader"]:
        raise HTTPException(
            status_code=status.HTTP_303_SEE_OTHER,
            headers={"Location": "/login?error=unauthorized"}
        )
    return role

def require_leader(request: Request):
    role = get_current_role(request)
    if role != "leader":
        raise HTTPException(
            status_code=status.HTTP_303_SEE_OTHER,
            headers={"Location": "/login?error=admin_required"}
        )
    return role

# --- Authentication Routes ---
@app.get("/login", response_class=HTMLResponse)
def serve_login(request: Request):
    return FileResponse("login.html")

@app.post("/api/auth/login")
def login(request: Request, access_code: str = Form(...), login_type: str = Form(...)):
    """
    login_type will be either 'usher' or 'leader'.
    """
    user_data = CREDENTIALS.get(login_type)
    if not user_data or access_code.strip() != user_data["password"]:
        return RedirectResponse(url=f"/login?tab={login_type}&error=invalid", status_code=status.HTTP_303_SEE_OTHER)

    request.session["role"] = user_data["role"]
    
    if user_data["role"] == "leader":
        return RedirectResponse(url="/admin", status_code=status.HTTP_303_SEE_OTHER)
    return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)

@app.get("/logout")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)

# --- Protected Page Routes ---
@app.get("/")
def serve_home(request: Request, role: str = Depends(require_usher)):
    return FileResponse("index.html")

@app.get("/admin")
def serve_admin(request: Request, role: str = Depends(require_leader)):
    return FileResponse("admin.html")

@app.get("/logo.png")
def serve_logo():
    return FileResponse("logo.png")

# Keep your existing service and checkin API routes below...