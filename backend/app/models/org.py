"""Organisational structure, employees, relations and the authority matrix.

Key separation (business rule): Position (formal post) != System Role (software
capability) != Permission != Reporting line != Authority (formal power backed by
a bylaw, decision or delegation). Authority rows are the only thing that lets a
person *formally approve* an action; a system permission alone is not enough.
"""
from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import Date, UniqueConstraint

from .base import Base, Boolean, DateTime, Integer, JSON, Mapped, String, Text, created_at, fk, mapped_column, pk, updated_at

ORG_UNIT_TYPES = (
    "general_assembly", "board", "board_committee", "executive_office", "secretariat",
    "sector", "department", "unit", "section", "committee", "other",
)


class OrgUnit(Base):
    __tablename__ = "org_units"
    id: Mapped[str] = pk()
    parent_id: Mapped[str | None] = fk("org_units.id")
    code: Mapped[str | None] = mapped_column(String(40), unique=True)
    name_ar: Mapped[str] = mapped_column(String(190), nullable=False)
    name_en: Mapped[str | None] = mapped_column(String(190))
    unit_type: Mapped[str] = mapped_column(String(32), default="department", index=True)
    description: Mapped[str | None] = mapped_column(Text)
    responsibilities: Mapped[str | None] = mapped_column(Text)
    manager_employee_id: Mapped[str | None] = fk("employees.id", use_alter=True, fk_name="fk_org_units_manager_employee_id_employees")
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)  # draft|pending_approval|approved|archived
    source_note: Mapped[str | None] = mapped_column(Text)  # where this unit is documented
    approved_by: Mapped[str | None] = mapped_column(String(26))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime)
    approval_ref: Mapped[str | None] = mapped_column(String(190))
    valid_from: Mapped[date | None] = mapped_column(Date)
    valid_to: Mapped[date | None] = mapped_column(Date)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)
    created_by: Mapped[str | None] = mapped_column(String(26))
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()


class Position(Base):
    __tablename__ = "positions"
    id: Mapped[str] = pk()
    org_unit_id: Mapped[str] = fk("org_units.id", nullable=False)
    code: Mapped[str | None] = mapped_column(String(40), unique=True)
    title_ar: Mapped[str] = mapped_column(String(190), nullable=False)
    title_en: Mapped[str | None] = mapped_column(String(190))
    admin_level: Mapped[int] = mapped_column(Integer, default=5)  # 1 = top
    is_manager: Mapped[bool] = mapped_column(Boolean, default=False)
    responsibilities: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="draft")
    approved_by: Mapped[str | None] = mapped_column(String(26))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()


class Employee(Base):
    __tablename__ = "employees"
    id: Mapped[str] = pk()
    employee_no: Mapped[str] = mapped_column(String(40), unique=True, nullable=False)
    full_name_ar: Mapped[str] = mapped_column(String(190), nullable=False, index=True)
    full_name_en: Mapped[str | None] = mapped_column(String(190))
    photo_file_id: Mapped[str | None] = fk("stored_files.id")
    # Sensitive fields are encrypted at rest; only a keyed hash / last4 are queryable.
    national_id_enc: Mapped[str | None] = mapped_column(Text)
    national_id_hash: Mapped[str | None] = mapped_column(String(64), unique=True)
    national_id_last4: Mapped[str | None] = mapped_column(String(4))
    birth_date_enc: Mapped[str | None] = mapped_column(Text)
    gender: Mapped[str | None] = mapped_column(String(8))
    address_enc: Mapped[str | None] = mapped_column(Text)
    emergency_contact_enc: Mapped[str | None] = mapped_column(Text)
    phone: Mapped[str | None] = mapped_column(String(40))
    email: Mapped[str | None] = mapped_column(String(190))
    hire_date: Mapped[date | None] = mapped_column(Date)
    contract_type: Mapped[str | None] = mapped_column(String(40))
    employment_status: Mapped[str] = mapped_column(String(20), default="active", index=True)
    work_location: Mapped[str | None] = mapped_column(String(190))
    job_grade: Mapped[str | None] = mapped_column(String(40))
    primary_org_unit_id: Mapped[str | None] = fk("org_units.id")
    primary_position_id: Mapped[str | None] = fk("positions.id")
    responsibilities: Mapped[str | None] = mapped_column(Text)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)
    created_by: Mapped[str | None] = mapped_column(String(26))
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()


class EmployeePosition(Base):
    """Position assignment history. Never deleted; ended by setting end_date."""
    __tablename__ = "employee_positions"
    id: Mapped[str] = pk()
    employee_id: Mapped[str] = fk("employees.id", nullable=False)
    position_id: Mapped[str] = fk("positions.id", nullable=False)
    org_unit_id: Mapped[str] = fk("org_units.id", nullable=False)
    assignment_type: Mapped[str] = mapped_column(String(20), default="permanent")  # permanent|acting|secondment|assignment
    is_primary: Mapped[bool] = mapped_column(Boolean, default=True)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date | None] = mapped_column(Date)
    source_ref: Mapped[str | None] = mapped_column(String(190))
    created_by: Mapped[str | None] = mapped_column(String(26))
    created_at: Mapped[datetime] = created_at()


