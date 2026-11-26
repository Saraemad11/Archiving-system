"""Users, roles, permissions, sessions and API clients (system identity).

A User is a login account. It is deliberately separate from Employee (HR record):
an employee can exist without an account and service accounts have no employee.
System roles/permissions describe what a user may do *in the software*; formal
organisational authority lives in org.Authority and is checked separately.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import UniqueConstraint

from .base import Base, Boolean, DateTime, Integer, JSON, Mapped, String, Text, created_at, fk, mapped_column, pk, updated_at


class User(Base):
    __tablename__ = "users"
    id: Mapped[str] = pk()
    username: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    email: Mapped[str | None] = mapped_column(String(190), unique=True)
    display_name: Mapped[str] = mapped_column(String(190), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)  # active|inactive|pending|suspended
    must_change_password: Mapped[bool] = mapped_column(Boolean, default=True)
    password_changed_at: Mapped[datetime | None] = mapped_column(DateTime)
    failed_logins: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime)
    last_activity_at: Mapped[datetime | None] = mapped_column(DateTime)
    mfa_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    mfa_secret_enc: Mapped[str | None] = mapped_column(Text)
    mfa_pending_secret_enc: Mapped[str | None] = mapped_column(Text)  # new secret until confirmed by a valid code
    mfa_enrolled_at: Mapped[datetime | None] = mapped_column(DateTime)
    clearance_level_id: Mapped[str | None] = fk("confidentiality_levels.id")
    employee_id: Mapped[str | None] = fk("employees.id", unique=True, index=False)
    preferred_lang: Mapped[str] = mapped_column(String(4), default="ar")
    is_service_account: Mapped[bool] = mapped_column(Boolean, default=False)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)
    status_reason: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[str | None] = mapped_column(String(26))
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()


class Permission(Base):
    __tablename__ = "permissions"
    code: Mapped[str] = mapped_column(String(80), primary_key=True)
    category: Mapped[str] = mapped_column(String(40), index=True)
    name_ar: Mapped[str] = mapped_column(String(190))
    name_en: Mapped[str] = mapped_column(String(190))
    description: Mapped[str | None] = mapped_column(Text)
    is_sensitive: Mapped[bool] = mapped_column(Boolean, default=False)


class Role(Base):
    __tablename__ = "roles"
    id: Mapped[str] = pk()
    code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    name_ar: Mapped[str] = mapped_column(String(190))
    name_en: Mapped[str] = mapped_column(String(190))
    description: Mapped[str | None] = mapped_column(Text)
    is_system: Mapped[bool] = mapped_column(Boolean, default=False)   # shipped role: cannot be deleted
    is_protected: Mapped[bool] = mapped_column(Boolean, default=False)  # super admin: guarded assignment
    requires_mfa: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()


class RolePermission(Base):
    __tablename__ = "role_permissions"
    role_id: Mapped[str] = fk("roles.id", nullable=False, ondelete="CASCADE", primary_key=True)
    permission_code: Mapped[str] = mapped_column(String(80), primary_key=True)


class UserRole(Base):
    """Role assignment. scope='department' limits the role to an org unit (and optionally its subunits)."""
    __tablename__ = "user_roles"
    __table_args__ = (UniqueConstraint("user_id", "role_id", "scope_org_unit_id", name="uq_user_roles_assignment"),)
    id: Mapped[str] = pk()
    user_id: Mapped[str] = fk("users.id", nullable=False, ondelete="CASCADE")
    role_id: Mapped[str] = fk("roles.id", nullable=False)
    scope: Mapped[str] = mapped_column(String(16), default="global")  # global|department
    scope_org_unit_id: Mapped[str | None] = fk("org_units.id")
    include_subunits: Mapped[bool] = mapped_column(Boolean, default=True)
    valid_from: Mapped[datetime | None] = mapped_column(DateTime)
    valid_until: Mapped[datetime | None] = mapped_column(DateTime)
    assigned_by: Mapped[str | None] = mapped_column(String(26))
    reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = created_at()


class UserSession(Base):
    __tablename__ = "user_sessions"
    id: Mapped[str] = pk()
    user_id: Mapped[str] = fk("users.id", nullable=False, ondelete="CASCADE")
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    csrf_token: Mapped[str] = mapped_column(String(64), nullable=False)
    ip: Mapped[str | None] = mapped_column(String(64))
    user_agent: Mapped[str | None] = mapped_column(String(300))
    mfa_verified_at: Mapped[datetime | None] = mapped_column(DateTime)
    pending_mfa: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = created_at()
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime)
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime)
    revoked_reason: Mapped[str | None] = mapped_column(String(190))


class ApiClient(Base):
    """Integration credential. Acts as its service user, further limited by scopes."""
    __tablename__ = "api_clients"
    id: Mapped[str] = pk()
    name: Mapped[str] = mapped_column(String(190), nullable=False)
    key_prefix: Mapped[str] = mapped_column(String(16), unique=True, nullable=False)
    key_hash: Mapped[str] = mapped_column(String(128), nullable=False)
    scopes: Mapped[list] = mapped_column(JSON, default=list)
    service_user_id: Mapped[str] = fk("users.id", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime)
    created_by: Mapped[str | None] = mapped_column(String(26))
    created_at: Mapped[datetime] = created_at()
