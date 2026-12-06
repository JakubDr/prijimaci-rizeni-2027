from datetime import UTC, datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(32), unique=True, index=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[str] = mapped_column(String(20), default="applicant", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        nullable=False,
    )

    profile: Mapped["ApplicantProfile | None"] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
        uselist=False,
    )
    documents: Mapped[list["UploadedDocument"]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
    )
    application: Mapped["AdmissionApplication | None"] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
        uselist=False,
    )


class ApplicantProfile(Base):
    __tablename__ = "applicant_profiles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
    )
    first_name: Mapped[str | None] = mapped_column(String(80))
    last_name: Mapped[str | None] = mapped_column(String(80))
    email: Mapped[str | None] = mapped_column(String(254), unique=True)
    status: Mapped[str] = mapped_column(String(30), default="Rozpracovaná", nullable=False)

    user: Mapped[User] = relationship(back_populates="profile")


class UploadedDocument(Base):
    __tablename__ = "uploaded_documents"
    __table_args__ = (
        CheckConstraint("size_bytes > 0", name="ck_uploaded_documents_positive_size"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    stored_filename: Mapped[str] = mapped_column(String(80), unique=True, nullable=False)
    content_type: Mapped[str] = mapped_column(String(80), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    uploaded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        nullable=False,
    )

    user: Mapped[User] = relationship(back_populates="documents")


class StudyProgram(Base):
    """Obor, do kterého se mohou uchazeči hlásit."""

    __tablename__ = "study_programs"
    __table_args__ = (
        CheckConstraint("capacity > 0", name="ck_study_programs_positive_capacity"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(20), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str | None] = mapped_column(String(500))
    capacity: Mapped[int] = mapped_column(Integer, default=30, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    choices: Mapped[list["ApplicationChoice"]] = relationship(back_populates="program")


class AdmissionApplication(Base):
    """Jedna přihláška uchazeče pro přijímací řízení 2027."""

    __tablename__ = "admission_applications"
    __table_args__ = (
        CheckConstraint(
            "status IN ('Podaná', 'Kontrola', 'Přijat/a', 'Nepřijat/a')",
            name="ck_admission_applications_status",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
    )
    application_number: Mapped[str] = mapped_column(String(24), unique=True, nullable=False)
    school_year: Mapped[int] = mapped_column(Integer, default=2027, nullable=False)
    status: Mapped[str] = mapped_column(String(30), default="Podaná", nullable=False)
    submitted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        nullable=False,
    )
    admin_note: Mapped[str | None] = mapped_column(String(1000))
    admitted_program_id: Mapped[int | None] = mapped_column(
        ForeignKey("study_programs.id", ondelete="SET NULL"),
        nullable=True,
    )

    user: Mapped[User] = relationship(back_populates="application")
    admitted_program: Mapped["StudyProgram | None"] = relationship(
        foreign_keys=[admitted_program_id]
    )
    exam_result: Mapped["ExamResult | None"] = relationship(
        back_populates="application",
        cascade="all, delete-orphan",
        uselist=False,
    )
    choices: Mapped[list["ApplicationChoice"]] = relationship(
        back_populates="application",
        cascade="all, delete-orphan",
        order_by="ApplicationChoice.priority",
    )


class ApplicationChoice(Base):
    """Pořadí zvolených oborů na přihlášce."""

    __tablename__ = "application_choices"
    __table_args__ = (
        CheckConstraint("priority IN (1, 2)", name="ck_application_choices_priority"),
        UniqueConstraint("application_id", "priority", name="uq_application_choices_priority"),
        UniqueConstraint("application_id", "program_id", name="uq_application_choices_program"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    application_id: Mapped[int] = mapped_column(
        ForeignKey("admission_applications.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    program_id: Mapped[int] = mapped_column(
        ForeignKey("study_programs.id"),
        index=True,
        nullable=False,
    )
    priority: Mapped[int] = mapped_column(Integer, nullable=False)

    application: Mapped[AdmissionApplication] = relationship(back_populates="choices")
    program: Mapped[StudyProgram] = relationship(back_populates="choices")


class ExamResult(Base):
    """Bodové hodnocení přijímací zkoušky jednoho uchazeče."""

    __tablename__ = "exam_results"
    __table_args__ = (
        CheckConstraint(
            "czech_points BETWEEN 0 AND 50",
            name="ck_exam_results_czech_points",
        ),
        CheckConstraint(
            "math_points BETWEEN 0 AND 50",
            name="ck_exam_results_math_points",
        ),
        CheckConstraint(
            "school_points BETWEEN 0 AND 20",
            name="ck_exam_results_school_points",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    application_id: Mapped[int] = mapped_column(
        ForeignKey("admission_applications.id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
    )
    czech_points: Mapped[int] = mapped_column(Integer, nullable=False)
    math_points: Mapped[int] = mapped_column(Integer, nullable=False)
    school_points: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
        nullable=False,
    )
    scored_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    application: Mapped[AdmissionApplication] = relationship(back_populates="exam_result")

    @property
    def total_points(self) -> int:
        return self.czech_points + self.math_points + self.school_points
