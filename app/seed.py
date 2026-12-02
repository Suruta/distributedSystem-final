"""Idempotent seed script: safe to run on every container start."""
from sqlalchemy import select

from app.config import get_settings
from app.database import SessionLocal
from app.models import Building, Resource, User
from app.security import hash_password

BUILDINGS = [("Main Building", "1 Campus Ave, Almaty"), ("Engineering Block", "5 Tech St, Almaty")]
RESOURCES = [  # (building, name, type, capacity, requires_approval, description)
    ("Main Building", "Lecture Hall A", "room", 120, True, "Large hall with projector"),
    ("Main Building", "Seminar Room 101", "room", 20, False, "Whiteboard and TV"),
    ("Main Building", "Seminar Room 102", "room", 20, False, "Whiteboard and TV"),
    ("Engineering Block", "Computer Lab 1", "lab", 30, False, "30 workstations"),
    ("Engineering Block", "Robotics Lab", "lab", 12, True, "3D printers and robot arms"),
    ("Engineering Block", "Projector Kit", "equipment", 1, False, "Portable projector"),
]


def run() -> None:
    s = get_settings()
    with SessionLocal() as db:
        for email, name, pw, role in [
            (s.admin_email, "Campus Admin", s.admin_password, "admin"),
            ("student@campus.kz", "Demo Student", "Student12345", "user"),
        ]:
            if not db.scalar(select(User).where(User.email == email)):
                db.add(User(email=email, full_name=name, password_hash=hash_password(pw), role=role))
        for name, address in BUILDINGS:
            if not db.scalar(select(Building).where(Building.name == name)):
                db.add(Building(name=name, address=address))
        db.flush()
        ids = {b.name: b.id for b in db.scalars(select(Building))}
        for bname, name, typ, cap, approval, desc in RESOURCES:
            exists = db.scalar(select(Resource).where(Resource.building_id == ids[bname], Resource.name == name))
            if not exists:
                db.add(Resource(building_id=ids[bname], name=name, type=typ, capacity=cap,
                                requires_approval=approval, description=desc))
        db.commit()
    print("Seed complete")


if __name__ == "__main__":
    run()
