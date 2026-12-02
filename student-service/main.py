import os
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel, EmailStr
from sqlalchemy import DateTime, Integer, String, create_engine, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

from observability import log, setup_observability

SERVICE_NAME = "student-service"

def _database_url() -> str:
    url = os.environ["DATABASE_URL"]
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


engine = create_engine(_database_url(), pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine)


class Base(DeclarativeBase):
    pass


class Student(Base):
    __tablename__ = "students"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    email: Mapped[str] = mapped_column(String(255), unique=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

class StudentCreate(BaseModel):
    name: str
    email: EmailStr


class StudentOut(BaseModel):
    id: int
    name: str
    email: str
    created_at: datetime

    model_config = {"from_attributes": True}

@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(engine)  # create the table on startup if it doesn't exist
    yield


app = FastAPI(title="Student Service", lifespan=lifespan)
setup_observability(app, SERVICE_NAME)


@app.post("/students", response_model=StudentOut, status_code=201)
def create_student(body: StudentCreate, db: Session = Depends(get_db)):
    student = Student(name=body.name.strip(), email=body.email.lower())
    db.add(student)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        log.warning("register rejected: email already used", extra={"fields": {"email": student.email}})
        raise HTTPException(status_code=409, detail="email already registered")
    db.refresh(student)
    log.info("student registered", extra={"fields": {"student_id": student.id}})
    return student


@app.get("/students/{student_id}", response_model=StudentOut)
def get_student(student_id: int, db: Session = Depends(get_db)):
    student = db.get(Student, student_id)
    if student is None:
        log.warning("student not found", extra={"fields": {"student_id": student_id}})
        raise HTTPException(status_code=404, detail="Student not found")
    return student


@app.get("/students", response_model = StudentOut)
def get_student_by_email(email: str, db: Session = Depends(get_db)):
    student = db.scalar(select(Student).where(Student.email == email.lower()))
    if student is None:
        log.warning("student not found", extra={"fields": {"email": email}})
        raise HTTPException(status_code=404, detail="Student not found")
    return student
