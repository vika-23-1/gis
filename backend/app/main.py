from fastapi import FastAPI, Depends, HTTPException, UploadFile, File, Form, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, desc
from sqlalchemy.orm import selectinload
from datetime import datetime
from time import perf_counter
from pathlib import Path
import os, re

from app.database import Base, engine, get_db
from app.models import User, Category, Document, ProcessingLog
from app.schemas import LoginRequest, RegisterRequest, Token
from app.security import hash_password, verify_password, create_access_token
from app.auth import get_current_user, require_admin
from app.extraction import extract_text
from app.intelligence import intelligence

app = FastAPI(title="Репозиторий геодезистов API", version="1.0.0")
origins = os.getenv("CORS_ORIGINS", "http://localhost:5173").split(",")
app.add_middleware(CORSMiddleware, allow_origins=origins, allow_credentials=True, allow_methods=["*"], allow_headers=["*"])
MAX_UPLOAD_BYTES = int(os.getenv("MAX_UPLOAD_BYTES", str(25 * 1024 * 1024)))
ALLOWED_EXTENSIONS = {".pdf", ".docx", ".txt"}

@app.on_event("startup")
async def startup():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with get_db().__anext__() as db:
        if not (await db.execute(select(Category.id).limit(1))).first():
            db.add_all([Category(name=name) for name in intelligence.classifier.classes_])
            await db.commit()
        admin_email = os.getenv("ADMIN_EMAIL")
        admin_password = os.getenv("ADMIN_PASSWORD")
        if admin_email and admin_password and not (await db.execute(select(User.id).where(User.email == admin_email))).first():
            db.add(User(email=admin_email.lower(), full_name="Администратор", password_hash=hash_password(admin_password), role="admin"))
            await db.commit()

@app.get("/api/health")
async def health():
    return {"status": "ok"}

@app.post("/api/auth/register", response_model=Token)
async def register(payload: RegisterRequest, db: AsyncSession = Depends(get_db)):
    email = payload.email.lower().strip()
    if len(payload.password) < 10:
        raise HTTPException(422, "Пароль должен содержать не менее 10 символов")
    if (await db.execute(select(User.id).where(User.email == email))).first():
        raise HTTPException(409, "Пользователь с таким email уже существует")
    count = await db.scalar(select(func.count(User.id)))
    user = User(email=email, full_name=payload.full_name.strip(), password_hash=hash_password(payload.password), role="admin" if count == 0 else "surveyor")
    db.add(user); await db.commit(); await db.refresh(user)
    return Token(access_token=create_access_token(str(user.id), user.role))

@app.post("/api/auth/login", response_model=Token)
async def login(payload: LoginRequest, db: AsyncSession = Depends(get_db)):
    user = await db.scalar(select(User).where(User.email == payload.email.lower()))
    if not user or not user.is_active or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Неверный email или пароль")
    return Token(access_token=create_access_token(str(user.id), user.role))

@app.get("/api/auth/me")
async def me(user: User = Depends(get_current_user)):
    return {"id": user.id, "email": user.email, "full_name": user.full_name, "role": user.role, "created_at": user.created_at}

def document_json(d: Document):
    return {"id": d.id, "title": d.title, "original_name": d.original_name, "file_type": d.file_type, "file_size": d.file_size, "category_id": d.category_id, "category_name": d.category.name if d.category else "Без категории", "uploaded_by": d.uploaded_by.full_name if d.uploaded_by else "", "created_at": d.created_at}

