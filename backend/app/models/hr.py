"""HR modules: attendance, leave, performance, employee documents."""
from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import Date, Float, UniqueConstraint

from .base import Base, Boolean, DateTime, Integer, JSON, Mapped, String, Text, created_at, fk, mapped_column, pk, updated_at


class Attendance(Base):
    __tablename__ = "attendance"
    __table_args__ = (UniqueConstraint("employee_id", "work_date", name="uq_attendance_day"),)
    id: Mapped[str] = pk()
    employee_id: Mapped[str] = fk("employees.id", nullable=False)
    work_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    check_in: Mapped[datetime | None] = mapped_column(DateTime)
    check_out: Mapped[datetime | None] = mapped_column(DateTime)
    status: Mapped[str] = mapped_column(String(16), default="present")  # present|late|absent|leave|remote|holiday
    source: Mapped[str] = mapped_column(String(16), default="manual")  # manual|self|device|import
    notes: Mapped[str | None] = mapped_column(Text)
    recorded_by: Mapped[str | None] = mapped_column(String(26))
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()


class LeaveType(Base):
    __tablename__ = "leave_types"
    id: Mapped[str] = pk()
    code: Mapped[str] = mapped_column(String(32), unique=True)
    name_ar: Mapped[str] = mapped_column(String(120))
    name_en: Mapped[str | None] = mapped_column(String(120))
    annual_days: Mapped[float] = mapped_column(Float, default=0)
    requires_balance: Mapped[bool] = mapped_column(Boolean, default=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)


class LeaveBalance(Base):
    __tablename__ = "leave_balances"
    __table_args__ = (UniqueConstraint("employee_id", "leave_type_id", "year", name="uq_leave_balance"),)
    id: Mapped[str] = pk()
    employee_id: Mapped[str] = fk("employees.id", nullable=False)
    leave_type_id: Mapped[str] = fk("leave_types.id", nullable=False)
    year: Mapped[int] = mapped_column(Integer, nullable=False)
    entitled_days: Mapped[float] = mapped_column(Float, default=0)
    used_days: Mapped[float] = mapped_column(Float, default=0)
    adjusted_days: Mapped[float] = mapped_column(Float, default=0)
    updated_at: Mapped[datetime] = updated_at()


class LeaveRequest(Base):
    """Leave request. Approval runs through a Request + workflow (request_id)."""
    __tablename__ = "leave_requests"
    id: Mapped[str] = pk()
    employee_id: Mapped[str] = fk("employees.id", nullable=False)
    leave_type_id: Mapped[str] = fk("leave_types.id", nullable=False)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    days: Mapped[float] = mapped_column(Float, nullable=False)
    reason: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)  # pending|approved|rejected|cancelled
    request_id: Mapped[str | None] = fk("requests.id")
    decided_by: Mapped[str | None] = mapped_column(String(26))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime)
    created_by: Mapped[str | None] = mapped_column(String(26))
    created_at: Mapped[datetime] = created_at()


class PerformanceReview(Base):
    __tablename__ = "performance_reviews"
    id: Mapped[str] = pk()
    employee_id: Mapped[str] = fk("employees.id", nullable=False)
    reviewer_user_id: Mapped[str] = fk("users.id", nullable=False)
    period_label: Mapped[str] = mapped_column(String(60))
    period_start: Mapped[date | None] = mapped_column(Date)
    period_end: Mapped[date | None] = mapped_column(Date)
    criteria: Mapped[list] = mapped_column(JSON, default=list)  # [{key,label,weight,score,comment}]
    overall_score: Mapped[float | None] = mapped_column(Float)
    rating: Mapped[str | None] = mapped_column(String(32))
    strengths: Mapped[str | None] = mapped_column(Text)
    improvements: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default="draft")  # draft|submitted|acknowledged
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime)
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()


class EmployeeDocument(Base):
    """Link between an employee file and a secured Document (stored in the archive)."""
    __tablename__ = "employee_documents"
    id: Mapped[str] = pk()
    employee_id: Mapped[str] = fk("employees.id", nullable=False)
    document_id: Mapped[str] = fk("documents.id", nullable=False)
    kind: Mapped[str] = mapped_column(String(32))  # cv|qualification|contract|employment|decision|delegation|other
    notes: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[str | None] = mapped_column(String(26))
    created_at: Mapped[datetime] = created_at()
