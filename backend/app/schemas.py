from datetime import datetime
from pydantic import BaseModel, EmailStr

class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"

class LoginRequest(BaseModel):
    email: EmailStr
    password: str

class RegisterRequest(BaseModel):
    email: EmailStr
    full_name: str
    password: str

class UserOut(BaseModel):
    id: int
    email: str
    full_name: str
    role: str
    is_active: bool
    created_at: datetime

class UserUpdate(BaseModel):
    role: str | None = None
    is_active: bool | None = None

class CategoryIn(BaseModel):
    name: str
    description: str | None = None

class CategoryOut(CategoryIn):
    id: int

class DocumentOut(BaseModel):
    id: int
    title: str
    original_name: str
    file_type: str
    file_size: int
    category_id: int | None
    category_name: str | None
    uploaded_by: str
    created_at: datetime

class LogOut(BaseModel):
    id: int
    action: str
    details: str
    duration_ms: int
    created_at: datetime
