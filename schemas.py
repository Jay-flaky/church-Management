from pydantic import BaseModel
from typing import Optional

class AttendanceToggleRequest(BaseModel):
    service_id: int
    member_id: int

class QuickAddMemberRequest(BaseModel):
    first_name: str
    last_name: str
    phone: Optional[str] = None
    residential_address: Optional[str] = None
    person_type: str = "Member"  # "Member" or "Visitor"
    category: str = "General"    # "Pastor", "Youth", "Choir", etc.
    service_id: int              # Immediately marks attendance upon registration