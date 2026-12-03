import os, re, time, uuid
from pathlib import Path
from contextlib import asynccontextmanager
from fastapi import FastAPI, Depends, HTTPException, UploadFile, File, Form, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession
from app.database import Base, engine, get_db, UPLOAD_DIR
from app.models import User, Category, Document, ProcessingLog
from app.schemas import Token, LoginRequest, RegisterRequest, UserOut, UserUpdate, CategoryIn, CategoryOut, DocumentOut
from app.security import hash_password, verify_password, create_access_token, current_user, admin_user
from app.intelligence import DocumentIntelligence, rank_documents

MAX_FILE_BYTES = int(os.getenv("MAX_FILE_BYTES", str(20 * 1024 * 1024)))
ALLOWED = {".pdf", ".docx", ".txt"}
classifier = DocumentIntelligence()

async def extract_text(path: Path, ext: str) -> str:
    if ext == ".txt":
        return path.read_text(encoding="utf-8", errors="replace")
    if ext == ".pdf":
        from pypdf import PdfReader
        return "\n".join(page.extract_text() or "" for page in PdfReader(str(path)).pages)
    if ext == ".docx":
        from docx import Document as DocxDocument
        doc = DocxDocument(str(path))
        return "\n".join(p.text for p in doc.paragraphs)
    return ""

async def retrain(db: AsyncSession):
    rows = (await db.execute(select(Document.extracted_text, Category.name).join(Category, Document.category_id == Category.id))).all()
    classifier.fit([(text or "", label) for text, label in rows])

async def log_action(db, action, details, user_id, duration=0, document_id=None):
    db.add(ProcessingLog(action=action, details=details[:2000], user_id=user_id, duration_ms=max(0, int(duration)), document_id=document_id))

async def document_out(doc: Document):
    return DocumentOut(id=doc.id, title=doc.title, original_name=doc.original_name, file_type=doc.file_type, file_size=doc.file_size, category_id=doc.category_id, category_name=doc.category.name if doc.category else None, uploaded_by=doc.uploaded_by.full_name, created_at=doc.created_at)

@asynccontextmanager
async def lifespan(app: FastAPI):
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with get_db_session() as db:
        await retrain(db)
        email = os.getenv("BOOTSTRAP_ADMIN_EMAIL")
        password = os.getenv("BOOTSTRAP_ADMIN_PASSWORD")
        if email and password:
            existing = await db.scalar(select(User).where(User.email == email.lower()))
            if not existing:
                db.add(User(email=email.lower(), full_name=os.getenv("BOOTSTRAP_ADMIN_NAME", "Администратор"), password_hash=hash_password(password), role="admin"))
                await db.commit()
    yield

from app.database import SessionLocal
class get_db_session:
    async def __aenter__(self):
        self.session = SessionLocal()
        return await self.session.__aenter__()
    async def __aexit__(self, *args):
        return await self.session.__aexit__(*args)

