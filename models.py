from sqlalchemy import Column, Integer, String, Text, Boolean, DateTime, ForeignKey, UniqueConstraint, Enum
from sqlalchemy.orm import relationship
from datetime import datetime
from database import Base

class Service(Base):
    __tablename__ = "services"

    id = Column(Integer, primary_key=True, index=True)
    service_name = Column(String(150), nullable=False)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    attendances = relationship("Attendance", back_populates="service")

class Member(Base):
    __tablename__ = "members"

    id = Column(Integer, primary_key=True, index=True)
    first_name = Column(String(100), nullable=False)
    last_name = Column(String(100), nullable=False)
    phone = Column(String(30), nullable=True)
    residential_address = Column(Text, nullable=True)

    person_type = Column(
        Enum("Member", "Visitor", name="person_type_enum"),
        default="Member",
        nullable=False
    )
    category = Column(
        Enum(
            "Pastor",
            "Pastor's Wife",
            "Deacon / Deaconess",
            "Elder",
            "Usher",
            "Youth",
            "Choir",
            "Children",
            "General",
            name="category_enum"
        ),
        default="General",
        nullable=False
    )

    created_at = Column(DateTime, default=datetime.utcnow)

    attendances = relationship("Attendance", back_populates="member")

class Attendance(Base):
    __tablename__ = "attendance"

    id = Column(Integer, primary_key=True, index=True)
    service_id = Column(Integer, ForeignKey("services.id"), nullable=False)
    member_id = Column(Integer, ForeignKey("members.id"), nullable=False)
    checked_in_at = Column(DateTime, default=datetime.utcnow)

    service = relationship("Service", back_populates="attendances")
    member = relationship("Member", back_populates="attendances")

    __table_args__ = (
        UniqueConstraint("service_id", "member_id", name="unique_service_member"),
    )

class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    username = Column(String(100), unique=True, index=True, nullable=False)
    hashed_password = Column(String(255), nullable=False)
    role = Column(String(50), nullable=False)  # "usher" or "leader"
    full_name = Column(String(150), nullable=True)
    is_active = Column(Boolean, default=True)