class EmployeeHistory(Base):
    __tablename__ = "employee_history"
    id: Mapped[str] = pk()
    employee_id: Mapped[str] = fk("employees.id", nullable=False)
    event_type: Mapped[str] = mapped_column(String(32), index=True)  # hire|promotion|transfer|position_change|assignment|delegation|responsibility_change|status_change|data_change
    title: Mapped[str] = mapped_column(String(300))
    details: Mapped[dict] = mapped_column(JSON, default=dict)
    effective_date: Mapped[date | None] = mapped_column(Date)
    recorded_by: Mapped[str | None] = mapped_column(String(26))
    created_at: Mapped[datetime] = created_at()


RELATION_TYPES = (
    "administrative_reporting", "functional_reporting", "supervision", "delegation", "coordination",
)
HIERARCHICAL_RELATIONS = ("administrative_reporting", "functional_reporting", "supervision")


class OrgRelation(Base):
    """Typed relation between two employees.

    Semantics: party_a --(relation_type)--> party_b
      administrative_reporting / functional_reporting: A reports to B
      supervision: A is supervised by B
      delegation: A acts under delegation from B (details in scope_note / Authority)
      coordination: A coordinates with B (symmetric)
    A person may have different superiors per relation type; cycles are rejected
    for hierarchical types.
    """
    __tablename__ = "org_relations"
    id: Mapped[str] = pk()
    relation_type: Mapped[str] = mapped_column(String(32), index=True)
    party_a_id: Mapped[str] = fk("employees.id", nullable=False)
    party_b_id: Mapped[str] = fk("employees.id", nullable=False)
    scope_note: Mapped[str | None] = mapped_column(Text)
    source_type: Mapped[str | None] = mapped_column(String(32))  # bylaw|decision|delegation|structure|other
    source_ref: Mapped[str | None] = mapped_column(String(190))
    start_date: Mapped[date | None] = mapped_column(Date)
    end_date: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(20), default="active", index=True)  # pending_approval|active|ended
    created_by: Mapped[str | None] = mapped_column(String(26))
    approved_by: Mapped[str | None] = mapped_column(String(26))
    created_at: Mapped[datetime] = created_at()


class Authority(Base):
    """Formal authority (approval / execution / directive ...) for an action code.

    Holder is an employee or a position (whoever currently occupies it).
    action_code examples: letter.outgoing.approve, letter.outgoing.issue,
    request.<type>.approve, access.document.approve, hr.leave.approve.
    """
    __tablename__ = "authorities"
    id: Mapped[str] = pk()
    employee_id: Mapped[str | None] = fk("employees.id")
    position_id: Mapped[str | None] = fk("positions.id")
    authority_type: Mapped[str] = mapped_column(String(24), index=True)  # approval|execution|directive|supervision|review|signature
    action_code: Mapped[str] = mapped_column(String(120), index=True)
    action_label_ar: Mapped[str | None] = mapped_column(String(300))
    scope_org_unit_id: Mapped[str | None] = fk("org_units.id")  # null = whole organisation
    include_subunits: Mapped[bool] = mapped_column(Boolean, default=True)
    limits: Mapped[dict] = mapped_column(JSON, default=dict)  # e.g. {"max_confidentiality_rank": 3, "max_amount": 50000}
    requires_higher_approval: Mapped[bool] = mapped_column(Boolean, default=False)
    source_type: Mapped[str] = mapped_column(String(24), default="decision")  # bylaw|decision|delegation|regulation
    source_ref: Mapped[str | None] = mapped_column(String(190))
    delegated_from_id: Mapped[str | None] = fk("authorities.id")
    start_date: Mapped[date | None] = mapped_column(Date)
    end_date: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(16), default="draft", index=True)  # draft|active|suspended|expired|revoked
    notes: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[str | None] = mapped_column(String(26))
    approved_by: Mapped[str | None] = mapped_column(String(26))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime)
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()


class DepartmentRelation(Base):
    __tablename__ = "department_relations"
    __table_args__ = (UniqueConstraint("unit_a_id", "unit_b_id", "relation_type", name="uq_department_relations_pair"),)
    id: Mapped[str] = pk()
    unit_a_id: Mapped[str] = fk("org_units.id", nullable=False)
    unit_b_id: Mapped[str] = fk("org_units.id", nullable=False)
    relation_type: Mapped[str] = mapped_column(String(32))  # coordination|shared_responsibility|service_provider|oversight
    description: Mapped[str | None] = mapped_column(Text)
    coordinator_employee_id: Mapped[str | None] = fk("employees.id")
    communication_mode: Mapped[str] = mapped_column(String(20), default="via_hierarchy")  # direct|via_hierarchy
    status: Mapped[str] = mapped_column(String(16), default="active")
    created_at: Mapped[datetime] = created_at()


class Responsibility(Base):
    __tablename__ = "responsibilities"
    id: Mapped[str] = pk()
    owner_type: Mapped[str] = mapped_column(String(16), index=True)  # org_unit|position|employee
    owner_id: Mapped[str] = mapped_column(String(26), index=True)
    title: Mapped[str] = mapped_column(String(300))
    description: Mapped[str | None] = mapped_column(Text)
    shared_with_unit_id: Mapped[str | None] = fk("org_units.id")
    source_ref: Mapped[str | None] = mapped_column(String(190))
    status: Mapped[str] = mapped_column(String(16), default="active")
    created_at: Mapped[datetime] = created_at()