app = FastAPI(title="Репозиторий геодезистов", version="1.0.0", lifespan=lifespan)
origins = [x.strip() for x in os.getenv("CORS_ORIGINS", "http://localhost:5173").split(",") if x.strip()]
app.add_middleware(CORSMiddleware, allow_origins=origins, allow_credentials=True, allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"], allow_headers=["Authorization", "Content-Type"])

@app.get("/api/health")
async def health(): return {"status": "ok"}

@app.post("/api/auth/register", response_model=UserOut, status_code=201)
async def register(payload: RegisterRequest, db: AsyncSession = Depends(get_db)):
    email = payload.email.lower()
    if await db.scalar(select(User).where(User.email == email)):
        raise HTTPException(409, "Пользователь с таким email уже существует")
    user = User(email=email, full_name=payload.full_name.strip(), password_hash=hash_password(payload.password), role="surveyor")
    db.add(user); await db.commit(); await db.refresh(user)
    return user

@app.post("/api/auth/login", response_model=Token)
async def login(payload: LoginRequest, db: AsyncSession = Depends(get_db)):
    user = await db.scalar(select(User).where(User.email == payload.email.lower()))
    if not user or not user.is_active or not verify_password(payload.password, user.password_hash):
        raise HTTPException(401, "Неверный email или пароль", headers={"WWW-Authenticate": "Bearer"})
    return Token(access_token=create_access_token(user.id))

@app.get("/api/auth/me", response_model=UserOut)
async def me(user: User = Depends(current_user)): return user

@app.get("/api/documents", response_model=list[DocumentOut])
async def documents(q: str | None = None, category_id: int | None = None, db: AsyncSession = Depends(get_db), user: User = Depends(current_user)):
    query = select(Document).order_by(Document.created_at.desc())
    if category_id: query = query.where(Document.category_id == category_id)
    if q: query = query.where(Document.title.ilike(f"%{q[:200]}%"))
    docs = (await db.execute(query.limit(500))).scalars().unique().all()
    return [await document_out(doc) for doc in docs]

@app.post("/api/documents", response_model=DocumentOut, status_code=201)
async def upload_document(file: UploadFile = File(...), title: str | None = Form(None), category_id: int | None = Form(None), db: AsyncSession = Depends(get_db), user: User = Depends(current_user)):
    started = time.perf_counter()
    original = Path(file.filename or "document").name
    ext = Path(original).suffix.lower()
    if ext not in ALLOWED: raise HTTPException(415, "Поддерживаются только PDF, DOCX и TXT")
    if category_id and not await db.get(Category, category_id): raise HTTPException(404, "Категория не найдена")
    content = await file.read(MAX_FILE_BYTES + 1)
    if not content: raise HTTPException(400, "Файл пуст")
    if len(content) > MAX_FILE_BYTES: raise HTTPException(413, f"Максимальный размер файла — {MAX_FILE_BYTES // (1024*1024)} МБ")
    stored_name = f"{uuid.uuid4().hex}{ext}"
    path = UPLOAD_DIR / stored_name
    path.write_bytes(content)
    try:
        extracted = await extract_text(path, ext)
    except Exception:
        path.unlink(missing_ok=True)
        raise HTTPException(422, "Не удалось прочитать файл. Проверьте, что он не повреждён и не защищён паролем")
    chosen_category = category_id
    predicted_name = None
    if chosen_category is None:
        predicted_name, _ = classifier.predict(f"{title or original} {extracted}")
        if predicted_name:
            chosen_category = await db.scalar(select(Category.id).where(Category.name == predicted_name))
    doc = Document(title=(title or Path(original).stem)[:255], original_name=original[:255], stored_name=stored_name, file_type=ext[1:], file_size=len(content), extracted_text=extracted[:2_000_000], category_id=chosen_category, uploaded_by_id=user.id)
    db.add(doc); await db.flush()
    await log_action(db, "upload", f"Загружен документ: {original}; категория: {predicted_name or 'не определена'}", user.id, (time.perf_counter()-started)*1000, doc.id)
    await db.commit(); await db.refresh(doc)
    await retrain(db)
    return await document_out(doc)

@app.get("/api/documents/{document_id}/download")
async def download(document_id: int, db: AsyncSession = Depends(get_db), user: User = Depends(current_user)):
    doc = await db.get(Document, document_id)
    if not doc: raise HTTPException(404, "Документ не найден")
    path = UPLOAD_DIR / doc.stored_name
    if not path.is_file(): raise HTTPException(404, "Файл отсутствует в хранилище")
    await log_action(db, "download", f"Скачан документ: {doc.original_name}", user.id, document_id=document_id); await db.commit()
    return FileResponse(path, filename=doc.original_name, media_type="application/octet-stream")

@app.get("/api/documents/{document_id}/preview")
async def preview(document_id: int, db: AsyncSession = Depends(get_db), user: User = Depends(current_user)):
    doc = await db.get(Document, document_id)
    if not doc: raise HTTPException(404, "Документ не найден")
    return {"id": doc.id, "title": doc.title, "text": doc.extracted_text[:30000], "file_type": doc.file_type}

@app.delete("/api/documents/{document_id}", status_code=204)
async def delete_document(document_id: int, db: AsyncSession = Depends(get_db), user: User = Depends(current_user)):
    doc = await db.get(Document, document_id)
    if not doc: raise HTTPException(404, "Документ не найден")
    if user.role != "admin" and doc.uploaded_by_id != user.id: raise HTTPException(403, "Можно удалять только собственные документы")
    (UPLOAD_DIR / doc.stored_name).unlink(missing_ok=True)
    await log_action(db, "delete", f"Удалён документ: {doc.original_name}", user.id, document_id=document_id)
    await db.delete(doc); await db.commit(); await retrain(db)
    return Response(status_code=204)

@app.get("/api/search")
async def search(q: str, db: AsyncSession = Depends(get_db), user: User = Depends(current_user)):
    q = q.strip()[:500]
    if not q: return {"items": [], "duration_ms": 0}
    docs = (await db.execute(select(Document).order_by(Document.created_at.desc()).limit(2000))).scalars().unique().all()
    ranked, duration = rank_documents(q, docs)
    await log_action(db, "search", f"Поиск: {q[:180]}; найдено: {len(ranked)}", user.id, duration); await db.commit()
    items = []
    for doc, score in ranked:
        item = await document_out(doc)
        items.append({**item.model_dump(mode="json"), "score": round(score, 4)})
    return {"items": items, "duration_ms": round(duration, 2)}

@app.get("/api/categories", response_model=list[CategoryOut])
async def categories(db: AsyncSession = Depends(get_db), user: User = Depends(current_user)):
    return (await db.execute(select(Category).order_by(Category.name))).scalars().all()

@app.post("/api/categories", response_model=CategoryOut, status_code=201)
async def create_category(payload: CategoryIn, db: AsyncSession = Depends(get_db), user: User = Depends(admin_user)):
    category = Category(name=payload.name.strip(), description=payload.description)
    db.add(category)
    try: await db.commit(); await db.refresh(category)
    except Exception: await db.rollback(); raise HTTPException(409, "Категория с таким названием уже существует")
    await retrain(db)
    return category

@app.delete("/api/categories/{category_id}", status_code=204)
async def delete_category(category_id: int, db: AsyncSession = Depends(get_db), user: User = Depends(admin_user)):
    category = await db.get(Category, category_id)
    if not category: raise HTTPException(404, "Категория не найдена")
    await db.delete(category); await db.commit(); await retrain(db); return Response(status_code=204)

@app.get("/api/users", response_model=list[UserOut])
async def users(db: AsyncSession = Depends(get_db), user: User = Depends(admin_user)):
    return (await db.execute(select(User).order_by(User.created_at.desc()))).scalars().all()

@app.patch("/api/users/{user_id}", response_model=UserOut)
async def update_user(user_id: int, payload: UserUpdate, db: AsyncSession = Depends(get_db), actor: User = Depends(admin_user)):
    target = await db.get(User, user_id)
    if not target: raise HTTPException(404, "Пользователь не найден")
    if payload.role is not None:
        if payload.role not in {"admin", "surveyor"}: raise HTTPException(422, "Недопустимая роль")
        if target.id == actor.id and payload.role != "admin": raise HTTPException(400, "Нельзя снять роль администратора с собственной учётной записи")
        target.role = payload.role
    if payload.is_active is not None:
        if target.id == actor.id and not payload.is_active: raise HTTPException(400, "Нельзя отключить собственную учётную запись")
        target.is_active = payload.is_active
    await db.commit(); await db.refresh(target); return target

@app.get("/api/logs")
async def logs(limit: int = 100, db: AsyncSession = Depends(get_db), user: User = Depends(current_user)):
    rows = (await db.execute(select(ProcessingLog).order_by(ProcessingLog.created_at.desc()).limit(min(max(limit, 1), 500)))).scalars().all()
    return [{"id": x.id, "action": x.action, "details": x.details, "duration_ms": x.duration_ms, "created_at": x.created_at, "user": (await db.get(User, x.user_id)).full_name if x.user_id and await db.get(User, x.user_id) else "—"} for x in rows]

@app.get("/api/dashboard")
async def dashboard(db: AsyncSession = Depends(get_db), user: User = Depends(current_user)):
    total = await db.scalar(select(func.count(Document.id))) or 0
    people = await db.scalar(select(func.count(User.id)).where(User.is_active.is_(True))) or 0
    cats = (await db.execute(select(Category.name, func.count(Document.id)).outerjoin(Document, Document.category_id == Category.id).group_by(Category.id).order_by(func.count(Document.id).desc()))).all()
    avg = await db.scalar(select(func.avg(ProcessingLog.duration_ms)).where(ProcessingLog.action.in_(["upload", "search"])))
    return {"documents": total, "users": people, "categories": len(cats), "uncategorized": await db.scalar(select(func.count(Document.id)).where(Document.category_id.is_(None))) or 0, "category_counts": [{"name": n, "count": c} for n,c in cats], "classifier_samples": classifier.samples, "classifier_accuracy": classifier.accuracy, "avg_operation_ms": round(float(avg), 2) if avg is not None else None}