@app.get("/api/documents")
async def documents(q: str = "", category_id: int | None = None, limit: int = 100, offset: int = 0, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    rows = (await db.execute(select(Document).options(selectinload(Document.category), selectinload(Document.uploaded_by)).order_by(desc(Document.created_at)).limit(min(limit, 500)).offset(offset))).scalars().all()
    items = [{"id": d.id, "title": d.title, "text": d.extracted_text, **document_json(d)} for d in rows]
    if category_id is not None: items = [item for item in items if item["category_id"] == category_id]
    started = perf_counter()
    if q.strip(): items = intelligence.search(items, q.strip())
    duration_ms = round((perf_counter() - started) * 1000, 2)
    return {"items": [{k:v for k,v in item.items() if k != "text"} for item in items], "total": len(items), "search_ms": duration_ms}

@app.post("/api/documents")
async def upload_document(file: UploadFile = File(...), title: str | None = Form(None), db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    started = perf_counter()
    filename = Path(file.filename or "document").name
    suffix = Path(filename).suffix.lower()
    if suffix not in ALLOWED_EXTENSIONS: raise HTTPException(415, "Допустимы только PDF, DOCX и TXT")
    content = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(content) > MAX_UPLOAD_BYTES: raise HTTPException(413, "Файл превышает лимит 25 МБ")
    try: text = await extract_text(filename, content)
    except Exception as exc: raise HTTPException(422, f"Не удалось прочитать документ: {exc}")
    doc_title = (title or Path(filename).stem).strip()[:255]
    category_name = intelligence.classify(doc_title, text)
    category = await db.scalar(select(Category).where(Category.name == category_name))
    if not category:
        category = Category(name=category_name); db.add(category); await db.flush()
    document = Document(title=doc_title, original_name=filename[:255], stored_name=f"db-{datetime.utcnow().timestamp()}-{re.sub('[^a-zA-Z0-9.]','_',filename)[:100]}", file_type=suffix[1:], file_size=len(content), extracted_text=text, category_id=category.id, uploaded_by_id=user.id)
    document.file_content = content
    db.add(document); await db.flush()
    duration = round((perf_counter() - started) * 1000)
    db.add(ProcessingLog(document_id=document.id, action="Загрузка и классификация", details=f"Категория: {category_name}", user_id=user.id, duration_ms=duration))
    await db.commit()
    loaded = await db.scalar(select(Document).options(selectinload(Document.category), selectinload(Document.uploaded_by)).where(Document.id == document.id))
    return {**document_json(loaded), "processing_ms": duration}

@app.get("/api/documents/{document_id}/download")
async def download(document_id: int, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    doc = await db.get(Document, document_id)
    if not doc: raise HTTPException(404, "Документ не найден")
    content = getattr(doc, "file_content", None)
    if content is None: raise HTTPException(404, "Файл отсутствует")
    db.add(ProcessingLog(document_id=doc.id, action="Скачивание", user_id=user.id)); await db.commit()
    return Response(content=content, media_type={"pdf":"application/pdf", "docx":"application/vnd.openxmlformats-officedocument.wordprocessingml.document", "txt":"text/plain; charset=utf-8"}.get(doc.file_type, "application/octet-stream"), headers={"Content-Disposition": f"attachment; filename*=UTF-8''{__import__('urllib.parse').parse.quote(doc.original_name)}"})

@app.delete("/api/documents/{document_id}")
async def delete_document(document_id: int, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    doc = await db.get(Document, document_id)
    if not doc: raise HTTPException(404, "Документ не найден")
    if user.role != "admin" and doc.uploaded_by_id != user.id: raise HTTPException(403, "Удалить документ может загрузивший его геодезист или администратор")
    db.add(ProcessingLog(document_id=None, action="Удаление документа", details=f"{doc.title} (#{doc.id})", user_id=user.id))
    await db.delete(doc); await db.commit(); return {"ok": True}

@app.get("/api/categories")
async def categories(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    rows = (await db.execute(select(Category).order_by(Category.name))).scalars().all()
    return [{"id": c.id, "name": c.name, "description": c.description, "document_count": await db.scalar(select(func.count(Document.id)).where(Document.category_id == c.id)} for c in rows]

@app.post("/api/categories")
async def create_category(payload: dict, db: AsyncSession = Depends(get_db), user: User = Depends(require_admin)):
    name = str(payload.get("name", "")).strip()
    if not name or len(name) > 255: raise HTTPException(422, "Укажите корректное название категории")
    if await db.scalar(select(Category.id).where(Category.name == name)): raise HTTPException(409, "Категория уже существует")
    category = Category(name=name, description=payload.get("description")); db.add(category); await db.commit(); await db.refresh(category)
    return {"id": category.id, "name": category.name, "description": category.description, "document_count": 0}

@app.delete("/api/categories/{category_id}")
async def delete_category(category_id: int, db: AsyncSession = Depends(get_db), user: User = Depends(require_admin)):
    category = await db.get(Category, category_id)
    if not category: raise HTTPException(404, "Категория не найдена")
    await db.delete(category); await db.commit(); return {"ok": True}

@app.get("/api/dashboard")
async def dashboard(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    total = await db.scalar(select(func.count(Document.id))) or 0
    users_count = await db.scalar(select(func.count(User.id))) or 0
    bytes_total = await db.scalar(select(func.coalesce(func.sum(Document.file_size), 0))) or 0
    recent = (await db.execute(select(Document).options(selectinload(Document.category), selectinload(Document.uploaded_by)).order_by(desc(Document.created_at)).limit(5))).scalars().all()
    category_rows = (await db.execute(select(Category.name, func.count(Document.id)).outerjoin(Document).group_by(Category.id).order_by(desc(func.count(Document.id))))).all()
    return {"total_documents": total, "total_users": users_count, "storage_bytes": bytes_total, "categories": [{"name": n, "count": c} for n,c in category_rows], "recent_documents": [document_json(d) for d in recent]}

@app.get("/api/history")
async def history(limit: int = 100, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    rows = (await db.execute(select(ProcessingLog).order_by(desc(ProcessingLog.created_at)).limit(min(limit, 500)))).scalars().all()
    return [{"id": r.id, "action": r.action, "details": r.details, "duration_ms": r.duration_ms, "created_at": r.created_at} for r in rows]

@app.get("/api/users")
async def users(db: AsyncSession = Depends(get_db), user: User = Depends(require_admin)):
    rows = (await db.execute(select(User).order_by(User.created_at.desc()))).scalars().all()
    return [{"id": u.id, "email": u.email, "full_name": u.full_name, "role": u.role, "is_active": u.is_active, "created_at": u.created_at} for u in rows]

@app.patch("/api/users/{user_id}")
async def update_user(user_id: int, payload: dict, db: AsyncSession = Depends(get_db), user: User = Depends(require_admin)):
    target = await db.get(User, user_id)
    if not target: raise HTTPException(404, "Пользователь не найден")
    if "role" in payload:
        if payload["role"] not in {"admin", "surveyor"}: raise HTTPException(422, "Недопустимая роль")
        target.role = payload["role"]
    if "is_active" in payload: target.is_active = bool(payload["is_active"])
    await db.commit(); return {"id": target.id, "role": target.role, "is_active": target.is_active}
